from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("keystore.env", "../keystore.env", ".env", "../.env"),
        extra="ignore",
        case_sensitive=True,
    )

    APP_ENV: str = "development"
    SECRET_KEY: str = "dev-insecure-secret-change-me"
    ACCESS_TOKEN_TTL_MINUTES: int = 720
    DATABASE_URL: str = "sqlite:///./data/argus_dev.db"
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_TASK_ALWAYS_EAGER: bool = True
    CORS_ORIGINS: str = "http://localhost:3000"

    LLM_BASE_URL: str = "https://openrouter.ai/api/v1"
    LLM_API_KEY: str = ""
    LLM_REASONING_MODEL: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    LLM_FAST_MODEL: str = "nvidia/nemotron-3.5-lightning:free"
    VISION_BASE_URL: str = "https://openrouter.ai/api/v1"
    VISION_API_KEY: str = ""
    VISION_MODEL: str = "google/gemma-4-26b-a4b-it:free"
    VISION_FALLBACK_MODEL: str = "nvidia/nemotron-3.5-super-vl:free"
    # Live-provider budgets. The hosted backend runs on a free tier with a hard request timeout and
    # ~50 provider requests a day, so every ceiling here exists to make the worst case fit: one
    # read timeout, one retry, and a per-call deadline that stops the wire-mode/model ladder from
    # multiplying (see app/ai/adapter.py). A review must degrade to its deterministic engine long
    # before it can hang.
    LLM_TIMEOUT_SECONDS: int = 30
    LLM_MAX_RETRIES: int = 2
    LLM_CALL_DEADLINE_SECONDS: int = 40
    LLM_REVIEW_DEADLINE_SECONDS: int = 75
    # A clean text review costs four calls (claims, policy, adjudication if escalated, correction);
    # a document or image review can cost a fifth for the visual stage. Five is that measured cost,
    # not the chain length multiplied out, and it keeps nine reviews inside the daily budget below.
    LLM_PER_REVIEW_REQUEST_CAP: int = 5
    LLM_MAX_TOKENS_REASONING: int = 8000
    LLM_MAX_TOKENS_FAST: int = 2000
    LLM_DAILY_REQUEST_BUDGET: int = 45
    # Output tokens are the other half of a free tier. The daily ceiling is checked once before a
    # call walks the model chain, and refuses it if fewer than the minimum remain — that is enough
    # for one small answer, so a stage that can still be useful is never skipped. Per review,
    # requests alone are not a cost bound: one reasoning completion can be the whole day's room.
    LLM_DAILY_OUTPUT_TOKEN_BUDGET: int = 120000
    LLM_MIN_OUTPUT_TOKENS_PER_ATTEMPT: int = 1000
    LLM_REVIEW_MAX_OUTPUT_TOKENS: int = 12000
    LLM_WIRE_MODES: str = "json_schema,tool,prompt"
    AI_DEV_MODE: bool = False

    # Free by default: the hash vectors in app/services/embeddings.py cost nothing and need no
    # model weights, which matters on a 512MB host. "openrouter" is the paid Qwen endpoint and
    # "local" sentence-transformers, which does not fit that RAM ceiling.
    EMBEDDING_PROVIDER: str = "dev"
    EMBEDDING_BASE_URL: str = "https://openrouter.ai/api/v1"
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_MODEL: str = "qwen/qwen3-embedding-8b"
    # Fixed by the shape of the deployed pgvector column (vector(4096), created by 0001 while this
    # was the default). Changing it needs a column migration, not just a new number here.
    EMBEDDING_DIM: int = 4096
    EMBEDDING_MAX_TOKENS_PER_MONTH: int = 2000000
    EMBEDDING_LOCAL_MODEL: str = "Qwen/Qwen3-Embedding-0.6B"

    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_DIR: str = "./data/storage"
    SIGNED_URL_TTL_SECONDS: int = 900
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_KEY: str = ""
    SUPABASE_STORAGE_BUCKET: str = "argus-private"

    # The hosted database is shared with a spinning-down app process, so a connection can be dead
    # the moment it is reused (pre_ping checks one out first) and the pool must run out loudly
    # rather than queueing reviewers into a request that hangs past the platform's own timeout.
    DB_POOL_SIZE: int = 3
    DB_MAX_OVERFLOW: int = 3
    DB_POOL_TIMEOUT_SECONDS: int = 10
    DB_POOL_RECYCLE_SECONDS: int = 280

    MAX_UPLOAD_MB: int = 25
    MAX_DOCUMENT_PAGES: int = 100
    RATE_LIMIT_PER_MINUTE: int = 60

    WHISPER_MODEL_SIZE: str = "tiny"
    MAX_MEDIA_SECONDS: int = 120
    VIDEO_FRAME_FPS: float = 0.5
    MAX_VIDEO_FRAMES: int = 20

    URL_FETCH_TIMEOUT_S: int = 10
    # A fetch walks redirects on a single socket timeout each, so the ceiling that matters is the
    # total: five hops at 10s is a request that outlives the free tier's own timeout.
    URL_FETCH_TOTAL_SECONDS: int = 20
    MAX_URL_BYTES: int = 2_000_000
    MAX_URL_REDIRECTS: int = 2
    # A job whose row has not been written for this long has no worker: the process was paused or
    # restarted. Reaped reviews are failed with a re-run hint rather than left ANALYZING forever.
    JOB_STALE_AFTER_SECONDS: int = 240
    # An ingestion writes its row only at the end, so it gets a horizon that clears the slowest
    # honest run — a hundred-page document read on a 512MB host — instead of a false "no worker".
    INGEST_STALE_AFTER_SECONDS: int = 900

    REPAIR_MAX_CANDIDATES_PER_SEGMENT: int = 3

    # Selective prediction / calibration. Raising SELECTIVE_ALPHA automates more and tolerates
    # more error; SELECTIVE_THRESHOLD_MARGIN pushes the ceiling down (more conservative).
    SELECTIVE_ALPHA: float = 0.10
    SELECTIVE_MIN_SAMPLES: int = 20
    SELECTIVE_THRESHOLD_MARGIN: float = 0.0
    SELECTIVE_CATEGORIES: str = "FACTUAL_CLAIM,BRAND_POLICY,TONE_TERMINOLOGY"
    SELECTIVE_ALLOW_DEMO_EXAMPLES: bool = False

    OPENROUTER_API_KEY_NVIDIA: str = ""
    OPENROUTER_API_KEY_GEMINI: str = ""
    OPENROUTER_API_KEY_QWEN: str = ""

    @property
    def llm_key(self) -> str:
        return self.LLM_API_KEY or self.OPENROUTER_API_KEY_NVIDIA

    @property
    def vision_key(self) -> str:
        return self.VISION_API_KEY or self.OPENROUTER_API_KEY_GEMINI or self.OPENROUTER_API_KEY_NVIDIA

    @property
    def embedding_key(self) -> str:
        return self.EMBEDDING_API_KEY or self.OPENROUTER_API_KEY_QWEN

    @property
    def ai_available(self) -> bool:
        return bool(self.llm_key) and not self.AI_DEV_MODE

    @property
    def selective_categories(self) -> tuple[str, ...]:
        return tuple(c.strip() for c in self.SELECTIVE_CATEGORIES.split(",") if c.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()