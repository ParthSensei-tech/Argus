"""Background dispatch for the three jobs a reviewer waits on: review, ingest, repair.

The hosted deployment has no Redis and no worker container, so a job runs on a small pool inside
the web process. Two consequences are handled here instead of being wished away. The pool is
bounded, because ten judge clicks must not start ten model chains inside 512 MB. And a platform
that freezes or restarts the process takes its threads with it, which would leave a review
ANALYZING forever if nothing reaped it — so :func:`reap_stale_jobs` runs at startup and on every
health ping, and the UI can offer an honest re-run of a review the worker never finished.
"""
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings

settings = get_settings()
log = logging.getLogger("argus.jobs")

MAX_CONCURRENT_JOBS = 4
_pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_JOBS, thread_name_prefix="argus-job")

# Statuses meaning "a worker is working on this", per job table. Terminal for a review is
# COMPLETED/FAILED/AWAITING_REVIEW: the last one needs a human, not a thread.
_STALE_REVIEW_STATES = ("QUEUED", "EXTRACTING", "LOADING_KNOWLEDGE", "ANALYZING", "RESOLVING",
                        "CORRECTING")
_STALE_REPAIR_STATES = ("QUEUED", "RUNNING")
# A source is QUEUED until its page is fetched or its document is read. Nothing else writes it, so
# this is the only state a reaped ingestion can be in.
_STALE_SOURCE_STATES = ("QUEUED",)

# The sentence a reviewer sees when the queue is not there. It says what failed, that nothing
# started, and that retrying is the right move — three things a bare 500 leaves them to guess.
QUEUE_UNAVAILABLE = ("the job queue is not reachable, so this was not started. Nothing was lost: "
                    "try again in a moment.")


class QueueUnavailable(RuntimeError):
    """Raised instead of a kombu traceback when a non-eager deployment cannot publish.

    The API answers it with 503 and a Retry-After, so a broker outage reads as a service that is
    briefly not taking work rather than as a crash — and the row it belongs to is already FAILED."""


def _submit(fn, entity_id: uuid.UUID, *, model: str) -> str:
    def run():
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            fn(db, entity_id)
        except Exception as exc:  # a thread that dies silently is the bug this file exists to fix
            log.exception("%s failed for %s", getattr(fn, "__name__", "job"), entity_id)
            _mark_failed(db, entity_id, model, f"the background worker raised: {exc}")
        finally:
            db.close()

    _pool.submit(run)
    return "worker-thread"


def _mark_failed(db: Session, entity_id: uuid.UUID, model: str, reason: str) -> None:
    """Best-effort: the job already failed, so a second failure must not replace the first.

    Anything this misses is still covered by :func:`reap_stale_jobs`, which is why it swallows its
    own error instead of trying harder."""
    from app.models.knowledge import KnowledgeSource
    from app.models.repair import Repair
    from app.models.review import Review

    table = {"review": Review, "repair": Repair, "source": KnowledgeSource}.get(model)
    states = {"repair": _STALE_REPAIR_STATES,
              "source": _STALE_SOURCE_STATES}.get(model, _STALE_REVIEW_STATES)
    try:
        row = db.get(table, entity_id) if table else None
        if row is not None and row.status in states:
            row.status = "FAILED"
            row.error = reason[:2000]
            if model == "repair":
                row.finished_at = datetime.now(timezone.utc)
            db.commit()
    except Exception:
        log.exception("could not record the failure of %s", entity_id)
        db.rollback()


def _enqueue(task, entity_id: uuid.UUID, *, model: str, db: Session) -> str:
    """Hand the job to the broker, and stop the row here when there is no broker to hand it to.

    The queue leg only runs when the deployment is not eager, so this is the free tier's other
    failure: a Redis that is configured but unreachable. Without it the task raises out of the
    route as a 500 and the row is left QUEUED for a worker that will never come, which the
    reviewer reads as Argus thinking about a review nobody received.
    """
    try:
        task.delay(str(entity_id))
    except Exception as exc:
        reason = f"the job queue did not accept this job: {type(exc).__name__}: {exc}"
        _mark_failed(db, entity_id, model, reason)
        raise QueueUnavailable(QUEUE_UNAVAILABLE) from exc
    return "celery"


def dispatch_review(db: Session, review_id: uuid.UUID) -> str:
    if settings.CELERY_TASK_ALWAYS_EAGER:
        from app.agents.orchestrator import execute_review

        return _submit(execute_review, review_id, model="review") + " (dev)"
    from app.worker.tasks import run_review_task

    return _enqueue(run_review_task, review_id, model="review", db=db)


def dispatch_ingest(db: Session, source_id: uuid.UUID) -> str:
    if settings.CELERY_TASK_ALWAYS_EAGER:
        from app.services.ingest import ingest_source

        return _submit(ingest_source, source_id, model="source") + " (dev)"
    from app.worker.tasks import ingest_source_task

    return _enqueue(ingest_source_task, source_id, model="source", db=db)


def dispatch_repair(db: Session, repair_id: uuid.UUID) -> str:
    if settings.CELERY_TASK_ALWAYS_EAGER:
        from app.services.repair_flow import execute_repair

        return _submit(execute_repair, repair_id, model="repair") + " (dev)"
    from app.worker.tasks import run_repair_task

    return _enqueue(run_repair_task, repair_id, model="repair", db=db)


def _age_is_stale(timestamp: datetime | None, cutoff: datetime) -> bool:
    """Null-safe on purpose: a row whose clock cannot be read is not evidence that it is stuck."""
    if timestamp is None:
        return False
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)  # SQLite stores naive UTC
    return timestamp < cutoff


def reap_stale_jobs(db: Session) -> dict:
    """Fail jobs whose worker stopped, so a review is never left spinning at a judge.

    Only rows with no write for JOB_STALE_AFTER_SECONDS are touched — a live review refreshes
    `reviews.updated_at` at every stage — which keeps this safe to run while another process is
    genuinely working. Ingestions are judged on their own, longer horizon below. A reaped review
    keeps its findings and can be re-run from the review screen.
    """
    from app.models.knowledge import KnowledgeSource
    from app.models.repair import Repair
    from app.models.review import Review
    from app.services import audit

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=settings.JOB_STALE_AFTER_SECONDS)
    reason = ("the worker stopped before this finished. The hosted backend runs on a free tier that "
              "can be paused or restarted mid-job, and nothing was lost: re-run it.")
    counts = {"reviews": 0, "repairs": 0, "sources": 0}

    stuck_reviews = [r for r in db.query(Review).filter(Review.status.in_(_STALE_REVIEW_STATES)).all()
                     if _age_is_stale(r.updated_at or r.created_at, cutoff)]
    for review in stuck_reviews:
        previous = review.status
        review.status = "FAILED"
        review.error = reason
        counts["reviews"] += 1
        audit.record(db, review.org_id, None, "review.reaped_as_stale", "review", review.id,
                     {"previous_status": previous, "stale_after_seconds":
                      settings.JOB_STALE_AFTER_SECONDS})
    stuck_repairs = [r for r in db.query(Repair).filter(Repair.status.in_(_STALE_REPAIR_STATES)).all()
                     if _age_is_stale(r.created_at, cutoff)]
    for repair in stuck_repairs:
        repair.status = "FAILED"
        repair.error = reason
        repair.finished_at = now
        counts["repairs"] += 1

    # An ingestion writes its row only when it finishes, so there is no liveness signal to read
    # and the horizon has to clear the slowest honest job instead: a hundred-page document on the
    # host's 512 MB. Anything older than that had no worker at all.
    source_cutoff = now - timedelta(seconds=settings.INGEST_STALE_AFTER_SECONDS)
    stuck_sources = [s for s in db.query(KnowledgeSource)
                     .filter(KnowledgeSource.status.in_(_STALE_SOURCE_STATES)).all()
                     if _age_is_stale(s.created_at, source_cutoff)]
    for source in stuck_sources:
        source.status = "FAILED"
        source.error = reason
        counts["sources"] += 1

    if any(counts.values()):
        db.commit()
        log.warning("reaped stale jobs: %s", counts)
    return counts
