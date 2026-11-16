"""Constraint-based minimal repair engine: Stage B constraint derivation, Stage D CP-SAT
optimisation, Stage E deterministic verification, flow integration (acceptance scenario),
API + RBAC + tenant isolation."""
import uuid

import pytest

from app.ai.adapter import StructuredResult
from app.models.content import ContentItem, ContentVersion
from app.models.knowledge import KnowledgeItem
from app.models.repair import Repair
from app.models.review import EvidenceReference, Review, ReviewFinding
from app.schemas.enums import ReviewStatus
from app.schemas.repair import Candidate, ConstraintRecord, SegmentPlan
from app.services import repair as R
from app.services import repair_flow

TEXT = "India's number one financial app. Trusted by 10 million users. Get guaranteed returns today."

KB_FACT = {"item_id": "k-fact", "version": 1, "type": "FACT", "title": "Approved user base",
          "body": "The app is used by 2 million verified users.",
          "structured": {"metric": "users", "value": "2 million"}}
KB_BAN = {"item_id": "k-ban", "version": 1, "type": "PROHIBITED_TERM",
          "title": "Banned guarantee wording", "body": "Guarantee language is prohibited.",
          "structured": {"term": "guaranteed"}}
KB = {KB_FACT["item_id"]: KB_FACT, KB_BAN["item_id"]: KB_BAN}


def _findings():
    return [
        {"id": "F1", "status": "UNSUPPORTED", "severity": "MAJOR", "category": "FACTUAL_CLAIM",
         "original_text": "India's number one financial app", "explanation": "ranking not approved",
         "human_action_required": False, "char_start": 0, "evidence": []},
        {"id": "F2", "status": "OUTDATED", "severity": "MAJOR", "category": "FACTUAL_CLAIM",
         "original_text": "Trusted by 10 million users", "explanation": "figure outdated",
         "human_action_required": False, "char_start": TEXT.find("Trusted"),
         "evidence": [{"knowledge_item_id": "k-fact", "relation": "CONTRADICTS", "excerpt": "2 million"}]},
        {"id": "F3", "status": "VIOLATION", "severity": "MAJOR", "category": "TONE_TERMINOLOGY",
         "original_text": "guaranteed",
         "explanation": "Prohibited term 'guaranteed' is not allowed by approved brand terminology.",
         "human_action_required": False, "char_start": TEXT.find("guaranteed"),
         "evidence": [{"knowledge_item_id": "k-ban", "relation": "CONTRADICTS", "excerpt": "guaranteed"}]},
    ]


def _constraints():
    segments = R.split_segments(TEXT)
    cta_idx, cta_phr = R.detect_cta(segments)
    return R.build_constraints(_findings(), dict(KB), segments, cta_idx, cta_phr, [])


def _plan(index, text, cids, options):
    p = SegmentPlan(index=index, text=text, char_start=TEXT.find(text), char_end=TEXT.find(text) + len(text),
                    constraint_ids=cids)
    for o in options:
        o.costs = R.candidate_cost(text, o.text)
        o.cost_total = o.costs["total"]
    p.options = options
    return p


# ---------------- Stage A ----------------

def test_split_segments_preserve_exact_positions():
    segs = R.split_segments(TEXT)
    assert len(segs) == 3
    for s in segs:
        assert TEXT[s["char_start"]:s["char_end"]] == s["text"]


def test_split_segments_multiline_and_single_sentence():
    assert [s["text"] for s in R.split_segments("Hello world")] == ["Hello world"]
    multi = R.split_segments("Line one.\n\nLine two?")
    assert [s["text"] for s in multi] == ["Line one.", "Line two?"]


# ---------------- Stage B ----------------

def test_unsupported_claim_creates_hard_removal_constraint():
    cs, unres = _constraints()
    c = next((c for c in cs if c.kind == "unsupported_claim"), None)
    assert c and c.category == "HARD" and c.source_finding_id == "F1"
    assert c.params["phrase"] == "India's number one financial app"
    assert c.segment_indexes == [0]
    assert c.source_knowledge == {}  # no fabricated policy attribution


def test_outdated_figure_creates_stale_and_must_contain_pair():
    cs, _ = _constraints()
    stale = next(c for c in cs if c.kind == "stale_figure")
    contain = next(c for c in cs if c.kind == "must_contain")
    assert stale.params == {"stale": "10 million", "approved": "2 million"}
    assert stale.segment_indexes == [1]
    assert stale.source_knowledge["item_id"] == "k-fact"
    assert contain.params["phrase"] == "2 million" and contain.params["action"] is None


def test_prohibited_term_from_cited_knowledge():
    cs, _ = _constraints()
    term = next(c for c in cs if c.kind == "forbidden_term")
    assert term.params["term"] == "guaranteed"
    assert term.segment_indexes == [2]
    assert term.source_knowledge["item_id"] == "k-ban"


def test_prohibited_term_falls_back_to_explanation_when_item_not_citable():
    f = _findings()[2]
    f["evidence"] = []
    kb_wo_ban = {k: v for k, v in KB.items() if k != "k-ban"}
    cs, _ = R.build_constraints([f], kb_wo_ban, R.split_segments(TEXT), [], [], [])
    assert any(c.kind == "forbidden_term" and c.params["term"] == "guaranteed" for c in cs)


def test_required_disclaimer_becomes_append_constraint():
    segs = R.split_segments(TEXT)
    f = {"id": "F9", "status": "VIOLATION", "severity": "MAJOR", "category": "BRAND_POLICY",
         "original_text": "",
         "explanation": "Required disclaimer missing for channel 'web': \"Terms apply.\"",
         "human_action_required": False, "char_start": None, "evidence": []}
    cs, unres = R.build_constraints([f], {}, segs, [], [], [])
    c = next(c for c in cs if c.kind == "must_contain")
    assert c.params == {"phrase": "Terms apply.", "action": "append"}


def test_violation_without_span_uses_verbatim_quoted_copy():
    """Live-data case: an agent-4 policy finding carries no original_text but quotes the offending
    copy in its explanation. The quote that exists verbatim in the content becomes the constraint."""
    segs = R.split_segments(TEXT)
    f = {"id": "FQ", "status": "VIOLATION", "severity": "MAJOR", "category": "BRAND_POLICY",
         "original_text": None, "human_action_required": False, "char_start": None, "evidence": [],
         "explanation": "The phrase 'Get guaranteed returns today' is an absolute guarantee. "
                        "Per policy d8abcafc (version 2) 'No absolute guarantees.' is allowed."}
    cs, unres = R.build_constraints([f], {}, segs, [], [], [])
    mc = next(c for c in cs if c.kind == "must_change")
    assert mc.params["phrase"] == "Get guaranteed returns today"
    assert mc.segment_indexes == [2]
    assert not any("not locatable" in u for u in unres)

    # a finding that quotes nothing from the content still lands in unresolved
    f2 = dict(f, id="FQ2", explanation="Policy d8abcafc (version 2) forbids 'No absolute guarantees.'.")
    cs2, unres2 = R.build_constraints([f2], {}, segs, [], [], [])
    assert not [c for c in cs2 if c.kind == "must_change"]
    assert any("not locatable" in u for u in unres2)


def test_required_term_missing_and_ambiguous_land_in_unresolved():
    segs = R.split_segments(TEXT)
    f1 = {"id": "FA", "status": "VIOLATION", "severity": "MINOR", "category": "TONE_TERMINOLOGY",
          "original_text": "", "explanation": "Required term 'NexusPay' is missing from the content.",
          "human_action_required": False, "char_start": None, "evidence": []}
    f2 = {"id": "FB", "status": "AMBIGUOUS", "severity": "MAJOR", "category": "BRAND_POLICY",
          "original_text": "", "explanation": "two rules conflict", "human_action_required": True,
          "char_start": None, "evidence": []}
    cs, unres = R.build_constraints([f1, f2], {}, segs, [], [], [])
    assert not [c for c in cs if c.category == "HARD"]
    assert len(unres) == 2


def test_supported_findings_yield_no_hard_constraints():
    segs = R.split_segments(TEXT)
    f = {"id": "FS", "status": "SUPPORTED", "severity": "CRITICAL", "category": "FACTUAL_CLAIM",
         "original_text": "Trusted by 10 million users", "explanation": "ok", "human_action_required": False,
         "char_start": 34, "evidence": []}
    cs, unres = R.build_constraints([f], {}, segs, [], [], [])
    assert not [c for c in cs if c.category == "HARD"]


def test_soft_constraints_are_explicit_with_weights():
    cs, _ = _constraints()
    soft = {c.kind: c for c in cs if c.category == "SOFT"}
    for kind in ("preserve_cta", "minimize_edit_distance", "minimize_edits", "preserve_tone",
                 "preserve_intent", "preserve_terminology"):
        assert kind in soft and soft[kind].id.startswith("S")
    assert soft["preserve_cta"].priority > soft["preserve_tone"].priority


# ---------------- Stage C helpers / screening ----------------

def test_candidate_screening_flags_hard_violations():
    cs, _ = _constraints()
    forbidden = [c for c in cs if c.kind == "forbidden_term"]
    assert R.screen_hard("Get guaranteed returns.", forbidden) == [forbidden[0].id]
    assert R.screen_hard("Get started today.", forbidden) == []


def test_screening_rejects_whole_sentence_unsupported_claim_kept_as_is():
    """Live-data regression: a claim phrase ending in punctuation must still be detected,
    otherwise the 'keep' option slips through hard screening."""
    from app.services.terminology import contains_phrase

    assert contains_phrase(TEXT, "India's number one financial app.")
    assert not contains_phrase(TEXT, "")
    assert not contains_phrase("", "guaranteed")

    cs, _ = _constraints()
    claim = [c for c in cs if c.kind == "unsupported_claim"]
    assert R.screen_hard("India's number one financial app.", claim) == [claim[0].id]
    assert R.screen_hard("Explore our financial app.", claim) == []


def test_cta_loss_dominates_costs():
    base = R.candidate_cost("Get started today.", "Get started today.", is_cta=True,
                            cta_phrases=["get started"])
    lost = R.candidate_cost("Get started today.", "See you around.", is_cta=True,
                            cta_phrases=["get started"])
    assert base["cta_loss"] == 0 and lost["cta_loss"] > 0
    assert lost["total"] - base["total"] >= lost["cta_loss"]


# ---------------- Stage D ----------------

def _solver_plans():
    segs = R.split_segments(TEXT)
    cs, _ = _constraints()
    hard = [c for c in cs if c.category == "HARD"]
    by_seg: dict[int, list] = {s["index"]: [] for s in segs}
    for c in hard:
        for i in c.segment_indexes:
            by_seg[i].append(c)
    plans = []
    good = {0: "Explore our financial app.", 1: "Trusted by 2 million users.", 2: "Get started today."}
    for s in segs:
        if not by_seg[s["index"]]:
            plans.append(SegmentPlan(index=s["index"], text=s["text"], char_start=s["char_start"],
                                     char_end=s["char_end"]))
            continue
        keep = Candidate(text=s["text"], source="keep",
                         hard_ok=not R.screen_hard(s["text"], by_seg[s["index"]]))
        g = Candidate(text=good[s["index"]], source="llm")
        g.hard_ok = not R.screen_hard(g.text, by_seg[s["index"]])
        rm = Candidate(text="", source="remove")
        plans.append(_plan(s["index"], s["text"], [c.id for c in by_seg[s["index"]]], [keep, g, rm]))
    return plans, cs


def test_solver_selects_minimal_feasible_candidate_deterministically():
    plans, cs = _solver_plans()
    res = R.solve(plans, cs)
    assert res["status"] == "OPTIMAL"
    assert res["solver"] == "CP-SAT"
    assert set(res["selections"].values()) == {1}  # every segment: the good candidate
    second = R.solve(plans, cs)
    assert second["selections"] == res["selections"]  # bit-reproducible
    R.apply_selections(plans, res)
    repaired, appends = R.assemble(TEXT, plans, cs)
    assert repaired == "Explore our financial app. Trusted by 2 million users. Get started today."
    assert appends == []


def test_solver_rejects_candidate_violating_hard_constraint():
    segs = R.split_segments(TEXT)
    p = _plan(2, segs[2]["text"], ["C1"], [
        Candidate(text="Big guaranteed returns!", source="llm", hard_ok=False),
        Candidate(text="Returns may vary.", source="llm")])
    cs = [ConstraintRecord(id="C1", category="HARD", kind="forbidden_term",
                           params={"term": "guaranteed"}, segment_indexes=[2], explanation="x")]
    res = R.solve([p], cs)
    assert res["status"] in ("OPTIMAL", "FEASIBLE")
    assert res["selections"] == {"2": 1}


def test_solver_reports_infeasible_when_nothing_satisfies_constraints():
    segs = R.split_segments(TEXT)
    p = _plan(2, segs[2]["text"], ["C1"], [
        Candidate(text="guaranteed returns are assured", source="llm", hard_ok=False),
        Candidate(text="keep", source="keep", hard_ok=False)])
    cs = [ConstraintRecord(id="C1", category="HARD", kind="forbidden_term",
                           params={"term": "guaranteed"}, segment_indexes=[2], explanation="x")]
    res = R.solve([p], cs)
    assert res["status"] == "NO_FEASIBLE_REPAIR"
    assert "segment 2" in res["reason"]


def test_conflicting_constraints_report_no_feasible_repair_not_invalid_correction():
    # must contain 'guaranteed' (as approved term) while forbidden elsewhere in same segment
    segs = R.split_segments(TEXT)
    p = _plan(2, segs[2]["text"], ["C1", "C2"], [
        Candidate(text="guaranteed", source="llm", hard_ok=False),
        Candidate(text="", source="remove", hard_ok=False)])
    cs = [ConstraintRecord(id="C1", category="HARD", kind="forbidden_term", params={"term": "guaranteed"},
                           segment_indexes=[2], explanation="x"),
          ConstraintRecord(id="C2", category="HARD", kind="must_contain", params={"phrase": "guaranteed"},
                           segment_indexes=[], explanation="y")]
    res = R.solve([p], cs)
    assert res["status"] == "NO_FEASIBLE_REPAIR"


# ---------------- Stage E deterministic ----------------

def test_hard_verification_flags_surviving_violation():
    plans, cs = _solver_plans()
    checks = R.hard_verification(TEXT, TEXT, plans, cs)
    failing = [c for c in checks if not c["passed"]]
    assert {c["constraint_id"] for c in failing} >= {"C1", "C2", "C4"}  # original text fails everything


def test_verified_repair_passes_every_hard_check():
    plans, cs = _solver_plans()
    res = R.solve(plans, cs)
    R.apply_selections(plans, res)
    repaired, _ = R.assemble(TEXT, plans, cs)
    checks = R.hard_verification(repaired, TEXT, plans, cs)
    assert all(c["passed"] for c in checks)
    assert any(c["kind"] == "untouched_segments" for c in checks)


def test_integrity_check_detects_lost_untouched_text():
    intro = "Welcome to our launch page. "
    segs = R.split_segments(intro + TEXT)
    shifted = [{**s, "char_start": s["char_start"] + len(intro), "char_end": s["char_end"] + len(intro)}
               for s in segs]
    plans, cs = _solver_plans()
    for p in plans:
        s = shifted[p.index + 1]
        p.char_start, p.char_end = s["char_start"], s["char_end"]
    R.apply_selections(plans, R.solve(plans, cs))
    repaired, _ = R.assemble(intro + TEXT, plans, cs)

    ok, detail = R.integrity_check(intro + TEXT, repaired, plans)
    assert ok is True and "preserved" in detail
    ok2, detail2 = R.integrity_check(intro + TEXT, repaired.replace("launch page", "landing page"), plans)
    assert ok2 is False and "untouched text lost" in detail2


def test_assemble_leaves_unaffected_segments_byte_identical():
    intro = "Welcome to our launch page. "
    body = TEXT
    segs = R.split_segments(intro + body)
    shifted = [{**s, "char_start": s["char_start"] + len(intro), "char_end": s["char_end"] + len(intro)}
               for s in segs]
    plans, cs = _solver_plans()
    for p in plans:  # remap to shifted document segments 1..3
        s = shifted[p.index + 1]
        p.char_start, p.char_end = s["char_start"], s["char_end"]
    res = R.solve(plans, cs)
    R.apply_selections(plans, res)
    repaired, _ = R.assemble(intro + body, plans, cs)
    assert repaired.startswith(intro)


# ---------------- Flow integration ----------------

def _provider(mapping):
    def fake(*, role, system, user, schema, dev_default=None, images=None):
        payload = mapping.get(schema.__name__)
        if payload is None:
            raise AssertionError(f"unexpected schema requested: {schema.__name__}")
        return StructuredResult(payload, "fake-provider", 100, 40, "live")
    return fake


ACCEPT_CANDIDATES = {"candidates": [
    {"segment_index": 0, "text": "Explore our financial app.", "rationale": "drop unapproved ranking",
     "preserves_cta": True, "introduces_new_claims": False},
    {"segment_index": 0, "text": "Ranked number one by us.", "rationale": "bad",
     "preserves_cta": True, "introduces_new_claims": True},
    {"segment_index": 1, "text": "Trusted by 2 million users.", "rationale": "approved figure",
     "preserves_cta": True, "introduces_new_claims": False},
    {"segment_index": 2, "text": "Get started today.", "rationale": "approved compliant CTA",
     "preserves_cta": True, "introduces_new_claims": False},
    {"segment_index": 2, "text": "Ask your advisor about returns.", "rationale": "drops the CTA",
     "preserves_cta": False, "introduces_new_claims": False},
]}


def _seed_review(db, org_id, user_id, text=TEXT):
    item = ContentItem(org_id=org_id, title="Loan push", input_type="TEXT", created_by=user_id,
                      channel="web", content_type="landing", audience="prospects")
    db.add(item)
    db.flush()
    cv = ContentVersion(org_id=org_id, content_id=item.id, version=1, raw_text=text,
                        canonical={"full_text": text, "input_type": "TEXT"}, sha256="a" * 64)
    db.add(cv)
    db.flush()
    review = Review(org_id=org_id, content_version_id=cv.id, created_by=user_id,
                    status=ReviewStatus.AWAITING_REVIEW.value)
    db.add(review)
    db.flush()
    kb_ids = {}
    for key, k in KB.items():
        ki = KnowledgeItem(org_id=org_id, type=k["type"], title=k["title"], body=k["body"],
                           structured=k["structured"], status="APPROVED", current_version=1,
                           created_by=user_id, approved_by=user_id)
        db.add(ki)
        db.flush()
        kb_ids[key] = ki.id
    fdefs = [
        ("UNSUPPORTED", "FACTUAL_CLAIM", "MAJOR", "India's number one financial app",
         "Ranking claim is not supported by approved knowledge.", None),
        ("OUTDATED", "FACTUAL_CLAIM", "MAJOR", "Trusted by 10 million users",
         "Figure conflicts with approved fact.", "k-fact"),
        ("VIOLATION", "TONE_TERMINOLOGY", "MAJOR", "guaranteed",
         "Prohibited term 'guaranteed' is not allowed by approved brand terminology.", "k-ban"),
    ]
    for status, category, severity, orig, expl, kbkey in fdefs:
        f = ReviewFinding(org_id=org_id, review_id=review.id, agent_id=3, category=category,
                          severity=severity, status=status, original_text=orig, explanation=expl,
                          source_location={})
        db.add(f)
        db.flush()
        if kbkey:
            db.add(EvidenceReference(org_id=org_id, finding_id=f.id, knowledge_item_id=kb_ids[kbkey],
                                     knowledge_version=1, excerpt="approved", relation="CONTRADICTS"))
    db.commit()
    return item, cv, review, kb_ids


def _new_repair(db, review, cv, user_id, text=TEXT):
    repair = Repair(org_id=review.org_id, review_id=review.id, content_version_id=cv.id,
                    original_text=text, created_by=user_id)
    db.add(repair)
    db.commit()
    return repair


def test_acceptance_scenario_end_to_end(db, org_id, user_id, monkeypatch):
    """Section 3 acceptance: ranking removed, figure corrected, guarantee removed, CTA kept,
    unrelated content untouched — via real constraints + real CP-SAT + provider stub for text."""
    _, cv, review, _ = _seed_review(db, org_id, user_id)
    repair = _new_repair(db, review, cv, user_id)
    provider = _provider({
        "DecompositionLLM": {"intent": "Promote the financial app to prospects",
                             "tone": "confident promotional",
                             "cta_segment_indexes": [2], "cta_phrases": ["today"]},
        "CandidatesLLM": ACCEPT_CANDIDATES,
        "SemanticVerificationLLM": {"passed": True, "meaning_preserved": True, "intent_preserved": True,
                                    "cta_preserved": True, "terminology_ok": True, "tone_ok": True,
                                    "new_unsupported_claims": [], "reasons": []},
    })
    monkeypatch.setattr(repair_flow, "chat_structured_safe", provider)
    repair_flow.execute_repair(db, repair.id)
    db.refresh(repair)
    assert repair.status == "REPAIRABLE", (repair.status, repair.error)
    assert repair.repaired_text == "Explore our financial app. Trusted by 2 million users. Get started today."
    v = repair.verification
    assert v["hard_passed"] is True and v["semantic"]["ran"] is True and v["verified_compliant"] is True
    assert repair.human_review_required is False
    assert repair.solver["status"] == "OPTIMAL" and repair.solver["solver"] == "CP-SAT"
    cats = {c["category"] for c in repair.constraints}
    assert cats == {"HARD", "SOFT"}
    kinds = {c["kind"] for c in repair.constraints if c["category"] == "HARD"}
    assert {"unsupported_claim", "stale_figure", "must_contain", "forbidden_term"} <= kinds
    assert len(repair.explanation) == 3 and len(repair.diff) > 0
    assert any("new factual claim" in u.lower() for u in repair.unresolved)  # discarded flagged candidate
    assert repair.model == "fake-provider"
    # each change traces to a finding + policy
    changed = {e["segment_index"]: e for e in repair.explanation}
    assert changed[1]["finding_ids"] and changed[1]["policy_refs"]
    assert changed[2]["why_preferred"]


def test_semantic_verification_failure_is_not_labelled_compliant(db, org_id, user_id, monkeypatch):
    _, cv, review, _ = _seed_review(db, org_id, user_id)
    repair = _new_repair(db, review, cv, user_id)
    provider = _provider({
        "DecompositionLLM": {},
        "CandidatesLLM": ACCEPT_CANDIDATES,
        "SemanticVerificationLLM": {"passed": False, "reasons": ["tone became clinical"],
                                    "new_unsupported_claims": []},
    })
    monkeypatch.setattr(repair_flow, "chat_structured_safe", provider)
    repair_flow.execute_repair(db, repair.id)
    db.refresh(repair)
    assert repair.status == "VERIFICATION_FAILED"
    assert repair.verification["verified_compliant"] is False
    assert repair.human_review_required is True
    assert "semantic" in (repair.failure_reason or "").lower()


def test_repair_without_ai_provider_degrades_honestly(db, org_id, user_id):
    """AI_DEV_MODE default payloads: no LLM candidates. Deterministic knowledge replacement
    (10 million -> 2 million) still works; guarantee claim is only removable, and the result
    is never labelled verified-compliant."""
    _, cv, review, _ = _seed_review(db, org_id, user_id)
    repair = _new_repair(db, review, cv, user_id)
    repair_flow.execute_repair(db, repair.id)  # conftest sets AI_DEV_MODE=1
    db.refresh(repair)
    assert repair.status == "REPAIRABLE"
    assert "10 million" not in repair.repaired_text and "2 million" in repair.repaired_text
    assert "guaranteed" not in repair.repaired_text.lower()
    assert repair.verification["verified_compliant"] is False
    assert repair.human_review_required is True
    assert "dev-mode" in (repair.model or "")


def test_no_violations_review_reports_not_required(db, org_id, user_id):
    text = "Explore our app. It launched in 2024."
    item, cv, review, _ = _seed_review(db, org_id, user_id, text=text)
    for f in db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id).all():
        f.status, f.severity = "SUPPORTED", "INFORMATIONAL"
    db.commit()
    repair = _new_repair(db, review, cv, user_id, text=text)
    repair_flow.execute_repair(db, repair.id)
    db.refresh(repair)
    assert repair.status == "NOT_REQUIRED"
    assert repair.repaired_text == text
    assert repair.explanation == []


# ---------------- API: RBAC, tenant isolation, lifecycle ----------------

def test_repair_api_lifecycle_and_guards(client, db, org_id, user_id):
    _, cv, review, _ = _seed_review(db, org_id, user_id)
    assert client.get(f"/api/v1/reviews/{review.id}/repair").status_code == 404

    review.status = ReviewStatus.QUEUED.value
    db.commit()
    assert client.post(f"/api/v1/reviews/{review.id}/repair").status_code == 409

    review.status = ReviewStatus.AWAITING_REVIEW.value
    db.commit()
    r = client.post(f"/api/v1/reviews/{review.id}/repair")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "QUEUED" and body["original_text"] == TEXT
    got = client.get(f"/api/v1/reviews/{review.id}/repair")
    assert got.status_code == 200 and got.json()["id"] == body["id"]
    assert got.json()["human_review_required"] is True


def test_repair_api_tenant_isolation(client, db, org_id, user_id):
    other_org = uuid.uuid4()
    _, cv, foreign, _ = _seed_review(db, other_org, uuid.uuid4())
    assert client.get(f"/api/v1/reviews/{foreign.id}/repair").status_code == 404
    assert client.post(f"/api/v1/reviews/{foreign.id}/repair").status_code == 404


def test_repair_api_rejects_viewer_role(client, db, org_id, user_id):
    from app.core import deps
    from app.main import app

    _, cv, review, _ = _seed_review(db, org_id, user_id)
    original = app.dependency_overrides[deps.get_org]

    def _viewer():
        return deps.OrgContext(org_id=org_id, user=type("U", (), {"id": user_id})(), role="VIEWER")

    app.dependency_overrides[deps.get_org] = _viewer
    try:
        assert client.post(f"/api/v1/reviews/{review.id}/repair").status_code == 403
    finally:
        app.dependency_overrides[deps.get_org] = original
