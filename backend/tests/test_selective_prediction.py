"""Selective prediction, abstention and calibration: the behaviours the feature promises.

Numbered tests map onto the required test cases:
 1 supported -> automated          2 uncertain -> abstained        3 conflict -> abstained
 4 out-of-scope not 'calibrated'   5 thin data -> conservative     6 reviewer resolves an abstention
 7 human decision never erases the prediction
 8 metrics computed correctly      9 existing verification/approval flows keep working
"""
import uuid

import pytest

from app.agents import orchestrator
from app.api.v1.calibration import _bump_dataset_version
from app.models.audit import AuditEvent
from app.models.prediction import CalibrationRun, EvaluationExample, PredictionDecision
from app.models.review import EvidenceReference
from app.services import selective_prediction as sp

from tests import helpers

TEXT = "we lead with 40% of the market"


def _finding_with_citations(db, org_id, user_id, relations, **overrides):
    """A persisted review + finding whose citations point at approved rules, one per relation."""
    kwargs = {"confidence": 0.9, "original_text": TEXT}
    kwargs.update(overrides)
    item, version, review, finding = helpers.make_review_with_finding(
        db, org_id, user_id, finding_kwargs=kwargs)
    for i, relation in enumerate(relations):
        rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title=f"Rule {i}",
                                 body="market share is 31%")
        db.add(EvidenceReference(org_id=org_id, finding_id=finding.id, knowledge_item_id=rule.id,
                                 knowledge_version=rule.current_version, excerpt="31%",
                                 relation=relation, source_location={"page": 1}))
    db.commit()
    return item, version, review, finding


def _calibrated(db, org_id, user_id, category="FACTUAL_CLAIM", *, include_demo=True):
    sp.seed_demo_dataset(db, org_id, user_id, categories=[category])
    db.commit()
    run = sp.run_calibration(db, org_id, user_id, category, include_demo=include_demo)
    db.commit()
    return run


# 1. ------------------------------------------------------------------ automated
def test_supported_case_is_automatically_decided(db, org_id, user_id):
    run = _calibrated(db, org_id, user_id)
    assert run.status == "VALID" and run.active is True and run.n_real == 0
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])

    decisions = sp.evaluate_review(db, review)
    db.commit()
    pred = decisions[0]
    assert pred.outcome == "REJECTED" and pred.calibrated is True
    assert pred.predicted_label == "VIOLATION" and pred.gates == []
    assert pred.score <= run.threshold and pred.calibration_version == run.version
    assert "Automated violation" in pred.explanation
    assert sp.review_verdict(decisions)[0] == "REJECT"


# 2. ------------------------------------------------------------------- uncertain
def test_uncertain_case_abstains_even_with_a_valid_calibration(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["SUPPORTS"],
                                                    confidence=0.2)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "ABSTAINED"
    assert pred.calibrated is True and pred.gates == []          # statistical, not blocked
    assert pred.score > pred.threshold
    assert "exceeds the calibrated ceiling" in pred.reasons[0]
    assert "Argus will not automate" in pred.explanation
    assert sp.review_verdict([pred])[0] == "ABSTAIN"


# 3. ------------------------------------------------------------------- conflict
def test_conflicting_approved_evidence_abstains(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, finding = _finding_with_citations(db, org_id, user_id,
                                                    ["SUPPORTS", "CONTRADICTS"], confidence=0.95)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "ABSTAINED" and "CONFLICT_UNRESOLVED" in pred.gates
    assert len(pred.evidence["supporting"]) == 1 and len(pred.evidence["conflicting"]) == 1


def test_critical_and_escalated_findings_are_never_automated(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, finding = _finding_with_citations(
        db, org_id, user_id, ["CONTRADICTS"], severity="CRITICAL", confidence=0.95)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.score < pred.threshold          # the numbers would have allowed it...
    assert pred.outcome == "ABSTAINED" and "CRITICAL_RISK" in pred.gates

    _, _, review2, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"],
                                               confidence=0.95, human_action_required=True)
    pred2 = sp.evaluate_review(db, review2)[0]
    db.commit()
    assert pred2.outcome == "ABSTAINED" and "ESCALATED_BY_ADJUDICATION" in pred2.gates


# 4. --------------------------------------------------------------- out of scope
def test_out_of_scope_category_is_never_reported_as_calibrated(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    # Even a fitted, active threshold for an unsupported category must not automate it.
    other = _calibrated(db, org_id, user_id, "VISUAL_IDENTITY")
    assert other.status == "VALID"
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"],
                                                    category="VISUAL_IDENTITY", confidence=0.95)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "ABSTAINED" and pred.gates == ["OUT_OF_SCOPE"]
    assert pred.calibrated is False and pred.calibration_version == ""
    assert "no validated calibration dataset" in pred.explanation


# 5. ------------------------------------------------------------ thin data
def test_no_calibration_abstains_conservatively(db, org_id, user_id):
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"], confidence=0.95)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "ABSTAINED" and pred.gates == ["NOT_CALIBRATED"]
    assert pred.calibrated is False and pred.threshold is None
    assert "no usable calibration run for this category" in pred.explanation


def test_too_few_examples_produces_no_threshold(db, org_id, user_id):
    for i in range(6):
        db.add(EvaluationExample(org_id=org_id, category="FACTUAL_CLAIM", text="x",
                                 predicted_label="VIOLATION", gold_label="VIOLATION",
                                 features={"confidence": 0.9}, score=0.03,
                                 score_version="argus-nonconformity-1", source="IMPORTED"))
    db.commit()
    run = sp.run_calibration(db, org_id, uuid.uuid4(), "FACTUAL_CLAIM")
    db.commit()
    assert run.status == "INSUFFICIENT_DATA" and run.threshold is None
    assert run.active is False and "correctly labelled examples of the 20 required" in run.detail
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"], confidence=0.95)
    assert sp.evaluate_review(db, review)[0].outcome == "ABSTAINED"


def test_demo_examples_are_excluded_unless_asked_for(db, org_id, user_id):
    sp.seed_demo_dataset(db, org_id, user_id, categories=["FACTUAL_CLAIM"])
    db.commit()
    strict = sp.run_calibration(db, org_id, user_id, "FACTUAL_CLAIM", include_demo=False)
    loose = sp.run_calibration(db, org_id, user_id, "FACTUAL_CLAIM", include_demo=True)
    db.commit()
    assert (strict.n_examples, strict.status) == (0, "INSUFFICIENT_DATA")
    assert loose.status == "VALID" and loose.n_demo == 60 and loose.n_real == 0
    assert all("not real user or production data" in e.notes
               for e in db.query(EvaluationExample).filter_by(org_id=org_id).all())
    # Idempotent: seeding twice does not double the synthetic set.
    assert sp.seed_demo_dataset(db, org_id, user_id, categories=["FACTUAL_CLAIM"])["created"] == 0


# 6/7. ------------------------------------------------ resolution + traceability
def test_reviewer_resolves_an_abstention_without_erasing_the_prediction(client, db, org_id, user_id):
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["SUPPORTS"],
                                                    confidence=0.1)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    before = (pred.outcome, pred.predicted_label, pred.score, pred.calibrated,
              pred.calibration_version, pred.state, str(pred.id))

    queue = client.get("/api/v1/calibration/abstentions").json()["items"]
    assert len(queue) == 1
    row = queue[0]
    for key in ("title", "category", "predicted_label", "score", "reasons", "explanation",
                "evidence_available", "evidence_gaps", "calibration_version", "finding", "review_id"):
        assert key in row, key
    assert row["finding"]["original_text"] == TEXT
    assert row["review_status"] == "AWAITING_REVIEW"

    bad = client.post(f"/api/v1/reviews/{review.id}/predictions/{pred.id}/resolve",
                      json={"action": "SHIP_IT", "reason": "because"})
    assert bad.status_code == 422                      # validated action enum
    thin = client.post(f"/api/v1/reviews/{review.id}/predictions/{pred.id}/resolve",
                       json={"action": "FINDING_UPHELD", "reason": "x"})
    assert thin.status_code == 422                     # a justification is required

    r = client.post(f"/api/v1/reviews/{review.id}/predictions/{pred.id}/resolve",
                    json={"action": "FINDING_UPHELD", "reason": "figure is contradicted by Q3 filing"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["outcome"], body["predicted_label"], body["score"], body["calibrated"],
            body["calibration_version"], body["state"], body["id"]) == before[:7]
    assert body["human_action"] == "FINDING_UPHELD" and body["human_gold_label"] == "VIOLATION"
    # The conclusion was never automated, so the reviewer's label cannot be scored as a correct or
    # incorrect machine call.
    assert body["human_agreement"] is None and body["human_resolved"] is True
    assert body["human_reason"].startswith("figure is")
    assert sp.live_metrics(db, org_id, "FACTUAL_CLAIM")["labelled_automated"] == 0

    again = client.post(f"/api/v1/reviews/{review.id}/predictions/{pred.id}/resolve",
                        json={"action": "FINDING_OVERTURNED", "reason": "changed my mind"})
    assert again.status_code == 409
    assert client.get(f"/api/v1/calibration/abstentions").json()["items"] == []
    assert db.query(AuditEvent).filter_by(org_id=org_id, action="prediction.resolved").count() == 1

    # The reviewer's judgement becomes a real (non-synthetic) evaluation example.
    ex = db.query(EvaluationExample).filter_by(org_id=org_id, source="HUMAN_RESOLUTION").one()
    assert ex.gold_label == "VIOLATION" and ex.finding_id == finding.id
    assert ex.review_id == review.id and ex.dataset_version == "live"
    assert ex.id == uuid.UUID(body["labelled_example_id"]) or str(ex.id) == body["labelled_example_id"]


def test_resolving_an_automated_decision_is_refused(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "REJECTED"
    r = client.post(f"/api/v1/reviews/{review.id}/predictions/{pred.id}/resolve",
                    json={"action": "FINDING_UPHELD", "reason": "not needed"})
    assert r.status_code == 409


# 8. ------------------------------------------------------------------- metrics
def test_coverage_abstention_and_selective_risk_are_measured(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, auto_review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])
    _, _, uncertain_review, _ = _finding_with_citations(db, org_id, user_id, ["SUPPORTS"],
                                                        confidence=0.1)
    for r in (auto_review, uncertain_review):
        sp.evaluate_review(db, r)
    db.commit()

    m = sp.live_metrics(db, org_id, "FACTUAL_CLAIM")
    assert m["evaluated"] == 2 and m["automated"] == 1 and m["abstained"] == 1
    assert m["coverage"] == 0.5 and m["abstention_rate"] == 0.5
    assert m["selective_risk"] is None and m["labelled_automated"] == 0   # never a fake 0
    assert m["pending_abstentions"] == 1
    assert m["by_outcome"] == {"ACCEPTED": 0, "REJECTED": 1, "ABSTAINED": 1}
    assert m["curve"] and m["curve"][0]["threshold"] == 0.0


def test_review_decision_labels_automated_cases_for_the_risk_metric(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "REJECTED"

    r = client.post(f"/api/v1/reviews/{review.id}/decision",
                    json={"decision": "APPROVE", "reason": "figure verified offline"})
    assert r.status_code == 200, r.text
    db.refresh(pred)
    assert pred.outcome == "REJECTED" and pred.human_gold_label == "CLEARED"
    assert pred.human_agreement == "INCORRECT"

    m = sp.live_metrics(db, org_id, "FACTUAL_CLAIM")
    assert m["labelled_automated"] == 1 and m["errors_on_automated"] == 1
    assert m["selective_risk"] == 1.0


def test_review_decision_closes_outstanding_abstentions(client, db, org_id, user_id):
    """Deciding the review is the reviewer's answer to the queue: the abstention is labelled and
    leaves the queue, but its automated outcome stays ABSTAINED and counts as neither right nor
    wrong, because Argus never made a call to judge."""
    _calibrated(db, org_id, user_id)
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["SUPPORTS"], confidence=0.1)
    pred = sp.evaluate_review(db, review)[0]
    db.commit()
    assert pred.outcome == "ABSTAINED"
    assert sp.live_metrics(db, org_id, "FACTUAL_CLAIM")["pending_abstentions"] == 1

    r = client.post(f"/api/v1/reviews/{review.id}/decision",
                    json={"decision": "APPROVE", "reason": "reviewer read the evidence"})
    assert r.status_code == 200, r.text
    db.refresh(pred)
    assert pred.outcome == "ABSTAINED" and pred.human_gold_label == "CLEARED"
    assert pred.human_action == "REVIEW_APPROVED" and pred.human_agreement is None
    assert pred.resolved_at is not None

    m = sp.live_metrics(db, org_id, "FACTUAL_CLAIM")
    assert m["pending_abstentions"] == 0 and m["labelled_automated"] == 0
    assert r.json()["abstention_count"] == 0
    ex = (db.query(EvaluationExample)
          .filter_by(org_id=org_id, source="HUMAN_RESOLUTION", review_id=review.id).one())
    assert "abstained conclusion" in ex.notes


# 9. ------------------------------------------------- existing workflows intact
def test_human_approval_rules_still_apply(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"],
                                              severity="CRITICAL")
    sp.evaluate_review(db, review)
    db.commit()
    blocked = client.post(f"/api/v1/reviews/{review.id}/decision",
                          json={"decision": "APPROVE", "reason": ""})
    assert blocked.status_code == 409 and "critical finding" in blocked.json()["detail"]
    approved = client.post(f"/api/v1/reviews/{review.id}/decision",
                           json={"decision": "APPROVE", "reason": "accepted by counsel",
                                 "override_critical": True})
    assert approved.status_code == 200, approved.text
    assert approved.json()["decision"] == "APPROVE"
    # A REJECT does not claim to know which conclusion was the offending one.
    pred = db.query(PredictionDecision).filter_by(review_id=review.id).one()
    assert pred.human_agreement is None


def test_rerun_supersedes_predictions_without_deleting_history(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])
    review.automated_decision = "REJECT"
    review.selective_explanation = "one automated violation"
    review.abstention_count = 0
    db.commit()
    pred_id = sp.evaluate_review(db, review)[0].id
    db.commit()

    assert orchestrator.reset_for_rerun(db, review) >= 0
    db.commit()
    db.refresh(finding)
    assert finding.state == "SUPERSEDED"
    stored = db.get(PredictionDecision, pred_id)
    assert stored.state == "SUPERSEDED" and stored.outcome == "REJECTED"   # history preserved
    assert review.automated_decision is None and review.selective_explanation == ""


def test_orchestrator_degrades_to_abstain_when_the_layer_errors(monkeypatch, db, org_id, user_id):
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])

    def boom(*a, **k):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(sp, "evaluate_review", boom)
    counts = orchestrator._selective_pass(db, review)
    assert counts == {"ACCEPTED": 0, "REJECTED": 0, "ABSTAINED": 0}
    assert review.automated_decision == "ABSTAIN" and review.status != "FAILED"
    assert "did not complete" in review.selective_explanation
    assert db.query(AuditEvent).filter_by(org_id=org_id, action="prediction.failed").count() == 1


def test_clean_review_gets_one_review_level_prediction(db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    item, version, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    db.delete(finding)
    db.commit()
    decisions = sp.evaluate_review(db, review)
    db.commit()
    assert len(decisions) == 1 and decisions[0].finding_id is None
    assert decisions[0].category == "BRAND_POLICY"
    assert sp.review_verdict(decisions)[0] in ("ACCEPT", "ABSTAIN")
    # Idempotent: a second pass over the same review adds nothing.
    assert sp.evaluate_review(db, review) == []


def test_explanation_phrasing_never_claims_zero_of_something():
    """The sentence is assembled from the evidence profile alone, so a case with no citations has
    to read as 'nothing was flagged', not as 'backed by 0 approved citations' — and a missing
    calibration number must drop out of the prose rather than be named as None."""
    empty = {"supporting": [], "conflicting": [], "context": [], "gaps": [], "unvalidated": 0}
    cited = {**empty, "supporting": [{"status": "APPROVED"}],
             "conflicting": [{"status": "APPROVED"}]}
    base = {"category": "FACTUAL_CLAIM", "calibrated": True, "score": 0.62, "threshold": 0.41,
            "alpha": 0.1, "gates": []}

    accepted = sp.explain({**base, "outcome": "ACCEPTED"}, None, empty, {})
    assert "0 approved" not in accepted and "flagged no violation under Factual claim" in accepted
    assert "backed by 1 approved citation" in sp.explain({**base, "outcome": "ACCEPTED"}, None, cited, {})

    rejected = sp.explain({**base, "outcome": "REJECTED"}, None, empty, {})
    assert "0 approved" not in rejected and "left without an approved rule" in rejected
    assert "contradicted by 1 approved rule" in sp.explain({**base, "outcome": "REJECTED"}, None, cited, {})

    statistical = sp.explain({**base, "outcome": "ABSTAINED"}, None, empty,
                             {"version": "factual_claim-004", "coverage": 0.55})
    assert "Score 0.620 is above the calibrated ceiling 0.410 " in statistical
    assert "(alpha=0.1, factual_claim-004, coverage 0.55)" in statistical
    assert "None" not in statistical
    # What is not recorded is not claimed: no run, no coverage, and no alpha.
    assert "(alpha=0.1)." in sp.explain({**base, "outcome": "ABSTAINED"}, None, empty, {})
    assert "ceiling 0.410." in sp.explain({**base, "outcome": "ABSTAINED", "alpha": None},
                                          None, empty, {})


# API surface ---------------------------------------------------------------
def test_calibration_api_shape_and_guards(client, db, org_id, user_id):
    seeded = client.post("/api/v1/calibration/demo-dataset")
    assert seeded.status_code == 201, seeded.text
    assert seeded.json()["created"] == 180 and seeded.json()["synthetic"] is True
    assert client.post("/api/v1/calibration/demo-dataset").json()["created"] == 0

    unlabelled = client.post("/api/v1/calibration/runs", json={"category": "ACCESSIBILITY"})
    assert unlabelled.status_code == 201 and unlabelled.json()["status"] == "INSUFFICIENT_DATA"
    assert unlabelled.json()["threshold"] is None
    assert client.post(f"/api/v1/calibration/runs/{unlabelled.json()['id']}/activate").status_code == 409
    forced = client.post(f"/api/v1/calibration/runs/{unlabelled.json()['id']}/activate",
                         params={"confirm_uncalibrated": True})
    assert forced.status_code == 200 and forced.json()["active"] is True

    run = client.post("/api/v1/calibration/runs",
                      json={"category": "FACTUAL_CLAIM", "include_demo": True})
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["status"] == "VALID" and body["n_demo"] == 60 and body["n_real"] == 0
    assert body["synthetic_only"] is True and len(body["dataset_hash"]) == 64
    assert body["coverage"] == 0.4 and body["selective_risk"] == 0.0
    assert [r["active"] for r in client.get("/api/v1/calibration/runs",
                                            params={"category": "FACTUAL_CLAIM"}).json()["items"]] == [True]

    # A score function change invalidates the recorded threshold.
    stale = db.get(CalibrationRun, uuid.UUID(body["id"]))
    stale.score_version = "older-score"
    stale.active = False
    db.commit()
    refused = client.post(f"/api/v1/calibration/runs/{body['id']}/activate")
    assert refused.status_code == 409 and "no longer in force" in refused.json()["detail"]

    ex = client.post("/api/v1/calibration/examples", json={
        "category": "brand_policy", "predicted_label": "CLEARED", "gold_label": "VIOLATION",
        "features": {"confidence": 0.99, "status": "SUPPORTED", "supporting": 0},
        "source": "IMPORTED", "notes": "reviewer override"})
    assert ex.status_code == 201, ex.text
    assert ex.json()["score"] == pytest.approx(0.003 + 0.25)   # recomputed, never trusted
    assert ex.json()["automating_it_would_be"] == "error"
    assert client.post("/api/v1/calibration/examples", json={
        "category": "FACTUAL_CLAIM", "gold_label": "MAYBE"}).status_code == 422
    edited = client.patch(f"/api/v1/calibration/examples/{ex.json()['id']}",
                          json={"gold_label": "CLEARED"})
    assert edited.json()["gold_label"] == "CLEARED"
    assert edited.json()["dataset_version"] == "1.1"   # monotonic revision, never an unbounded '*'
    retired = client.patch(f"/api/v1/calibration/examples/{ex.json()['id']}", json={"active": False})
    assert retired.json()["active"] is False
    assert client.patch("/api/v1/calibration/examples/%s" % uuid.uuid4(), json={"active": False}).status_code == 404
    assert client.get("/api/v1/calibration/examples", params={"source": "NOPE"}).status_code == 400
    assert client.get("/api/v1/calibration/examples", params={"category": "NOPE"}).status_code == 400
    assert client.post("/api/v1/calibration/runs", json={"category": "NOPE"}).status_code == 400


def test_evaluation_features_are_validated_at_the_boundary(client, db, org_id, user_id):
    """A feature the scorer cannot read is a 422, never a stored row that breaks every later run."""
    garbage = client.post("/api/v1/calibration/examples", json={
        "category": "FACTUAL_CLAIM", "gold_label": "VIOLATION",
        "features": {"confidence": "very confident"}})
    assert garbage.status_code == 422

    for bad in ({"confidence": 2}, {"confidence": -1}, {"supporting": -3},
                {"status": "x" * 200}, {"predicted_label": "CLEARED" * 30}):
        assert client.post("/api/v1/calibration/examples", json={
            "category": "FACTUAL_CLAIM", "gold_label": "VIOLATION", "features": bad}).status_code == 422

    created = client.post("/api/v1/calibration/examples", json={
        "category": "FACTUAL_CLAIM", "predicted_label": "VIOLATION", "gold_label": "VIOLATION",
        "features": {"confidence": 0.4, "status": "CONTRADICTED", "supporting": 2,
                     "reviewer_mood": "unhappy"}})
    assert created.status_code == 201, created.text
    stored = created.json()["features"]
    # What is persisted is exactly the score's input set: unrecognised keys are not kept, so a
    # later run cannot be reproduced from a field the scorer never consulted.
    assert "reviewer_mood" not in stored and stored["confidence"] == 0.4
    assert stored["conflict_unresolved"] is False and stored["state"] == "ACTIVE"

    merged = client.patch(f"/api/v1/calibration/examples/{created.json()['id']}",
                          json={"features": {"supporting": 5}})
    assert merged.status_code == 200, merged.text
    assert merged.json()["features"]["supporting"] == 5
    assert merged.json()["features"]["confidence"] == 0.4   # a patch must not reset untouched inputs

    version = merged.json()["dataset_version"]
    for _ in range(80):
        version = client.patch(f"/api/v1/calibration/examples/{created.json()['id']}",
                               json={"active": True}).json()["dataset_version"]
    assert version == "1.81" and len(version) <= 40   # 80 edits: the old scheme was 81 chars here
    assert _bump_dataset_version("x" * 60).endswith(".1")
    assert len(_bump_dataset_version("x" * 60)) == 40


def test_a_corrupt_example_score_is_quarantined_and_reported(client, db, org_id, user_id):
    """One unparseable row used to fail every calibration for the category with a 500."""
    from sqlalchemy import text

    seeded = client.post("/api/v1/calibration/demo-dataset", params={"category": "FACTUAL_CLAIM"})
    assert seeded.status_code == 201 and seeded.json()["created"] == 60
    # Written below the ORM on purpose: a value the Float column should never have held. SQLite
    # accepts a string there, Postgres accepts NaN — both are read back as not-a-score.
    row_id = db.execute(text("SELECT id FROM evaluation_examples WHERE category = 'FACTUAL_CLAIM' "
                             "ORDER BY created_at LIMIT 1")).scalar_one()
    db.execute(text("UPDATE evaluation_examples SET score = 'unreadable' WHERE id = :i"), {"i": row_id})
    db.commit()

    run = client.post("/api/v1/calibration/runs",
                      json={"category": "FACTUAL_CLAIM", "include_demo": True})
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["status"] == "VALID" and body["threshold"] is not None
    assert body["n_examples"] == 59 and body["n_demo"] == 59
    assert body["config"]["n_quarantined"] == 1 and body["config"]["n_requested"] == 60
    assert "Excluded from this fit: 1 example whose recorded score is not a number" in body["detail"]
    assert len(body["reproducible_from"]["dataset_hash"]) == 64


def test_the_scorer_reads_stored_features_without_crashing():
    """score_case and decide re-score rows written by older builds: degrade, never raise."""
    from app.services import calibration

    corrupt = {"confidence": "high", "supporting": [1, 2], "status": None, "ambiguous": "maybe",
               "unvalidated_citation": -5, "scope_matched": "sideways"}
    score = calibration.score_case(corrupt)
    # Every unparseable input falls back to the default that *raises* nonconformity, so a damaged
    # case is pushed toward abstention instead of being quietly automated.
    assert score == pytest.approx(0.30 + 0.25)
    out = calibration.decide(corrupt, category="FACTUAL_CLAIM",
                             calibration={"status": "VALID", "threshold": "not-a-threshold",
                                          "score_version": calibration.SCORE_VERSION})
    assert out["outcome"] == "ABSTAINED" and out["gates"] == ["NOT_CALIBRATED"]
    assert out["threshold"] is None
    assert calibration.decide({"severity": "CRITICAL"}, category="FACTUAL_CLAIM",
                              calibration=None)["outcome"] == "ABSTAINED"


def test_dashboard_summary_reports_method_and_distinguishes_synthetic(client, db, org_id, user_id):
    client.post("/api/v1/calibration/demo-dataset")
    client.post("/api/v1/calibration/runs", json={"category": "FACTUAL_CLAIM",
                                                  "include_demo": True})
    s = client.get("/api/v1/calibration/summary")
    assert s.status_code == 200, s.text
    body = s.json()
    assert set(body) == {"supported", "all_categories", "method", "config", "categories", "queue"}
    assert body["supported"] == ["FACTUAL_CLAIM", "BRAND_POLICY", "TONE_TERMINOLOGY"]
    assert "conformal" in body["method"]["description"]
    assert any("not a guarantee" in a for a in body["method"]["assumptions"])
    fc = next(c for c in body["categories"] if c["category"] == "FACTUAL_CLAIM")
    assert fc["supported"] is True and fc["calibration"]["status"] == "VALID"
    assert fc["calibration"]["demo_examples"] == 60 and fc["calibration"]["real_examples"] == 0
    assert fc["dataset"] == {"examples": 60, "labelled": 60, "demo": 60, "human_resolutions": 0,
                             "imported": 0, "score_version_mismatch": 0}
    assert fc["measured"]["evaluated"] == 0 and fc["measured"]["coverage"] is None
    vis = next(c for c in body["categories"] if c["category"] == "VISUAL_IDENTITY")
    assert vis["supported"] is False and vis["calibration"] is None
    assert body["queue"] == {"abstained": 0, "pending": 0, "resolved": 0, "by_category": {}}
    assert client.get("/api/v1/dashboard/summary").json()["abstentions"] == body["queue"]


def test_predictions_endpoint_and_tenant_isolation(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, _ = _finding_with_citations(db, org_id, user_id, ["SUPPORTS"], confidence=0.1)
    sp.evaluate_review(db, review)
    db.commit()
    mine = client.get("/api/v1/calibration/predictions", params={"review_id": review.id})
    assert mine.status_code == 200 and len(mine.json()["items"]) == 1
    assert client.get("/api/v1/calibration/predictions", params={"outcome": "NOPE"}).status_code == 400

    other_org = uuid.uuid4()
    assert sp.abstention_queue(db, other_org) == []
    assert sp.live_metrics(db, other_org, "FACTUAL_CLAIM")["evaluated"] == 0
    assert sp.category_summary(db, other_org)[0]["dataset"]["examples"] == 0
    # Another org may not resolve through this review.
    pred_id = mine.json()["items"][0]["id"]
    from app.core import deps
    from app.main import app
    saved = app.dependency_overrides[deps.get_org]
    class OtherUser:
        id = uuid.uuid4()

    app.dependency_overrides[deps.get_org] = lambda: deps.OrgContext(
        org_id=other_org, user=OtherUser(), role="ADMIN")
    assert client.post(f"/api/v1/reviews/{review.id}/predictions/{pred_id}/resolve",
                       json={"action": "FINDING_UPHELD", "reason": "not my tenant"}).status_code == 404
    assert client.get("/api/v1/calibration/abstentions").json()["items"] == []
    app.dependency_overrides[deps.get_org] = saved


def test_review_detail_carries_the_per_finding_and_review_predictions(client, db, org_id, user_id):
    _calibrated(db, org_id, user_id)
    _, _, review, finding = _finding_with_citations(db, org_id, user_id, ["CONTRADICTS"])
    sp.evaluate_review(db, review)
    review.automated_decision, review.selective_explanation = sp.review_verdict(
        db.query(PredictionDecision).filter_by(review_id=review.id).all())
    db.commit()
    detail = client.get(f"/api/v1/reviews/{review.id}").json()
    assert detail["review"]["automated_decision"] == "REJECT"
    assert detail["prediction"] is None                       # no review-level claim here
    assert detail["findings"][0]["prediction"]["outcome"] == "REJECTED"
    assert detail["findings"][0]["prediction"]["evidence"]["conflicting"]
    listing = client.get("/api/v1/reviews").json()
    assert listing[0]["automated_decision"] == "REJECT" and listing[0]["pending_abstentions"] == 0
    assert client.get("/api/v1/reviews", params={"abstained": True}).json() == []
