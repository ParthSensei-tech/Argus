import pytest

import app.services.extraction as ex
from app.services.media import ffmpeg_available  # noqa: F401  (import sanity)
from app.services.storage import StorageError, validate_file


class FakeStorage:
    def __init__(self):
        self.blobs = {}

    def put(self, org_id, data, filename):
        key = f"{org_id}/fake/{filename}"
        self.blobs[key] = data
        return key


@pytest.fixture
def patched_media(monkeypatch, tmp_path):
    """Stub every external dependency of _extract_media; real ffmpeg/whisper not required."""
    from app.services import media

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "probe_duration", lambda p: 10.0)
    monkeypatch.setattr(media, "trim_media", lambda s, d, m: True)
    monkeypatch.setattr(media, "extract_audio", lambda v, w: True)

    frame = tmp_path / "frame_0001.jpg"
    frame.write_bytes(b"\xff\xd8\xfffakejpeg")

    def fake_sample_frames(v, out_dir, fps, max_frames):
        return [(0.5, frame), (1.5, frame)]

    monkeypatch.setattr(media, "sample_frames", fake_sample_frames)
    monkeypatch.setattr(media, "transcribe",
                        lambda w: ([{"start": 0.0, "end": 2.3, "text": "Our product is 100% secure."},
                                    {"start": 2.3, "end": 4.8, "text": "Founded in 2016."}], None))
    monkeypatch.setattr(media, "ocr_jpeg", lambda p: ("GUARANTEED BEST", []))
    monkeypatch.setattr(media, "media_tempdir", lambda: tmp_path / "work")
    (tmp_path / "work").mkdir(exist_ok=True)
    return media


def test_video_transcript_frames_and_ocr(patched_media):
    result = ex._extract_media("VIDEO", b"x" * 10, "clip.mp4", "org1", FakeStorage())
    assert result.input_type == "VIDEO"
    transcript = [b for b in result.blocks if b.kind == "transcript"]
    frames = [b for b in result.blocks if b.kind == "frame_ocr"]
    assert len(transcript) == 2 and len(frames) == 2
    assert transcript[0].location.region == {"t_start": 0.0, "t_end": 2.3}
    assert frames[0].location.region == {"t": 0.5}
    assert frames[0].text == "GUARANTEED BEST"
    assert result.metadata["transcript_segments"] == 2
    assert result.metadata["frames_analysed"] == 2
    assert result.metadata["duration_seconds"] == 10.0
    assert len(result.images) == 2 and result.images[0].origin == "video_frame"
    # char offsets round-trip into full_text and map back to the right region
    for b in transcript + frames:
        assert result.full_text[b.location.char_start:b.location.char_end] == b.text
        loc = ex.block_location_at([bl.model_dump() for bl in result.blocks], b.location.char_start)
        assert loc["region"] == b.location.region


def test_audio_only_has_no_frames(patched_media):
    result = ex._extract_media("AUDIO", b"x" * 10, "voice.mp3", "org1", FakeStorage())
    assert result.input_type == "AUDIO"
    assert [b.kind for b in result.blocks] == ["transcript", "transcript"]
    assert result.images == []


def test_missing_ffmpeg_fails_honestly(monkeypatch):
    from app.services import media

    monkeypatch.setattr(media, "ffmpeg_available", lambda: False)
    result = ex._extract_media("VIDEO", b"x" * 10, "clip.mp4", "org1", FakeStorage())
    assert result.extraction_status == "FAILED"
    assert result.blocks == [] and result.full_text == ""
    assert any("nothing was invented" in w for w in result.warnings)


def test_transcription_failure_never_fabricates(monkeypatch, tmp_path):
    from app.services import media

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "media_tempdir", lambda: tmp_path)
    monkeypatch.setattr(media, "probe_duration", lambda p: 5.0)
    monkeypatch.setattr(media, "extract_audio", lambda v, w: True)
    monkeypatch.setattr(media, "transcribe", lambda w: ([], "faster-whisper not installed; audio not transcribed"))
    result = ex._extract_media("AUDIO", b"x" * 10, "voice.wav", "org1", FakeStorage())
    assert result.blocks == []
    assert result.full_text == ""
    assert any("faster-whisper" in w for w in result.warnings)
    assert result.extraction_status in ("FAILED", "PARTIAL")


def test_long_media_trimmed_with_warning(patched_media, monkeypatch):
    from app.services import media

    calls = {}

    def probe_long(p):
        return 600.0

    def record_trim(src, dst, max_seconds):
        calls["max_seconds"] = max_seconds
        return True

    monkeypatch.setattr(media, "probe_duration", probe_long)
    monkeypatch.setattr(media, "trim_media", record_trim)
    result = ex._extract_media("VIDEO", b"x" * 10, "clip.mp4", "org1", FakeStorage())
    assert calls["max_seconds"] == ex.settings.MAX_MEDIA_SECONDS
    assert any("MAX_MEDIA_SECONDS" in w for w in result.warnings)


def test_extract_content_routes_media(patched_media):
    result = ex.extract_content("VIDEO", "org1", FakeStorage(), file_data=b"x" * 10,
                                mime="video/mp4", filename="clip.mp4")
    assert result.input_type == "VIDEO"
    assert any(b.kind == "transcript" for b in result.blocks)


def test_upload_validation_media_containers():
    good_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    validate_file(good_mp4, "video/mp4", "clip.mp4")
    with pytest.raises(StorageError, match="ftyp"):
        validate_file(b"junkjunkjunkjunk" + b"\x00" * 64, "video/mp4", "clip.mp4")
    validate_file(b"ID3\x04\x00" + b"\x00" * 64, "audio/mpeg", "a.mp3")
    validate_file(b"\xff\xfb\x90\x00" + b"\x00" * 64, "audio/mpeg", "a.mp3")
    with pytest.raises(StorageError, match="MP3"):
        validate_file(b"not an mp3 at all" + b"\x00" * 64, "audio/mpeg", "a.mp3")
    wav = b"RIFF$\x00\x00\x00WAVEfmt " + b"\x00" * 64
    validate_file(wav, "audio/wav", "a.wav")
    with pytest.raises(StorageError, match="WAV"):
        validate_file(b"RIFF$\x00\x00\x00XXXXfmt " + b"\x00" * 64, "audio/wav", "a.wav")
    validate_file(b"\x1a\x45\xdf\xa3\x01\x00\x00\x00" + b"\x00" * 64, "video/webm", "a.webm")
    with pytest.raises(StorageError, match="WebM"):
        validate_file(b"nope-nope-nope" + b"\x00" * 64, "video/webm", "a.webm")
