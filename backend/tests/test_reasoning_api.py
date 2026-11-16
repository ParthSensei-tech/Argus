"""API-level acceptance tests for retraction, targeted impact and the trace endpoint."""
import uuid

from app.models.audit import AuditEvent
from app.models.graph import ImpactEvent
from app.models.review import EvidenceReference, Review
from app.services import graph, reasoning
from app.schemas.enums import EntityType, Relation

from tests import helpers

TEXT = "we lead with 40% of the market"


def _wire_review_graph(db, org_id, review, cv, rule):
    """Mirror the edges _persist_results creates so traverse_dependents reaches the version."""
    review_node = graph.upsert_node(db, org_id, EntityType.REVIEW.value, review.id, "review")
    cv_node = graph.upsert_node(db, org_id, EntityType.CONTENT_VERSION.value, cv.id, "v1")
    k_node = graph.item_node(db, org_id, rule)
    graph.add_edge(db, org_id, cv_node, review_node, Relation.REVIEWED_UNDER.value, {})
    graph.add_edge(db, org_id, review_node, k_node, Relation.REVIEWED_UNDER.value, {})
    return k_node


def _stale_finding_setup(db, org_id, user_id):
    item, cv, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Market share", body="40%")
    db.add(EvidenceReference(org_id=org_id, finding_id=finding.id, knowledge_item_id=rule.id,
                             knowledge_version=1, excerpt="40%", relation="CONTRADICTS",
                             source_location={"page": 1}))
    ea = reasoning.record_extraction_assumption(db, org_id, review.id, cv.id)
    reasoning.record_finding_justification(db, org_id, review.id, finding.id, [(rule, 1)], ea)
    db.commit()
    return item, cv, review, finding, rule


def test_versioning_endpoint_invalidates_and_reports_impact(client, db, org_id, user_id):
    """9. A rule edit through the API stales dependent findings and opens an impact event."""
    _, _, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    r = client.post(f"/api/v1/knowledge/items/{rule.id}/versions",
                    json={"body": "35% share", "change_note": "corrected stat"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["impact_event_id"] and body["version"]["version"] == 2
    db.refresh(finding)
    assert finding.state == "STALE"
    detail = client.get(f"/api/v1/reviews/{review.id}")
    staled = [f for f in detail.json()["findings"] if f["id"] == str(finding.id)]
    assert staled and staled[0]["state"] == "STALE" and staled[0]["retraction_reason"]


def test_trace_endpoint_shape(client, db, org_id, user_id):
    """10. GET trace returns the full proof tree: justification, assumptions, citations, lineage."""
    _, _, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    r = client.get(f"/api/v1/reviews/{review.id}/findings/{finding.id}/trace")
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["conclusion_holds"] is True
    assert len(t["assumptions"]) == 3 and len(t["citations"]) == 1
    assert t["justification_tree"][0]["holds"] is True
    assert t["citations"][0]["pinned_version"] == 1
    # after a version bump the tree explains the defeat
    client.post(f"/api/v1/knowledge/items/{rule.id}/versions",
                json={"body": "35%", "change_note": "changed"})
    t2 = client.get(f"/api/v1/reviews/{review.id}/findings/{finding.id}/trace").json()
    assert t2["conclusion_holds"] is False
    assert t2["derived_status_at_as_of"] == "STALE"
    assert any(a["status"] == "WITHDRAWN" for a in t2["assumptions"])
    assert t2["rule_history"][0]["versions"][0]["version"] == 2
    t3 = client.get(f"/api/v1/reviews/{review.id}/findings/{finding.id}/trace",
                    params={"as_of": "not-a-date"})
    assert t3.status_code == 400
    t4 = client.get(f"/api/v1/reviews/{review.id}/findings/{finding.id}/trace",
                    params={"as_of": "2026-01-01T00:00:00+00:00"})
    assert t4.status_code == 200 and t4.json()["conclusion_holds"] is False


def test_reassess_is_targeted(client, db, org_id, user_id):
    """11. Reassess re-reviews only content versions with stale findings on the changed rule."""
    item, cv, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    # a second dependent content version with NO findings on this rule
    item2, cv2, review2, finding2 = helpers.make_review_with_finding(
        db, org_id, user_id,
        finding_kwargs={"original_text": "different claim", "explanation": "other"},
    )
    _wire_review_graph(db, org_id, review, cv, rule)
    _wire_review_graph(db, org_id, review2, cv2, rule)
    db.commit()

    r = client.post(f"/api/v1/knowledge/items/{rule.id}/versions",
                    json={"body": "35%", "change_note": "corrected"})
    event_id = r.json()["impact_event_id"]

    res = client.post(f"/api/v1/impact-events/{event_id}/reassess")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["targeted_stale_findings"] == 1
    assert len(body["new_reviews"]) == 1  # cv2 untouched: zero LLM spend there
    event = db.get(ImpactEvent, uuid.UUID(body["event_id"]))
    assert event.status == "REASSESSING"

    # A second click on the same event is refused, not re-run: each reassessment re-reviews content
    # and spends model requests, and the graph has not changed in between.
    twice = client.post(f"/api/v1/impact-events/{event_id}/reassess")
    assert twice.status_code == 409
    assert "already" in twice.json()["detail"]
    assert db.query(AuditEvent).filter(
        AuditEvent.action == "impact.reassess_started").count() == 1


def test_reassessing_settles_when_the_reassessment_lands(client, db, org_id, user_id):
    """11b. REASSESSING is a job, not a verdict: it must clear once the reviews it queued finish."""
    item, cv, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    _wire_review_graph(db, org_id, review, cv, rule)
    db.commit()

    r = client.post(f"/api/v1/knowledge/items/{rule.id}/versions",
                    json={"body": "35%", "change_note": "corrected"})
    event_id = r.json()["impact_event_id"]
    res = client.post(f"/api/v1/impact-events/{event_id}/reassess")
    dispatched = uuid.UUID(res.json()["new_reviews"][0])

    def listed_status():
        row = next(e for e in client.get("/api/v1/impact-events").json() if e["id"] == event_id)
        return row["status"]

    # The dispatched review is still queued (the test harness never runs it), so the event is
    # honestly still working.
    assert db.get(Review, dispatched).status == "QUEUED"
    assert listed_status() == "REASSESSING"

    db.get(Review, dispatched).status = "AWAITING_REVIEW"
    db.commit()

    assert listed_status() == "OPEN"
    settled = db.query(AuditEvent).filter(AuditEvent.action == "impact.reassess_settled").all()
    assert len(settled) == 1 and str(settled[0].entity_id) == str(uuid.UUID(event_id))
    # and the expensive action is available again instead of 409-ing forever
    assert client.post(f"/api/v1/impact-events/{event_id}/reassess").status_code == 200


def test_reassessing_does_not_double_dispatch(client, db, org_id, user_id):
    """11c. A review nobody has picked up yet is still work in progress — the event waits, it does
    not queue a second copy of the same expensive re-review."""
    item, cv, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    _wire_review_graph(db, org_id, review, cv, rule)
    db.commit()

    r = client.post(f"/api/v1/knowledge/items/{rule.id}/versions",
                    json={"body": "35%", "change_note": "corrected"})
    event_id = r.json()["impact_event_id"]
    queued = uuid.UUID(client.post(f"/api/v1/impact-events/{event_id}/reassess")
                       .json()["new_reviews"][0])

    for _ in range(3):
        status = next(e["status"] for e in client.get("/api/v1/impact-events").json()
                      if e["id"] == event_id)
        assert status == "REASSESSING"
    assert db.query(Review).filter(Review.content_version_id == cv.id,
                                   Review.id != review.id).count() == 1

    # The reaper, not the badge poll, is what ends a review that will never be picked up.
    db.get(Review, queued).status = "FAILED"
    db.commit()
    assert next(e["status"] for e in client.get("/api/v1/impact-events").json()
                if e["id"] == event_id) == "OPEN"


def test_rerun_of_a_review_nobody_ever_started_is_allowed(client, db, org_id, user_id):
    """12b. QUEUED is not "running": the worker died before picking the job up, and Re-run is the
    only way to get that content analysed, so refusing it would strand the review for good."""
    _, cv, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    review.status = "QUEUED"
    db.commit()

    assert client.post(f"/api/v1/reviews/{review.id}/rerun", json={}).status_code == 200

    db.refresh(review)
    review.status = "ANALYZING"
    db.commit()
    refused = client.post(f"/api/v1/reviews/{review.id}/rerun", json={})
    assert refused.status_code == 409 and "still running" in refused.json()["detail"]


def test_rerun_of_a_review_nobody_ever_started_is_allowed(client, db, org_id, user_id):
    """12b. QUEUED is not "running": the worker died before picking the job up, and Re-run is the
    only way to get that content analysed, so refusing it would strand the review for good."""
    _, cv, review, finding, rule = _stale_finding_setup(db, org_id, user_id)
    review.status = "QUEUED"
    db.commit()

    assert client.post(f"/api/v1/reviews/{review.id}/rerun", json={}).status_code == 200

    db.refresh(review)
    review.status = "ANALYZING"
    db.commit()
    refused = client.post(f"/api/v1/reviews/{review.id}/rerun", json={})
    assert refused.status_code == 409 and "still running" in refused.json()["detail"]


def test_rerun_supersedes_instead_of_deleting(client, db, org_id, user_id):
    """12. Re-running preserves prior conclusions as history (SUPERSEDED), detail shows only live ones."""
    _, _, review, finding, _ = _stale_finding_setup(db, org_id, user_id)
    r = client.post(f"/api/v1/reviews/{review.id}/rerun", json={})
    assert r.status_code == 200, r.text
    db.refresh(finding)
    assert finding.state == "SUPERSEDED"
    assert "re-run" in (finding.retraction_reason or "")
    detail = client.get(f"/api/v1/reviews/{review.id}").json()
    assert all(f["id"] != str(finding.id) for f in detail["findings"])
    rerun = db.query(AuditEvent).filter(AuditEvent.action == "review.rerun").first()
    assert rerun and rerun.payload["superseded_findings"] >= 1
