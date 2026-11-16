import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings

settings = get_settings()
url = settings.DATABASE_URL

if url.startswith("sqlite"):
    raw_path = url.replace("sqlite:///", "")
    if not os.path.isabs(raw_path):
        backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        clean_rel = raw_path.lstrip("./\\")
        db_path = os.path.join(backend_dir, clean_rel)
    else:
        db_path = raw_path
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    url = f"sqlite:///{db_path.replace(os.sep, '/')}"

engine = create_engine(
    url,
    connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
    pool_pre_ping=True,
    # A hosted Postgres sits behind a connection pooler that closes idle sockets without telling
    # this process; recycling under that interval, plus pre_ping, turns "server closed the
    # connection unexpectedly" mid-request into a fresh connection nobody notices. Pool exhaustion
    # is answered as a 503 with Retry-After in app.main, not as a request that hangs.
    **({} if url.startswith("sqlite") else {
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_timeout": settings.DB_POOL_TIMEOUT_SECONDS,
        "pool_recycle": settings.DB_POOL_RECYCLE_SECONDS,
    }),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)