"""Regression: the pre-existing Agent 7 correction flow keeps working alongside the repair engine."""
import uuid

from app.agents import a7_correction
from app.models.audit import AuditEvent
from app.models.review import CorrectionSuggestion
from app.schemas.contracts import AdjudicationOutput, CanonicalContent, ConsolidatedFinding, RetrievedKnowledge

from tests import helpers

TEXT = "we lead with 40% of the market"


def _finding(**overrides):
    base = dict(finding_key="F3", category="FACTUAL_CLAIM", severity="MAJOR", status="UNSUPPORTED",
                original_text=TEXT, explanation="stale market share figure")
    base.update(overrides)
    return ConsolidatedFinding(**base)


def _run(db, org_id, user_id, adjudication):
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    return a7_correction.run(
        db, review, CanonicalContent(input_type="TEXT", full_text=TEXT), adjudication,
        RetrievedKnowledge(), {"objective": "announce"})


def test_deterministic_correction_from_cited_suggestion_skips_llm(db, org_id, user_id):
    result = _run(db, org_id, user_id,
                  AdjudicationOutput(consolidated=[_finding(suggested_correction="we lead with 35% of the market")]))
    payload, model, tokens_in, tokens_out = result.payload, result.model, result.tokens_in, result.tokens_out
    assert result.provider_outcome == "not_asked"  # dev mode never consulted the provider

    assert model == "deterministic-correction" and (tokens_in, tokens_out) == (0, 0)
    [c] = payload["corrections"]
    assert c["original_text"] == TEXT
    assert c["suggested_text"] == "we lead with 35% of the market"
    assert c["finding_key"] == "F3" and not c["no_safe_correction"]
    assert "Taken from the cited rule" in c["explanation"]


def test_informational_and_dropped_findings_get_no_correction(db, org_id, user_id):
    payload = _run(db, org_id, user_id, AdjudicationOutput(consolidated=[
        _finding(severity="INFORMATIONAL", suggested_correction="x"),
        _finding(finding_key="F4", kept=False, suggested_correction="y"),
    ])).payload
    assert payload["corrections"] == []


def test_uncited_finding_degrades_to_no_safe_correction_without_llm(db, org_id, user_id):
    """AI_DEV_MODE has no provider: the finding must still surface for a human, never as an auto-fix."""
    result = _run(db, org_id, user_id, AdjudicationOutput(consolidated=[_finding()]))
    payload, model = result.payload, result.model

    assert model == "dev-mode"
    [c] = payload["corrections"]
    assert c["no_safe_correction"] and c["suggested_text"] == "" and c["finding_key"] == "F3"
    assert "human" in c["explanation"].lower()


def _pending_correction(db, org_id, user_id, review, finding):
    c = CorrectionSuggestion(org_id=org_id, review_id=review.id, finding_id=finding.id,
                             original_text=TEXT, suggested_text="we lead with 35% of the market",
                             explanation="Deterministic fix from cited rule: stale market share figure")
    db.add(c)
    db.commit()
    return c


def test_decide_correction_endpoint_updates_status_and_audits(client, db, org_id, user_id):
    _, _, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    correction = _pending_correction(db, org_id, user_id, review, finding)

    detail = client.get(f"/api/v1/reviews/{review.id}")
    assert detail.json()["corrections"][0]["status"] == "PENDING"

    r = client.post(f"/api/v1/reviews/{review.id}/corrections/{correction.id}", params={"accept": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ACCEPTED"

    db.refresh(correction)
    assert correction.status == "ACCEPTED" and correction.decided_by == user_id and correction.decided_at
    event = (db.query(AuditEvent)
             .filter(AuditEvent.entity_id == correction.id, AuditEvent.action == "review.correction_decided")
             .one())
    assert event.payload["accept"] is True

    r = client.post(f"/api/v1/reviews/{review.id}/corrections/{correction.id}", params={"accept": False})
    db.refresh(correction)
    assert r.status_code == 200 and correction.status == "REJECTED"


def test_decide_correction_is_tenant_scoped(client, db, org_id, user_id):
    other_org, other_user = uuid.uuid4(), uuid.uuid4()
    _, _, other_review, other_finding = helpers.make_review_with_finding(
        db, other_org, other_user)
    foreign = _pending_correction(db, other_org, other_user, other_review, other_finding)

    r = client.post(f"/api/v1/reviews/{other_review.id}/corrections/{foreign.id}", params={"accept": True})
    assert r.status_code == 404
    db.refresh(foreign)
    assert foreign.status == "PENDING"
