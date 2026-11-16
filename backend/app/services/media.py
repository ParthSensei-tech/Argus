"""Media pipeline helpers: ffmpeg demux/frames, faster-whisper ASR, frame OCR.

Everything degrades honestly: when a dependency is missing the caller receives a
warning and a non-COMPLETE status — transcripts are never fabricated.
"""
import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.core.config import get_settings

settings = get_settings()

_WHISPER_MODEL = None


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def probe_duration(path: Path) -> float | None:
    """Media duration in seconds, or None if ffprobe fails."""
    try:
        res = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
        return float(res.stdout.strip())
    except (subprocess.SubprocessError, ValueError):
        return None


def trim_media(src: Path, dst: Path, max_seconds: int) -> bool:
    """Re-encode the first max_seconds of src into dst. Returns success."""
    res = _run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-t", str(max_seconds),
                "-c", "copy", str(dst)])
    return res.returncode == 0


def extract_audio(video_path: Path, wav_path: Path) -> bool:
    res = _run(["ffmpeg", "-y", "-v", "error", "-i", str(video_path),
                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)])
    return res.returncode == 0


def sample_frames(video_path: Path, out_dir: Path, fps: float, max_frames: int) -> list[tuple[float, Path]]:
    """Grab frames at `fps`; returns [(timestamp_seconds, jpeg_path)] capped at max_frames."""
    res = _run(["ffmpeg", "-y", "-v", "error", "-i", str(video_path),
                "-vf", f"fps={fps}", "-frames:v", str(max_frames),
                "-q:v", "3", str(out_dir / "frame_%04d.jpg")])
    if res.returncode != 0:
        return []
    frames = sorted(out_dir.glob("frame_*.jpg"))[:max_frames]
    # frame N (1-based) maps to timestamp (N-0.5)/fps with the fps filter
    return [((i + 0.5) / fps, p) for i, p in enumerate(frames)]


def get_whisper_model():
    """Load (once per process) the capped-size local Whisper model."""
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        from faster_whisper import WhisperModel
        _WHISPER_MODEL = WhisperModel(settings.WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
    return _WHISPER_MODEL


def _read_pcm_wav(wav_path: Path):
    """Decode the 16 kHz mono s16le WAV that extract_audio produces (stdlib only;
    avoids faster-whisper's PyAV decode path, which breaks across av versions)."""
    import wave

    import numpy as np

    with wave.open(str(wav_path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != 16000:
            raise ValueError("expected 16kHz mono s16le PCM from extract_audio")
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(wav_path: Path) -> tuple[list[dict], str | None]:
    """Returns (segments, error). segments: [{start,end,text}] — empty list on failure, never invented."""
    if not whisper_available():
        return [], "faster-whisper not installed; audio not transcribed"
    try:
        model = get_whisper_model()
        audio = _read_pcm_wav(wav_path)
        result = model.transcribe(audio, language=None, vad_filter=True)
        segments = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                    for s in result[0]]
        return [s for s in segments if s["text"]], None
    except Exception as exc:
        return [], f"transcription failed: {exc}"


def ocr_jpeg(jpeg_path: Path) -> tuple[str, list[str]]:
    from app.services.extraction import _ocr_image
    return _ocr_image(jpeg_path.read_bytes())


def media_tempdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="argus-media-"))
