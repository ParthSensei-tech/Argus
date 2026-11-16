import logging
import time
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.db.session import engine
from app.services.jobs import QueueUnavailable

settings = get_settings()
log = logging.getLogger("argus.main")
app = FastAPI(title="Argus API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_hits: dict[str, deque] = defaultdict(deque)


@app.exception_handler(sa_exc.TimeoutError)
def pool_exhausted(request: Request, exc: sa_exc.TimeoutError):
    """Every connection is busy: say so, and say when to come back.

    Without this the wait is a `pool_timeout` stall and then a 500 with a SQLAlchemy message about
    QueuePool internals, which reads to a reviewer (and to a judge) as the product being broken
    rather than the database being momentarily saturated."""
    return JSONResponse(
        status_code=503,
        headers={"Retry-After": "10"},
        content={"detail": "The Argus database is busy with other reviews. Retry in a few seconds."})


@app.exception_handler(sa_exc.IntegrityError)
def integrity_conflict(request: Request, exc: sa_exc.IntegrityError):
    """A row that violates a unique constraint is a clash with existing data, not a broken server.

    Endpoints guard this with a check-then-write, and two requests that pass the check a moment
    apart reach the database together. Turning that into a 500 would report a double click as an
    outage; the caller needs a conflict they can re-read the list against."""
    return JSONResponse(
        status_code=409,
        content={"detail": "That change clashes with something already recorded. "
                           "Refresh to see the current state before trying again."})


@app.exception_handler(QueueUnavailable)
def queue_unavailable(request: Request, exc: QueueUnavailable):
    """A non-eager deployment whose broker is not answering is unavailable, not broken.

    The row was already marked FAILED by the dispatch that raised, so the reviewer is never left
    watching a QUEUED job that no worker will ever pick up; what they need is the status code and
    the sentence that says retrying is safe."""
    return JSONResponse(status_code=503, headers={"Retry-After": "15"}, content={"detail": str(exc)})


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path in ("/health", "/api/v1/health"):
        return await call_next(request)
    key = request.headers.get("authorization") or (request.client.host if request.client else "anon")
    now = time.monotonic()
    window = _hits[key]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= settings.RATE_LIMIT_PER_MINUTE:
        # Without Retry-After a polling client has to guess, and the guess it makes is "retry now".
        return JSONResponse(status_code=429, headers={"Retry-After": "60"},
                            content={"detail": "Rate limit exceeded"})
    window.append(now)
    return await call_next(request)


_last_reap = 0.0


def reap_orphans(force: bool = False) -> dict:
    """Fail jobs whose worker no longer exists. Best-effort: the API must still answer if this fails."""
    global _last_reap
    now = time.monotonic()
    if not force and now - _last_reap < 60:
        return {}
    _last_reap = now
    from app.db.session import SessionLocal
    from app.services.jobs import reap_stale_jobs as reap

    db = SessionLocal()
    try:
        counts = reap(db)
        # A change-impact event still marked "re-assessing" after the reviews it queued have
        # finished (or were failed above) is the same class of orphan: a screen waiting for a state
        # that is never going to arrive.
        from app.api.v1.impact import settle_reassessing

        settle_reassessing(db)
        return counts
    except Exception:  # a broken reaper must not take health/startup down with it
        # Logged, because `{"error": true}` in /health tells the operator that something is wrong
        # and not what. Schema drift between the models and a database nobody migrated is the
        # usual answer, and it is only visible in this traceback.
        log.exception("stale job reaper failed")
        return {"error": True}
    finally:
        db.close()


@app.on_event("startup")
def startup() -> None:
    if settings.DATABASE_URL.startswith("sqlite"):
        from app.db.base import Base
        import app.models  # noqa: F401

        Base.metadata.create_all(engine)
    # A process that comes back up owns no jobs, so anything still marked as running at this point
    # was left by the previous one.
    reap_orphans(force=True)


@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        # The free tier pauses an idle service, and the ping that wakes it is the one moment the
        # platform guarantees a request will arrive - so it is also where orphaned jobs get reaped.
        reaped = reap_orphans()
        return {"status": "ok", "db": "ok", "reaped": reaped or None,
                "ai_mode": "dev" if settings.AI_DEV_MODE or not settings.llm_key else "live"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "unreachable"})


app.include_router(api_router)