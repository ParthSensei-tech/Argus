import base64
import json
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.usage import AIUsage

settings = get_settings()


class LLMError(Exception):
    pass


class BudgetExceeded(LLMError):
    pass


class LLMTimeout(LLMError):
    """The call hit its wall-clock deadline. Distinct from LLMError so a caller can tell
    'the provider was too slow' from 'the provider was broken'."""


DEGRADED_MODEL_ID = "provider-unavailable"


@dataclass
class StructuredResult:
    payload: dict
    model: str
    tokens_in: int
    tokens_out: int
    mode: str
    # Why a result is not a live model answer: "" for live, "dev-mode", or the failure that made
    # the caller fall back to its deterministic path. Surfaced in the UI so a judge can see which
    # conclusions came from the model and which from the rule engine.
    reason: str = ""
    # A stage that ran without a model answer. Carried as its own field because `model` describes
    # the *provider call*, while several stages label deterministic findings "deterministic-*"
    # even when the model did answer — comparing model ids would miss those, and a flag cannot.
    degraded: bool = False

    @property
    def is_live(self) -> bool:
        return self.mode == "live"

    @property
    def outcome(self) -> str:
        """What the provider did for this call, in the words the review record stores.

        Three states, because two booleans let a reader invent a fourth: "answered" and
        "failed" both mean the stage consulted the model, and "not_asked" means it never did
        -- the difference between a rule-only stage and a stage the provider let down."""
        if self.mode == "live":
            return "answered"
        if self.degraded:
            return "failed"
        return "not_asked"


_mode_cache: dict[str, str] = {}


@dataclass
class ReviewBudget:
    """The deadline and request ceiling shared by every model call inside one review.

    Passed down through a contextvar rather than a function parameter so the seven agents keep
    their signatures; the orchestrator enters it once in the thread that runs each stage, and the
    specialist threads all point at the same object, so the cap is genuinely per review.
    """

    deadline: float
    requests_remaining: int
    max_output_tokens: int = field(default_factory=lambda: settings.LLM_REVIEW_MAX_OUTPUT_TOKENS)
    output_tokens_used: int = 0
    lock: threading.Lock = field(init=False, repr=False)

    def __post_init__(self):
        self.lock = threading.Lock()

    def remaining_seconds(self) -> float:
        return self.deadline - time.monotonic()

    def take_request(self) -> None:
        with self.lock:
            # Both ceilings are checked before anything is spent, so a request can never be
            # consumed by a call that is then refused.
            if self.output_tokens_used >= self.max_output_tokens:
                raise BudgetExceeded(
                    f"This review reached its {self.max_output_tokens} output-token ceiling "
                    f"(after {self.output_tokens_used} tokens); the remaining stages ran deterministically."
                )
            if self.requests_remaining <= 0:
                raise BudgetExceeded(
                    f"This review used its {settings.LLM_PER_REVIEW_REQUEST_CAP} provider requests; "
                    "the remaining stages ran deterministically."
                )
            self.requests_remaining -= 1

    def record_output_tokens(self, tokens_out: int) -> None:
        with self.lock:
            self.output_tokens_used += max(tokens_out, 0)


_review_budget: ContextVar[ReviewBudget | None] = ContextVar("argus_review_budget", default=None)


def bind_budget(budget: ReviewBudget):
    """Bind a budget to the calling thread. Threads do not inherit contextvars, so every thread
    that makes model calls binds the same ReviewBudget object; the request cap is shared because
    the object is."""
    return _review_budget.set(budget)


def reset_budget(token) -> None:
    _review_budget.reset(token)


def new_review_budget(seconds: int | None = None, max_requests: int | None = None) -> ReviewBudget:
    return ReviewBudget(
        deadline=time.monotonic() + (seconds or settings.LLM_REVIEW_DEADLINE_SECONDS),
        requests_remaining=(settings.LLM_PER_REVIEW_REQUEST_CAP if max_requests is None
                            else max_requests),
        max_output_tokens=settings.LLM_REVIEW_MAX_OUTPUT_TOKENS,
    )


@contextmanager
def use_budget(budget: ReviewBudget):
    """Bind one review's budget to the current thread. The orchestrator creates a single
    ReviewBudget and enters it in every thread that makes model calls, so the ceiling is per
    review rather than per stage."""
    token = bind_budget(budget)
    try:
        yield budget
    finally:
        reset_budget(token)


@contextmanager
def review_budget(seconds: int | None = None, max_requests: int | None = None):
    """Bound one review's live-model work. Outside any budget the adapter still applies the
    per-call deadline, so a direct call (a repair stage, a URL ingestion) cannot run unbounded."""
    with use_budget(new_review_budget(seconds, max_requests)) as budget:
        yield budget


def _call_deadline() -> float:
    """Absolute monotonic time this call must finish by: its own ceiling, or whatever is left of the
    review's, whichever comes first."""
    now = time.monotonic()
    budget = _review_budget.get()
    if budget is None:
        return now + settings.LLM_CALL_DEADLINE_SECONDS
    return min(now + settings.LLM_CALL_DEADLINE_SECONDS, budget.deadline)


def _check_budget() -> int:
    """How much output-token room the provider still has today.

    Raises when the daily request budget is spent. The room is returned rather than consumed here so
    the caller can decide once, before it walks the model chain, whether any attempt is worth
    starting: the chain is sized from config while its cost is charged per attempt, so checking only
    at the end would let every model in the chain spend a request that cannot produce an answer."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        usage = db.get(AIUsage, day)
        requests = usage.requests if usage else 0
        tokens_out = usage.tokens_out if usage else 0
        if requests >= settings.LLM_DAILY_REQUEST_BUDGET:
            raise BudgetExceeded(
                f"Daily AI request budget reached ({settings.LLM_DAILY_REQUEST_BUDGET}). "
                "Retry tomorrow or raise LLM_DAILY_REQUEST_BUDGET."
            )
        room = settings.LLM_DAILY_OUTPUT_TOKEN_BUDGET - tokens_out
        if room < settings.LLM_MIN_OUTPUT_TOKENS_PER_ATTEMPT:
            raise BudgetExceeded(
                f"Daily AI output-token budget reached ({tokens_out} of "
                f"{settings.LLM_DAILY_OUTPUT_TOKEN_BUDGET}); fewer than "
                f"{settings.LLM_MIN_OUTPUT_TOKENS_PER_ATTEMPT} tokens remain for one more attempt."
            )
        return room
    finally:
        db.close()


def _record_usage(tokens_in: int, tokens_out: int) -> None:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        usage = db.get(AIUsage, day)
        if not usage:
            usage = AIUsage(day=day, requests=0, tokens_in=0, tokens_out=0)
            db.add(usage)
        usage.requests += 1
        usage.tokens_in += tokens_in
        usage.tokens_out += tokens_out
        db.commit()
    finally:
        db.close()


def _parse_json(content: str) -> dict:
    text = content.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _role_chain(role: str) -> tuple[str, str, list[str], int]:
    if role == "vision":
        return (
            settings.VISION_BASE_URL,
            settings.vision_key,
            [settings.VISION_MODEL, settings.VISION_FALLBACK_MODEL],
            settings.LLM_MAX_TOKENS_REASONING,
        )
    if role == "fast":
        return (
            settings.LLM_BASE_URL,
            settings.llm_key,
            [settings.LLM_FAST_MODEL, settings.LLM_REASONING_MODEL],
            settings.LLM_MAX_TOKENS_FAST,
        )
    return (
        settings.LLM_BASE_URL,
        settings.llm_key,
        [settings.LLM_REASONING_MODEL, settings.LLM_FAST_MODEL],
        settings.LLM_MAX_TOKENS_REASONING,
    )


def _build_messages(system: str, user: str, images: list[tuple[bytes, str]] | None):
    if not images:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]
    parts = [{"type": "text", "text": user}]
    for data, mime in images[:4]:
        b64 = base64.b64encode(data).decode()
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    return [{"role": "system", "content": system}, {"role": "user", "content": parts}]


def _wire_modes() -> list[str]:
    return [m.strip() for m in settings.LLM_WIRE_MODES.split(",") if m.strip()]


def _call_model(
    base_url: str,
    key: str,
    model: str,
    system: str,
    user: str,
    schema: type[BaseModel],
    max_tokens: int,
    images: list[tuple[bytes, str]] | None,
    deadline: float,
) -> tuple[dict, int, int]:
    json_schema = schema.model_json_schema()
    modes = [_mode_cache[model]] if model in _mode_cache else _wire_modes()
    last_error: Exception | None = None
    for mode in modes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LLMTimeout(f"{model} abandoned in {mode} mode: review deadline reached")
        budget = _review_budget.get()
        if budget is not None:
            budget.take_request()
        body = {
            "model": model,
            "messages": _build_messages(system, user, images),
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
        if mode == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "schema": json_schema},
            }
        elif mode == "tool":
            body["tools"] = [{
                "type": "function",
                "function": {"name": "emit_result", "description": "Emit the structured result", "parameters": json_schema},
            }]
            body["tool_choice"] = {"type": "function", "function": {"name": "emit_result"}}
        else:
            body["messages"][0]["content"] = (
                system + "\n\nRespond ONLY with a valid JSON object matching this JSON schema "
                f"(no markdown, no commentary):\n{json.dumps(json_schema)}"
            )
        try:
            r = httpx.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
                timeout=min(settings.LLM_TIMEOUT_SECONDS, remaining),
            )
        except httpx.TimeoutException as exc:
            raise LLMTimeout(f"{model} timed out after {settings.LLM_TIMEOUT_SECONDS}s") from exc
        except httpx.TransportError as exc:
            last_error = exc
            continue
        if r.status_code == 400 and mode != "prompt":
            last_error = LLMError(f"{model} rejected {mode} mode: {r.text[:300]}")
            continue
        r.raise_for_status()
        data = r.json()
        choice = data["choices"][0]["message"]
        try:
            if mode == "tool":
                calls = choice.get("tool_calls") or []
                if not calls:
                    raise LLMError(f"{model} returned no tool call")
                payload = json.loads(calls[0]["function"]["arguments"])
            else:
                content = choice.get("content") or ""
                if not content.strip():
                    raise LLMError(f"{model} returned empty content (reasoning may have exhausted max_tokens)")
                payload = _parse_json(content)
            schema.model_validate(payload)
        except (ValidationError, json.JSONDecodeError, LLMError) as exc:
            last_error = exc
            if mode != "prompt":
                continue
            raise LLMError(f"{model} output failed schema validation: {exc}") from exc
        _mode_cache[model] = mode
        usage = data.get("usage") or {}
        return payload, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    raise LLMError(f"All structured modes failed for {model}: {last_error}")


def chat_structured(
    *,
    role: str,
    system: str,
    user: str,
    schema: type[BaseModel],
    dev_default: dict | None = None,
    images: list[tuple[bytes, str]] | None = None,
) -> StructuredResult:
    if settings.AI_DEV_MODE:
        return StructuredResult(dev_default or {}, "dev-mode", 0, 0, "dev")
    base_url, key, chain, max_tokens = _role_chain(role)
    if not key:
        return StructuredResult(dev_default or {}, "dev-mode", 0, 0, "dev",
                                reason="no provider key configured")
    _check_budget()
    # One ceiling for this call: LLM_CALL_DEADLINE_SECONDS, shortened by whatever is left of the
    # review's. Retries and the model ladder both stop at it, so a call that starts with 10 seconds
    # of review budget left does not start an attempt it cannot finish — it degrades instead.
    deadline = _call_deadline()
    last_error: Exception | None = None
    for model in chain:
        if not model:
            continue
        for attempt in range(settings.LLM_MAX_RETRIES):
            if deadline - time.monotonic() <= 0:
                raise LLMTimeout(f"abandoned the {role} call: deadline reached before {model}")
            try:
                payload, tin, tout = _call_model(base_url, key, model, system, user, schema,
                                                 max_tokens, images, deadline)
                _record_usage(tin, tout)
                budget = _review_budget.get()
                if budget is not None:
                    budget.record_output_tokens(tout)
                return StructuredResult(payload, model, tin, tout, "live")
            except BudgetExceeded:
                raise  # the cap is the reason to stop; trying another model would spend what we do not have
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                last_error = exc
                if code in (401, 402, 403):
                    raise LLMError(f"Provider auth/billing error ({code}): {exc.response.text[:300]}") from exc
                if code in (429, 500, 502, 503, 504) and attempt + 1 < settings.LLM_MAX_RETRIES:
                    wait = min(2 ** attempt, 4)
                    if deadline - time.monotonic() <= wait:
                        raise LLMTimeout(f"{model} returned {code}; no time left to retry") from exc
                    time.sleep(wait)
                    continue
                break
            except (LLMError, httpx.TransportError) as exc:
                last_error = exc
                if isinstance(exc, LLMTimeout):
                    raise
                if attempt + 1 < settings.LLM_MAX_RETRIES:
                    wait = min(2 ** attempt, 4)
                    if deadline - time.monotonic() <= wait:
                        raise LLMTimeout(f"{model} failed; no time left to retry") from exc
                    time.sleep(wait)
        # retries exhausted or non-retryable: fall through to next model in chain
    raise LLMError(f"All models in chain failed: {last_error}")


def chat_structured_safe(
    *,
    role: str,
    system: str,
    user: str,
    schema: type[BaseModel],
    dev_default: dict | None = None,
    images: list[tuple[bytes, str]] | None = None,
) -> StructuredResult:
    """chat_structured that cannot take a review down with it.

    Every agent has a deterministic path that produces real, sourced findings without a model
    call. Raising here would let a rate limit, a slow provider or a free-tier timeout discard that
    work and mark the whole review FAILED, so the failure is reported as mode="degraded" plus a
    reason the UI can show, and the caller's fallback runs instead.

    dev_default is only the *no-AI-answer shape* of the agent's contract: a summary line, at most.
    It must never carry `findings`, or the fallback would look like output the stage produced.
    Nothing is invented here: the findings a degraded stage reports come from its own rules.
    """
    try:
        return chat_structured(role=role, system=system, user=user, schema=schema,
                               dev_default=dev_default, images=images)
    except LLMError as exc:
        return StructuredResult(dev_default or {}, DEGRADED_MODEL_ID, 0, 0, "degraded",
                                reason=str(exc), degraded=True)
    except Exception as exc:  # a malformed provider payload must not fail a review either
        return StructuredResult(dev_default or {}, DEGRADED_MODEL_ID, 0, 0, "degraded",
                                reason=f"unexpected {type(exc).__name__}: {exc}", degraded=True)


def degradation_note(result: StructuredResult) -> str:
    """One honest sentence about why a stage produced no model output, appended to the agent's
    summary so the review detail can separate model conclusions from rule-engine conclusions.

    Empty for live and dev-mode results: dev mode is a configured choice, degradation is an
    unexpected one, and only the second needs explaining to a reader."""
    if not result.degraded:
        return ""
    return f"The AI model was unavailable ({(result.reason or 'no reason reported')[:180]}); " \
           "this stage ran on deterministic rules only."