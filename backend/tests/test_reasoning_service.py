"""Acceptance criteria for the provenance-aware non-monotonic reasoning engine (service level)."""
import uuid
from datetime import datetime, timezone

import pytest

from tests import helpers

from app.agents import a6_adjudication
from app.models.knowledge import KnowledgeItem
from app.models.reasoning import Assumption, FindingJustification
from app.models.review import EvidenceReference, ReviewFinding
from app.services import knowledge, reasoning

TEXT = "we lead with 40% of the market"


def _a6_conflict(db, review, sup_item, deft_item, sup_version=None, deft_version=None):
    payloads = [
        helpers.specialist_payload(3, [helpers.agent_finding(TEXT, "SUPPORTED", sup_item, version=sup_version)]),
        helpers.specialist_payload(4, [helpers.agent_finding(TEXT, "CONTRADICTED", deft_item,
                                                            severity="CRITICAL", version=deft_version,
                                                            category="BRAND_POLICY")]),
    ]
    result = a6_adjudication.run(db, review, payloads)
    return result.payload, result.model


def test_justifications_pin_exact_rule_versions(db, org_id, user_id):
    """1. Every conclusion records a provenance expression pinning the knowledge versions used."""
    item, version, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    rule = helpers.make_rule(db, org_id, user_id, title="Market facts", body="40% is stale")
    db.add(EvidenceReference(org_id=org_id, finding_id=finding.id, knowledge_item_id=rule.id,
                             knowledge_version=1, excerpt="35%", relation="CONTRADICTS",
                             source_location={"page": 2}))
    ea = reasoning.record_extraction_assumption(db, org_id, review.id, version.id)
    j = reasoning.record_finding_justification(db, org_id, review.id, finding.id, [(rule, 1)], ea)
    db.commit()

    assert len(j.justification["any_of"][0]["all_of"]) == 3
    ids = [r["id"] for r in j.justification["any_of"][0]["all_of"]]
    assumptions = db.query(Assumption).filter(Assumption.id.in_([uuid.UUID(i) for i in ids])).all()
    kinds = {a.kind for a in assumptions}
    assert {"EXTRACTION_TRUSTED", "EVIDENCE_AUTHORITATIVE", "RULE_APPLIES"} <= kinds
    pinned = [a for a in assumptions if a.kind == "EVIDENCE_AUTHORITATIVE"]
    assert pinned[0].basis["knowledge_item_id"] == str(rule.id)
    assert pinned[0].basis["knowledge_version"] == 1
    assert all(a.status == "ACTIVE" for a in assumptions)


def test_rule_version_change_stales_dependents_without_deleting(db, org_id, user_id):
    """2/3. v1->v2 withdraws assumptions and marks ONLY dependent conclusions stale; nothing is deleted."""
    item, version, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Market share", body="40%")
    other = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Unrelated fact", body="x")

    # second review that depends on the untouched rule only
    item2, version2, review2, finding2 = helpers.make_review_with_finding(db, org_id, user_id)
    ea2 = reasoning.record_extraction_assumption(db, org_id, review2.id, version2.id)
    reasoning.record_finding_justification(db, org_id, review2.id, finding2.id, [(other, 1)], ea2)

    ea = reasoning.record_extraction_assumption(db, org_id, review.id, version.id)
    reasoning.record_finding_justification(db, org_id, review.id, finding.id, [(rule, 1)], ea)
    db.commit()

    knowledge.create_version(db, org_id, user_id, rule, "35% share", None, "corrected stat")
    db.commit()
    db.refresh(finding)
    db.refresh(finding2)

    assert finding.state == "STALE"
    assert finding.retraction_reason  # explains why
    assert finding2.state == "ACTIVE"  # targeted, not blanket
    # nothing deleted
    assert db.get(ReviewFinding, finding.id) is not None
    assert db.query(FindingJustification).filter_by(finding_id=finding.id).count() == 1
    j = db.query(FindingJustification).filter_by(finding_id=finding.id).first()
    assert j.defeated_by["withdrawn_assumption_ids"]
    withdrawn = db.query(Assumption).filter(Assumption.status == "WITHDRAWN").all()
    assert withdrawn and all(a.basis["knowledge_version"] == 1 for a in withdrawn)


def test_point_in_time_trace(db, org_id, user_id):
    """4. The trace answers 'why did we believe this then?' for a past instant."""
    item, version, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Market share", body="40%")
    db.add(EvidenceReference(org_id=org_id, finding_id=finding.id, knowledge_item_id=rule.id,
                             knowledge_version=1, excerpt="40%", relation="CONTRADICTS",
                             source_location={"page": 1}))
    ea = reasoning.record_extraction_assumption(db, org_id, review.id, version.id)
    reasoning.record_finding_justification(db, org_id, review.id, finding.id, [(rule, 1)], ea)
    db.commit()

    t1 = datetime.now(timezone.utc)
    import time
    time.sleep(0.05)  # ensure withdrawn_at is strictly after t1 on coarse clocks
    knowledge.create_version(db, org_id, user_id, rule, "35%", None, "corrected")
    db.commit()

    past = reasoning.build_trace(db, org_id, finding, review, t1)
    future = reasoning.build_trace(db, org_id, finding, review)
    assert past["conclusion_holds"] is True
    assert future["conclusion_holds"] is False
    assert future["citations"][0]["superseded"] is True
    assert {v["version"] for v in future["rule_history"][0]["versions"]} == {1, 2}
    assert any(v["cited"] for v in future["rule_history"][0]["versions"])


def _assert_no_llm(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("LLM must not resolve policy conflicts")
    monkeypatch.setattr(a6_adjudication, "chat_structured_safe", _boom)


def test_priority_ladder_resolves_conflict_without_llm(db, org_id, user_id, monkeypatch):
    """5. Higher-priority rule defeats the lower one deterministically; LLM never involved."""
    _assert_no_llm(monkeypatch)
    item, version, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    low = helpers.make_rule(db, org_id, user_id, title="Marketing claim", body="b")
    legal = helpers.make_rule(db, org_id, user_id, title="Legal policy", body="b", priority=10)

    payload, model = _a6_conflict(db, review, low, legal)
    assert model == "deterministic-adjudication"
    conflict = payload["conflicts"][0]
    assert conflict["escalated_to_human"] is False
    assert conflict["winner_key"].startswith("a4")
    by_key = {f["finding_key"]: f for f in payload["consolidated"]}
    assert by_key[conflict["winner_key"]]["kept"] is True
    loser = by_key[conflict["defeated_keys"][0]]
    assert loser["kept"] is False and loser["defeated_by"] == conflict["winner_key"]
    # the surviving CONTRADICTED conclusion keeps CRITICAL risk; the defeated SUPPORTED one is out
    assert payload["risk"] == "CRITICAL"
    assert all(not f["human_action_required"] for f in payload["consolidated"])


def test_declared_exception_yields(db, org_id, user_id, monkeypatch):
    """6. A rule that lists another rule in exceptions yields to it."""
    _assert_no_llm(monkeypatch)
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    strict = helpers.make_rule(db, org_id, user_id, title="Strict rule", body="b", priority=5)
    yielding = helpers.make_rule(db, org_id, user_id, title="Yielding rule", body="b", priority=0,
                                 exceptions=[str(strict.id)])

    payload, _ = _a6_conflict(db, review, yielding, strict)
    conflict = payload["conflicts"][0]
    assert conflict["winner_key"] == "a4f0"
    assert "exception" in conflict["criterion"]


def test_scope_specificity_and_recency(db, org_id, user_id, monkeypatch):
    """7. Narrower scope wins; otherwise the newer rule version wins."""
    _assert_no_llm(monkeypatch)
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    general = helpers.make_rule(db, org_id, user_id, title="General", body="b")
    narrow = helpers.make_rule(db, org_id, user_id, title="Narrow", body="b",
                               scope={"channel": "social", "audience": "enterprise"})
    payload, _ = _a6_conflict(db, review, general, narrow)
    assert "scope" in payload["conflicts"][0]["criterion"]
    assert payload["conflicts"][0]["winner_key"] == "a4f0"

    evolving = helpers.make_rule(db, org_id, user_id, title="Evolving", body="b", versions=2)
    payload2, _ = _a6_conflict(db, review, evolving, evolving, sup_version=1, deft_version=2)
    assert payload2["conflicts"][0]["winner_key"] == "a4f0"
    assert "version" in payload2["conflicts"][0]["criterion"]


def test_unrankable_conflict_escalates_to_human(db, org_id, user_id, monkeypatch):
    """8. No strict order -> both findings survive and a human decides; nothing silently resolved."""
    _assert_no_llm(monkeypatch)
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    r1 = helpers.make_rule(db, org_id, user_id, title="Rule one", body="b")
    r2 = helpers.make_rule(db, org_id, user_id, title="Rule two", body="b")

    payload, _ = _a6_conflict(db, review, r1, r2)
    conflict = payload["conflicts"][0]
    assert conflict["escalated_to_human"] is True
    assert "winner_key" not in conflict
    assert payload["human_review_required"] is True
    by_key = {f["finding_key"]: f for f in payload["consolidated"]}
    assert all(f["kept"] and f["human_action_required"] for f in by_key.values())
    assert payload["unresolved_questions"]

    # unrankable also when a finding cites no rule at all
    naked = {"category": "BRAND_POLICY", "severity": "MAJOR", "status": "VIOLATION",
             "confidence": 0.8, "original_text": TEXT, "source_location": {},
             "explanation": "no evidence", "evidence": []}
    payload2 = a6_adjudication.run(db, review, [
        helpers.specialist_payload(3, [helpers.agent_finding(TEXT, "SUPPORTED", r1)]),
        helpers.specialist_payload(4, [naked]),
    ]).payload
    assert payload2["conflicts"][0]["escalated_to_human"] is True


def test_deduplication_still_works(db, org_id, user_id, monkeypatch):
    """9. Same text from two agents stays one conclusion with traceability."""
    _assert_no_llm(monkeypatch)
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    rule = helpers.make_rule(db, org_id, user_id, title="Shared", body="b")
    dup = helpers.agent_finding(TEXT, "UNSUPPORTED", rule)
    payload = a6_adjudication.run(db, review, [
        helpers.specialist_payload(3, [helpers.agent_finding(TEXT, "UNSUPPORTED", rule), dup]),
    ]).payload
    first, second = payload["consolidated"]
    assert first["kept"] is True
    assert second["kept"] is False and second["dedupe_of"] == first["finding_key"]
