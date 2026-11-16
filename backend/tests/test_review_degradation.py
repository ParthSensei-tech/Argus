"""What a judge sees when the model provider is down: a completed review, labelled as such.

These run the real orchestrator against the real deterministic engines with every provider call
failing, which is the guarantee the live deployment needs — a rate limit, an expired free key or a
provider outage must never leave a review FAILED, hanging, or quietly inventing an AI conclusion.

They use the application's own database (the file the app opens under tests) because the
specialists run in their own threads with their own sessions; an in-memory engine would not be
visible to them. That is also what makes the per-review request cap assertion meaningful: the cap
has to survive being shared across threads.
"""

import uuid

import pytest

from tests import helpers


TEXT = ("Our onboarding is best-in-class, and the Nexus plan is free forever for every customer. "
        "It is faster than any competitor's setup.")


def _build(db, org_id, user_id):
    from app.models.content import ContentItem, ContentVersion
    from app.models.review import Review
    from app.schemas.enums import ReviewStatus

    item = ContentItem(org_id=org_id, title="Launch post", input_type="TEXT", channel="WEB",
                       audience="prospects", created_by=user_id)
    db.add(item)
    db.flush()
    version = ContentVersion(org_id=org_id, content_id=item.id, version=1, raw_text=TEXT,
                             canonical={}, sha256="a" * 64)
    db.add(version)
    db.flush()
    review = Review(org_id=org_id, content_version_id=version.id, created_by=user_id,
                    status=ReviewStatus.QUEUED.value)
    db.add(review)
    db.commit()
    return review


@pytest.fixture()
def app_db():
    from app.db.base import Base
    from app.db.session import SessionLocal, engine

    Base.metadata.create_all(engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def seeded(app_db):
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    helpers.make_rule(app_db, org_id, user_id, type_="PROHIBITED_TERM",
                      title='Prohibit "best-in-class"',
                      body='Never describe Nexus products as "best-in-class" without a dated benchmark.',
                      structured={"term": "best-in-class",
                                  "replacement": "consistently rated best by users"})
    helpers.make_rule(app_db, org_id, user_id, type_="POLICY", title="Legal disclaimer required",
                      body="Claims about pricing need the standard disclaimer.",
                      structured={"channel": "WEB", "required_disclaimer": "Terms apply."},
                      priority=5)
    # An Agent 3 rule check, so a crashed Agent 4 can be told apart from an Agent 4 that found
    # nothing: one leaves no competitor finding, the other leaves no superlative finding.
    helpers.make_rule(app_db, org_id, user_id, type_="POLICY", title="Competitor comparison policy",
                      body="Comparisons against a competitor need legal review before publishing.",
                      priority=4)
    review = _build(app_db, org_id, user_id)
    return app_db, org_id, user_id, review


def test_a_provider_outage_still_completes_the_review_on_deterministic_findings(seeded, live_llm):
    from app.agents import orchestrator
    from app.models.review import AgentRun, ReviewFinding
    from app.schemas.enums import ReviewStatus

    live_llm.status(500, "provider unavailable")
    db, org_id, _, review = seeded

    orchestrator.execute_review(db, review.id)
    db.refresh(review)

    assert review.status == ReviewStatus.AWAITING_REVIEW.value, review.error
    assert not review.error
    # Which engine produced the verdict is recorded, not inferred by whoever reads it later.
    assert review.ai_mode == "degraded"

    explanations = [f.explanation for f in
                    db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id).all()]
    assert any("Prohibited term" in e for e in explanations), explanations
    assert any("disclaimer" in e.lower() for e in explanations), explanations

    runs = db.query(AgentRun).filter(AgentRun.review_id == review.id).all()
    assert [r.status for r in runs].count("SUCCESS") >= 5
    assert not [r for r in runs if r.status == "FAILED"]

    # Every AI stage answered with rules, and the review says so where a reader can see it.
    assert "AI provider did not answer" in review.coverage_note
    assert "Brand Policy, Tone & Terminology" in review.coverage_note

    # The cap is per review and shared by the specialist threads, so a fully broken provider costs
    # a bounded number of requests instead of the unbounded ladder the hosted tier cannot afford.
    from app.core.config import get_settings

    assert live_llm.calls <= get_settings().LLM_PER_REVIEW_REQUEST_CAP


def test_a_review_with_one_live_stage_reports_itself_as_hybrid(seeded, live_llm, monkeypatch):
    from app.agents import orchestrator
    from app.core.config import get_settings
    from app.models.review import AgentRun
    from app.schemas.enums import ReviewStatus

    # Only the prompt Agent 4 sends gets an answer, so the rest of the review is rule-produced.
    # Raising the request cap keeps this test about the labelling rather than about which stage
    # happens to reach the ceiling first when the specialists run concurrently.
    monkeypatch.setattr(get_settings(), "LLM_PER_REVIEW_REQUEST_CAP", 20)
    live_llm.answers_only({"agent_id": 4, "findings": [],
                           "summary": "Tone reads as a feature claim; verify the benchmark."},
                          when=lambda body: "Agent 4" in body["messages"][0]["content"])
    db, _, _, review = seeded

    orchestrator.execute_review(db, review.id)
    db.refresh(review)

    assert review.status == ReviewStatus.AWAITING_REVIEW.value
    assert review.ai_mode == "hybrid"
    by_agent = {r.agent_id: r for r in db.query(AgentRun).filter(AgentRun.review_id == review.id)}
    assert by_agent[4].model == "fake/fast" and by_agent[4].provider_outcome == "answered"
    assert by_agent[3].provider_outcome == "failed"
    assert by_agent[4].tokens_in == 100 and by_agent[4].tokens_out == 20
    # Only the stage that lost its model answer is named; the one that answered is not.
    assert "Claim & Evidence Verification" in review.coverage_note
    assert "Brand Policy, Tone & Terminology" not in review.coverage_note


def test_a_rerun_clears_the_previous_run_s_coverage_note(seeded, live_llm):
    from app.agents import orchestrator
    from app.models.review import ReviewFinding

    live_llm.status(500, "provider unavailable")
    db, _, _, review = seeded

    orchestrator.execute_review(db, review.id)
    db.refresh(review)
    assert review.coverage_note
    findings = db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id).count()
    assert findings > 0

    orchestrator.reset_for_rerun(db, review)
    db.refresh(review)
    assert review.coverage_note == ""
    assert review.ai_mode == "degraded"  # untouched until the new run labels it


def test_a_review_with_a_missing_stage_is_never_automatically_cleared(seeded, app_db, monkeypatch):
    """The false "all clear" a judge would otherwise see: nothing flagged because nothing checked.

    Both finding-producing specialists crash, so the review has zero findings. The calibrated layer
    would normally turn that into an automated clearance — it must not, because the absence of a
    finding no longer carries any information.
    """
    from app.agents import a3_claims, a4_policy, orchestrator
    from app.models.prediction import PredictionDecision
    from app.models.review import ReviewFinding
    from app.schemas.enums import ReviewStatus

    def _crash(*args, **kwargs):
        raise RuntimeError("stage exploded")

    monkeypatch.setattr(a3_claims, "run", _crash)
    monkeypatch.setattr(a4_policy, "run", _crash)
    db, _, _, review = seeded

    orchestrator.execute_review(db, review.id)
    db.refresh(review)

    assert review.status == ReviewStatus.AWAITING_REVIEW.value
    assert db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id).count() == 0
    assert review.automated_decision == "ABSTAIN"
    assert "did not complete" in review.selective_explanation
    # No clearance prediction was written, so the abstention panel cannot claim one was made.
    assert not db.query(PredictionDecision).filter(
        PredictionDecision.review_id == review.id, PredictionDecision.finding_id.is_(None)).count()


def test_a_specialist_that_crashes_is_disclosed_and_the_rest_is_kept(seeded, app_db, monkeypatch):
    from app.agents import a4_policy, orchestrator
    from app.models.audit import AuditEvent
    from app.models.review import ReviewFinding
    from app.schemas.enums import ReviewStatus

    def _crash(*args, **kwargs):
        raise RuntimeError("policy stage exploded")

    monkeypatch.setattr(a4_policy, "run", _crash)
    db, org_id, _, review = seeded

    orchestrator.execute_review(db, review.id)
    db.refresh(review)

    assert review.status == ReviewStatus.AWAITING_REVIEW.value
    findings = db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id).all()
    # Agent 4 owned both the prohibited-term and the disclaimer rule, so neither may be reported as
    # checked; Agent 3's competitor-comparison finding must survive, and be findable as agent 3's.
    assert not [f for f in findings if "disclaimer" in f.explanation.lower()]
    assert not [f for f in findings if "Prohibited term" in f.explanation]
    agent3 = [f for f in findings if f.agent_id == 3]
    assert agent3, "the stage that ran lost its findings"
    assert any("competitor comparison" in f.explanation for f in agent3), \
        [f.explanation for f in agent3]
    # The gap in coverage is stated on the review itself, where a reader cannot miss it.
    assert "Brand Policy, Tone & Terminology" in review.coverage_note
    assert "did not complete" in review.coverage_note

    completed = (db.query(AuditEvent)
                 .filter(AuditEvent.org_id == org_id, AuditEvent.action == "review.completed")
                 .order_by(AuditEvent.created_at.desc()).first())
    assert completed is not None
    assert completed.payload["ai_mode"] == review.ai_mode
    assert completed.payload["provider_failure_count"] == 1
    assert len(completed.payload["crashed_stages"]) == 1
    assert len(completed.payload["degraded_stages"]) == 1
    assert "policy stage exploded" in completed.payload["degraded_stages"][0]
    assert "provider_seconds_used" in completed.payload
