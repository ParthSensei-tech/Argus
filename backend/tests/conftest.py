import os

os.environ["DATABASE_URL"] = "sqlite:///./_pytest.db"
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["AI_DEV_MODE"] = "1"
# Every TestClient request shares one limiter bucket, so a suite-wide ceiling keeps the 60/min
# product default from failing whichever test file happens to run 30th. The limiter's own
# behaviour is asserted directly, and at the real default, in tests/test_rate_limit.py.
os.environ["RATE_LIMIT_PER_MINUTE"] = "100000"

import json  # noqa: E402
import uuid  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: E402, F401
from app.db.base import Base  # noqa: E402

# Background dispatch would spawn threads against a different engine; stub it suite-wide.
import app.api.v1.reviews as reviews_api  # noqa: E402
import app.api.v1.impact as impact_api  # noqa: E402


def _noop_dispatch(*args, **kwargs):
    return None


def pytest_sessionfinish(session, exitstatus):
    import os

    for f in ("_pytest.db", "_pytest.db-wal", "_pytest.db-shm"):
        try:
            os.remove(f)
        except OSError:
            pass


reviews_api.dispatch_review = _noop_dispatch
reviews_api.dispatch_repair = _noop_dispatch
impact_api.dispatch_review = _noop_dispatch


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def fake_dns(monkeypatch):
    """A resolver for the tests that must not touch DNS: good.example is public, nothing else is.

    Shared because the URL ingestion is tested at both ends — the request that only queues and the
    job that fetches — and each of them has to pass the same address check."""
    import socket as socket_module

    import app.services.web_ingest as web_ingest

    def getaddrinfo(host, port, proto=0, **kw):
        if host == "good.example":
            return [(2, 1, proto, "", ("93.184.216.34", port))]
        raise socket_module.gaierror("unknown host")

    monkeypatch.setattr(web_ingest.socket, "getaddrinfo", getaddrinfo)


@pytest.fixture()
def live_llm(monkeypatch):
    """Run the live provider branch against a scripted fake: no network, no spend.

    AI_DEV_MODE is pinned on for the rest of the suite, so without this nothing in the test set
    ever executes the code path the deployed backend actually takes. The fake replaces httpx.post
    only, so deadlines, the wire-mode ladder, the retries and the per-review request cap are the
    real ones from app/ai/adapter.py.
    """
    import time as time_module

    import app.ai.adapter as adapter
    from app.db.base import Base
    from app.db.session import engine as app_engine
    from app.models.usage import AIUsage

    provider = FakeProvider()
    settings = adapter.settings
    for name, value in {
        "AI_DEV_MODE": False,
        "LLM_BASE_URL": "https://provider.invalid/v1",
        "VISION_BASE_URL": "https://provider.invalid/v1",
        "LLM_API_KEY": "scripted-test-key",
        "VISION_API_KEY": "scripted-test-key",
        "LLM_REASONING_MODEL": "fake/reasoning",
        "LLM_FAST_MODEL": "fake/fast",
        "VISION_MODEL": "fake/vision",
        "VISION_FALLBACK_MODEL": "fake/vision-fallback",
    }.items():
        monkeypatch.setattr(settings, name, value)

    # Which wire mode worked is cached per model for the process; leaking it across tests would
    # skip the ladder and make the fallback assertions meaningless.
    monkeypatch.setattr(adapter, "_mode_cache", {})
    monkeypatch.setattr(adapter.httpx, "post", provider)
    monkeypatch.setattr(time_module, "sleep", lambda seconds: provider.sleeps.append(seconds))

    # The daily guard reads today's row; start each live test from zero requests so the ceiling
    # under test is the one the test sets, and so usage assertions are unambiguous.
    Base.metadata.create_all(app_engine)
    db = adapter.SessionLocal()
    try:
        from datetime import datetime, timezone

        db.query(AIUsage).filter(AIUsage.day == datetime.now(timezone.utc).strftime("%Y-%m-%d")).delete()
        db.commit()
    finally:
        db.close()
    return provider


class FakeResponse:
    def __init__(self, status_code: int, payload: dict, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload)
        self.content = self.text.encode()

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://provider.invalid/v1/chat/completions")
            response = httpx.Response(self.status_code, request=request, content=self.content)
            raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=request, response=response)


class FakeProvider:
    """Scripted httpx.post. Entries are callables taking the request body; the last one repeats."""

    def __init__(self):
        self.script: list = []
        self.bodies: list[dict] = []
        self.timeouts: list = []
        self.sleeps: list[float] = []

    def __call__(self, url, headers=None, json=None, timeout=None, **kwargs):  # noqa: ANN001, A002
        self.bodies.append(json or {})
        self.timeouts.append(timeout)
        if not self.script:
            raise AssertionError("unexpected provider call: the test scripted no response")
        step = self.script[min(len(self.bodies) - 1, len(self.script) - 1)]
        return step(json or {})

    # --- scripting helpers -------------------------------------------------------------
    def _success(self, payload: dict):
        """A chat completion in whichever wire mode the adapter asked for."""
        def _respond(body):
            if "tools" in body:
                return FakeResponse(200, {"choices": [{"message": {
                    "tool_calls": [{"function": {"arguments": json.dumps(payload)}}]}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
            return FakeResponse(200, {"choices": [{"message": {"content": json.dumps(payload)}}],
                                      "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
        return _respond

    def answers(self, payload: dict) -> "FakeProvider":
        self.script.append(self._success(payload))
        return self

    def answers_only(self, payload: dict, when) -> "FakeProvider":
        """Answer for requests the predicate picks out and fail every other one.

        Used to build a genuinely hybrid review: some stages model-produced, the rest rule-only.
        """
        def _step(body):
            if when(body):
                return self._success(payload)(body)
            return FakeResponse(500, {}, "provider unavailable")
        self.script.append(_step)
        return self

    def answers_text(self, text: str) -> "FakeProvider":
        self.script.append(lambda body: FakeResponse(
            200, {"choices": [{"message": {"content": text}}],
                  "usage": {"prompt_tokens": 100, "completion_tokens": 20}}))
        return self

    def status(self, code: int, text: str = "provider said no") -> "FakeProvider":
        self.script.append(lambda body: FakeResponse(code, {}, text))
        return self

    def blows_up(self, exc: BaseException) -> "FakeProvider":
        def _raise(body):
            raise exc
        self.script.append(_raise)
        return self

    @property
    def calls(self) -> int:
        return len(self.bodies)


@pytest.fixture()
def org_id():
    return uuid.uuid4()


@pytest.fixture()
def user_id():
    return uuid.uuid4()


@pytest.fixture()
def client(engine, org_id, user_id):
    from fastapi.testclient import TestClient

    from app.core import deps
    from app.main import app

    TestSession = sessionmaker(bind=engine)

    def _get_db():
        session = TestSession()
        try:
            yield session
        finally:
            session.close()

    def _get_org():
        return deps.OrgContext(org_id=org_id, user=type("U", (), {"id": user_id})(), role="ADMIN")

    app.dependency_overrides[deps.get_db] = _get_db
    app.dependency_overrides[deps.get_org] = _get_org
    yield TestClient(app)
    app.dependency_overrides.clear()
