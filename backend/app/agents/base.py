from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.review import AgentOutput, AgentRun, Review


@dataclass(frozen=True)
class StageResult:
    """What one agent stage contributes to a review, and which engine actually produced it.

    `model` names the provider call (or the deterministic path that stood in for it); `degraded`
    says the model was asked and did not answer. They are separate because several stages keep
    deterministic findings *and* make a model call, so a model id alone cannot tell a reader
    whether the AI contributed anything — and that is the difference between "the engine found no
    issue" and "the engine could not look"."""

    payload: dict
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    # "answered" | "failed" | "not_asked": did this stage consult the AI provider, and did it
    # get an answer? Kept separate from `model` because a stage can hold deterministic findings
    # and a model answer at the same time, so the model id alone cannot say whether the AI
    # contributed -- and "the engine found nothing" versus "the engine could not look" is the
    # distinction a reviewer acts on.
    provider_outcome: str = "not_asked"


AGENT_NAMES = {
    1: "Content Intake & Multimodal Understanding",
    2: "Brand Knowledge & Change Impact Graph",
    3: "Claim & Evidence Verification",
    4: "Brand Policy, Tone & Terminology",
    5: "Visual Identity & Accessibility",
    6: "Conflict Resolution & Risk Adjudication",
    7: "Intent-Constrained Correction & Explanation",
}
PROMPT_VERSION = "1"


def run_agent(db: Session, review: Review, agent_id: int, fn, applicable: bool = True) -> AgentRun:
    run = AgentRun(
        org_id=review.org_id,
        review_id=review.id,
        agent_id=agent_id,
        name=AGENT_NAMES[agent_id],
        status="RUNNING" if applicable else "NOT_APPLICABLE",
        started_at=datetime.now(timezone.utc),
        attempts=1,
        prompt_version=PROMPT_VERSION,
    )
    db.add(run)
    db.commit()
    if not applicable:
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        return run
    try:
        result = fn()
        run.model = result.model
        run.tokens_in = result.tokens_in
        run.tokens_out = result.tokens_out
        run.provider_outcome = result.provider_outcome
        run.status = "SUCCESS"
        db.add(AgentOutput(org_id=review.org_id, agent_run_id=run.id, review_id=review.id, payload=result.payload))
    except Exception as exc:
        run.status = "FAILED"
        run.error = str(exc)[:2000]
        raise
    finally:
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    return run