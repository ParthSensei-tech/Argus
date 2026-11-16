"""Contract tests for the live provider leg — the branch the deployed backend runs on.

The rest of the suite pins AI_DEV_MODE=1, so without this file nothing tests what happens when a
model answers slowly, rate-limits, rejects a wire mode, returns garbage or has no credits. Every
test here uses the scripted FakeProvider from conftest: zero network, zero spend.
"""

import time

import httpx
import pytest
from pydantic import BaseModel

import app.ai.adapter as adapter

SYSTEM = "Judge this copy against the brand rules."
USER = "Our widget is the best, guaranteed."


class Verdict(BaseModel):
    verdict: str
    confidence: float


DEGRADED_DEFAULT = {"verdict": "REVIEW", "confidence": 0.0}


def call(**kwargs):
    kwargs.setdefault("dev_default", DEGRADED_DEFAULT)
    return adapter.chat_structured(role="reasoning", system=SYSTEM, user=USER, schema=Verdict, **kwargs)


def call_safe(**kwargs):
    kwargs.setdefault("dev_default", DEGRADED_DEFAULT)
    return adapter.chat_structured_safe(role="reasoning", system=SYSTEM, user=USER, schema=Verdict, **kwargs)


def _usage_today():
    from datetime import datetime, timezone

    from app.db.session import SessionLocal
    from app.models.usage import AIUsage

    db = SessionLocal()
    try:
        return db.get(AIUsage, datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    finally:
        db.close()


def test_a_model_answer_is_returned_live_and_counted_against_the_daily_budget(live_llm):
    live_llm.answers({"verdict": "FLAG", "confidence": 0.81})

    result = call()

    assert result.mode == "live"
    assert result.model == "fake/reasoning"
    assert result.payload == {"verdict": "FLAG", "confidence": 0.81}
    assert (result.tokens_in, result.tokens_out) == (100, 20)
    assert result.reason == ""
    assert live_llm.calls == 1
    # The read timeout handed to the provider is the configured ceiling, not the 120s that could
    # outlive the host's request timeout.
    assert live_llm.timeouts[0] <= adapter.settings.LLM_TIMEOUT_SECONDS
    usage = _usage_today()
    assert usage is not None and usage.requests == 1 and usage.tokens_in == 100


def test_the_wire_mode_ladder_walks_down_to_the_cheapest_mode_before_another_model(live_llm):
    live_llm.status(400, "response_format unsupported")
    live_llm.status(400, "tools unsupported")
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.6})

    result = call()

    assert result.mode == "live" and result.model == "fake/reasoning"
    assert live_llm.calls == 3
    assert "response_format" in live_llm.bodies[0]
    assert "tools" in live_llm.bodies[1]
    assert "response_format" not in live_llm.bodies[2] and "tools" not in live_llm.bodies[2]
    assert "JSON schema" in live_llm.bodies[2]["messages"][0]["content"]


def test_a_mode_that_already_worked_is_reused_instead_of_re_probing(live_llm):
    live_llm.status(400)
    live_llm.status(400)
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.6})
    call()

    live_llm.script.clear()
    live_llm.bodies.clear()
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.6})

    assert call().mode == "live"
    assert live_llm.calls == 1  # straight to "prompt": the cached mode


def test_a_payload_that_fails_schema_validation_falls_to_the_next_mode_instead_of_being_used(live_llm):
    live_llm.answers_text("I am not a JSON object")  # json_schema: unparseable
    live_llm.answers({"verdict": "FLAG", "confidence": 0.4})  # tool mode: well-formed

    result = call()

    assert result.mode == "live"
    assert live_llm.calls == 2  # the junk answer never reached a caller
    assert result.payload["verdict"] == "FLAG"


def test_a_wrongly_typed_answer_is_also_rejected(live_llm):
    live_llm.answers({"verdict": 42, "confidence": "high"})
    live_llm.answers({"verdict": "FLAG", "confidence": 0.4})
    live_llm.answers({"verdict": "FLAG", "confidence": 0.4})

    assert call().mode == "live"


def test_a_rate_limited_provider_degrades_rather_than_failing_the_review(live_llm):
    live_llm.status(429, "slow down")

    with adapter.review_budget(seconds=0.25, max_requests=6):
        result = call_safe()

    assert result.mode == "degraded"
    assert "429" in result.reason
    assert result.payload == DEGRADED_DEFAULT
    assert live_llm.calls == 1
    assert live_llm.sleeps == []  # no time left to back off, so no second request either


def test_a_deadline_stops_the_ladder_and_retries_from_multiplying(live_llm):
    """A transport failure retried across three wire modes and two models would be 12 requests.

    The review deadline is what makes the real worst case fit the host's request ceiling.
    """
    live_llm.blows_up(httpx.ConnectError("connection reset"))

    with adapter.review_budget(seconds=0.2, max_requests=12):
        result = call_safe()

    assert result.mode == "degraded"
    assert "no time left to retry" in result.reason
    assert live_llm.calls == 3  # one pass of the ladder, then abandoned
    assert live_llm.sleeps == []


def test_a_review_past_its_deadline_never_starts_another_provider_call(live_llm):
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})
    expired = adapter.ReviewBudget(deadline=time.monotonic() - 1, requests_remaining=6)

    with adapter.use_budget(expired):
        result = call_safe()

    assert live_llm.calls == 0
    assert result.mode == "degraded" and "deadline" in result.reason


def test_the_per_review_request_cap_is_shared_across_stages_and_modes(live_llm):
    live_llm.status(400, "unsupported")

    with adapter.review_budget(seconds=30, max_requests=2) as budget:
        with pytest.raises(adapter.BudgetExceeded):
            call()

    assert live_llm.calls == 2
    assert budget.requests_remaining == 0


def test_a_late_stage_degrades_when_the_review_already_spent_its_requests(live_llm):
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    with adapter.review_budget(seconds=30, max_requests=1):
        first, second = call_safe(), call_safe()

    assert first.mode == "live"
    assert second.mode == "degraded" and "requests" in second.reason
    assert live_llm.calls == 1  # the cap is enforced before the call, not after


def test_a_stage_after_the_cap_still_produces_its_deterministic_answer(live_llm):
    """The point of chat_structured_safe: no model, but a real, labelled result."""
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    with adapter.review_budget(seconds=30, max_requests=1):
        call_safe()
        result = call_safe()

    assert adapter.degradation_note(result).startswith("The AI model was unavailable (")
    assert "deterministic rules only" in adapter.degradation_note(result)


def test_an_auth_or_billing_failure_does_not_walk_the_rest_of_the_chain(live_llm):
    live_llm.status(401, "no credits on this key")

    result = call_safe()

    assert live_llm.calls == 1
    assert "401" in result.reason


def test_a_broken_provider_is_tried_once_per_model_then_gives_up(live_llm):
    live_llm.status(500, "provider exploded")

    with adapter.review_budget(seconds=30, max_requests=20):
        result = call_safe()

    assert result.mode == "degraded"
    assert result.payload == DEGRADED_DEFAULT
    assert result.model == adapter.DEGRADED_MODEL_ID
    # 2 models x 2 attempts; one request per attempt, because an HTTP error abandons the ladder.
    assert live_llm.calls == 4
    assert live_llm.sleeps == [1, 1]


def _seed_usage(requests: int = 0, tokens_out: int = 0) -> None:
    """Write today's usage row the way a day of real reviews would have written it."""
    from datetime import datetime, timezone

    from app.db.session import SessionLocal
    from app.models.usage import AIUsage

    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        usage = db.get(AIUsage, day) or AIUsage(day=day, requests=0, tokens_in=0, tokens_out=0)
        usage.requests = requests
        usage.tokens_out = tokens_out
        db.merge(usage)
        db.commit()
    finally:
        db.close()


def test_the_daily_budget_guard_stops_before_the_provider_is_contacted(live_llm):
    """The real _check_budget, against a usage row one request short of the ceiling."""
    _seed_usage(requests=adapter.settings.LLM_DAILY_REQUEST_BUDGET - 1)
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    assert call().mode == "live"  # the last request of the day still goes out

    _seed_usage(requests=adapter.settings.LLM_DAILY_REQUEST_BUDGET)
    with pytest.raises(adapter.BudgetExceeded) as excinfo:
        call()

    assert str(adapter.settings.LLM_DAILY_REQUEST_BUDGET) in str(excinfo.value)

    result = call_safe()
    assert live_llm.calls == 1  # only the call above reached the provider
    assert result.mode == "degraded" and "budget" in result.reason.lower()
    assert _usage_today().requests == adapter.settings.LLM_DAILY_REQUEST_BUDGET  # nothing committed


def test_a_day_with_room_for_one_minimal_answer_still_asks(live_llm):
    """Token room is checked against the smallest useful answer, not against a full generation."""
    _seed_usage(tokens_out=adapter.settings.LLM_DAILY_OUTPUT_TOKEN_BUDGET
                - adapter.settings.LLM_MIN_OUTPUT_TOKENS_PER_ATTEMPT)
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    assert call_safe().mode == "live"
    assert live_llm.calls == 1


def test_a_day_out_of_output_tokens_degrades_without_contacting_the_provider(live_llm):
    _seed_usage(tokens_out=adapter.settings.LLM_DAILY_OUTPUT_TOKEN_BUDGET)
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    result = call_safe()

    assert live_llm.calls == 0
    assert result.mode == "degraded" and "token" in result.reason.lower()


def test_a_review_that_spent_its_output_tokens_stops_asking_for_more(live_llm):
    """Requests alone are not a cost bound: one reasoning completion can be a whole day of room."""
    live_llm.answers({"verdict": "APPROVE", "confidence": 0.5})

    with adapter.review_budget(seconds=30, max_requests=9) as budget:
        first = call_safe()
        budget.output_tokens_used = adapter.settings.LLM_REVIEW_MAX_OUTPUT_TOKENS
        second = call_safe()

    assert first.mode == "live"
    assert second.mode == "degraded" and "token ceiling" in second.reason
    assert live_llm.calls == 1


def test_no_provider_key_is_reported_as_a_config_choice_not_a_failure(live_llm, monkeypatch):
    monkeypatch.setattr(adapter.settings, "LLM_API_KEY", "")
    monkeypatch.setattr(adapter.settings, "OPENROUTER_API_KEY_NVIDIA", "")

    result = call_safe()

    assert live_llm.calls == 0
    assert result.mode == "dev" and result.reason == "no provider key configured"


def test_dev_mode_short_circuits_the_live_branch_entirely():
    """The suite's default: proves the live fixture above is what opens the path, not the code."""
    result = call()

    assert (result.mode, result.model, result.reason) == ("dev", "dev-mode", "")
    assert result.outcome == "not_asked"  # dev mode is a configured choice, not a provider failure


def test_a_degraded_result_is_explained_and_a_live_one_is_not():
    live = adapter.StructuredResult({}, "fake/reasoning", 0, 0, "live")
    dev = adapter.StructuredResult({}, "dev-mode", 0, 0, "dev")
    degraded = adapter.StructuredResult({}, adapter.DEGRADED_MODEL_ID, 0, 0, "degraded",
                                        reason="x" * 400, degraded=True)

    assert adapter.degradation_note(live) == ""
    assert adapter.degradation_note(dev) == ""
    note = adapter.degradation_note(degraded)
    assert "deterministic rules only" in note
    assert len(note) < 400  # the reason is truncated, so a 4KB provider dump never lands in a summary
