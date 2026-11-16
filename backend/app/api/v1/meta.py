"""What this deployment can actually do.

The hosted backend runs on a free tier with no ffmpeg, no OCR binary and no whisper weights, while
`docker compose up` has all three. Rather than let a reviewer submit a video and read back a
warning-only review, every screen asks this endpoint what it may offer — so an unavailable modality
is a disabled tab with a reason, not a broken promise.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_db, get_org
from app.models.usage import AIUsage
from app.services import media
from app.services.embeddings import EmbeddingService
from app.services.extraction import TESSERACT_AVAILABLE

router = APIRouter(prefix="/meta", tags=["meta"])
settings = get_settings()

# Shown when a modality is switched off, so the screen can point at what does work instead of
# leaving a greyed-out tab unexplained.
MEDIA_ALTERNATIVE = ("Paste the script or upload the campaign's marketing email export (.eml) "
                     "instead — both are analysed here.")


@router.get("/capabilities")
def capabilities(ctx=Depends(get_org), db: Session = Depends(get_db)):
    ffmpeg = media.ffmpeg_available()
    whisper = media.whisper_available()

    video_reason = "" if ffmpeg else "Video analysis needs ffmpeg/ffprobe, which this host does not provide."
    audio_reason = ""
    if not ffmpeg:
        audio_reason = "Audio analysis needs ffmpeg/ffprobe, which this host does not provide."
    elif not whisper:
        audio_reason = "Audio transcription needs the speech model, which is not installed on this host."

    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage = db.get(AIUsage, day)
    used = usage.requests if usage else 0
    tokens_used = usage.tokens_out if usage else 0
    embeddings = EmbeddingService()
    unindexed = embeddings.unindexed(db, ctx.org_id)

    types = [
        {"type": "TEXT", "enabled": True, "reason": ""},
        # An image is still reviewable without OCR — its metadata is — but the words burned into the
        # artwork are not, and a reviewer who expects a claim check to have read them must be told.
        {"type": "IMAGE", "enabled": True,
         "reason": "" if TESSERACT_AVAILABLE else
         "This host has no OCR binary, so text inside the image is not read. The review still covers "
         "the file's metadata and whatever text you paste alongside it."},
        {"type": "DOCUMENT", "enabled": True, "reason": ""},
        {"type": "EMAIL", "enabled": True, "reason": ""},
        {"type": "VIDEO", "enabled": not video_reason, "reason": video_reason},
        {"type": "AUDIO", "enabled": not audio_reason, "reason": audio_reason},
    ]
    return {
        "ffmpeg": ffmpeg,
        "whisper": whisper,
        "ocr": TESSERACT_AVAILABLE,
        # Whether a live model answers at all, and what is left of today's request ceiling: a review
        # that runs without one is complete but rule-only, and the UI should say so up front.
        "ai_live": settings.ai_available,
        "ai_requests_used": used,
        "ai_requests_remaining": max(0, settings.LLM_DAILY_REQUEST_BUDGET - used),
        "ai_output_tokens_used": tokens_used,
        "ai_output_tokens_remaining": max(0, settings.LLM_DAILY_OUTPUT_TOKEN_BUDGET - tokens_used),
        "max_requests_per_review": settings.LLM_PER_REVIEW_REQUEST_CAP,
        "max_output_tokens_per_review": settings.LLM_REVIEW_MAX_OUTPUT_TOKENS,
        # Retrieval only sees vectors written by the provider now configured, at the width the
        # column stores. A count of what is missing turns a silent coverage hole into a number the
        # knowledge screen can show next to an "Embed them" action.
        "embedding_provider": embeddings.provider,
        "embedding_model": embeddings.model_name,
        "unindexed_knowledge": unindexed,
        "max_upload_mb": settings.MAX_UPLOAD_MB,
        "input_types": types,
        "media_alternative": MEDIA_ALTERNATIVE,
    }
