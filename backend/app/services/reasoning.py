import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.graph import GraphEdge, GraphNode
from app.models.identity import utcnow
from app.models.knowledge import KnowledgeItem, KnowledgeVersion
from app.models.reasoning import Assumption, FindingJustification
from app.models.review import AgentRun, EvidenceReference, Review, ReviewFinding
from app.schemas.contracts import ConsolidatedFinding
from app.schemas.enums import AssumptionKind, AssumptionStatus, FindingState, FindingStatus


def get_or_create_assumption(
    db: Session,
    org_id: uuid.UUID,
    review_id: uuid.UUID | None,
    kind: str,
    statement: str,
    basis: dict,
) -> Assumption:
    existing = (
        db.query(Assumption)
        .filter(Assumption.org_id == org_id, Assumption.review_id == review_id,
                Assumption.kind == kind, Assumption.statement == statement)
        .first()
    )
    if existing:
        return existing
    a = Assumption(org_id=org_id, review_id=review_id, kind=kind, statement=statement, basis=basis)
    db.add(a)
    db.flush()
    return a


def record_extraction_assumption(db: Session, org_id: uuid.UUID, review_id: uuid.UUID,
                                 content_version_id: uuid.UUID) -> Assumption:
    return get_or_create_assumption(
        db, org_id, review_id, AssumptionKind.EXTRACTION_TRUSTED.value,
        "Extracted content is a faithful representation of the source file",
        {"content_version_id": str(content_version_id)},
    )


def record_finding_justification(
    db: Session,
    org_id: uuid.UUID,
    review_id: uuid.UUID,
    finding_id: uuid.UUID,
    cited: list[tuple[KnowledgeItem, int | None]],
    extraction_assumption: Assumption,
) -> FindingJustification:
    all_of: list[dict] = [{"type": "assumption", "id": str(extraction_assumption.id)}]
    for ki, version_no in cited:
        v = version_no or ki.current_version
        evid_a = get_or_create_assumption(
            db, org_id, review_id, AssumptionKind.EVIDENCE_AUTHORITATIVE.value,
            f"Knowledge '{ki.title}' v{v} is authoritative",
            {"knowledge_item_id": str(ki.id), "knowledge_version": v,
             "approved_by": str(ki.approved_by) if ki.approved_by else None},
        )
        applies_a = get_or_create_assumption(
            db, org_id, review_id, AssumptionKind.RULE_APPLIES.value,
            f"Rule '{ki.title}' v{v} applies to this content",
            {"knowledge_item_id": str(ki.id), "knowledge_version": v},
        )
        all_of.append({"type": "assumption", "id": str(evid_a.id)})
        all_of.append({"type": "assumption", "id": str(applies_a.id)})
    j = FindingJustification(
        org_id=org_id, finding_id=finding_id, review_id=review_id,
        justification={"any_of": [{"all_of": all_of}]},
    )
    db.add(j)
    db.flush()
    return j


def _pins(db: Session, org_id: uuid.UUID, finding: ConsolidatedFinding) -> list[KnowledgeVersion]:
    pins: list[KnowledgeVersion] = []
    for e in finding.evidence:
        if not e.knowledge_item_id:
            continue
        try:
            item_id = uuid.UUID(e.knowledge_item_id)
        except (ValueError, TypeError):
            continue
        ki = db.get(KnowledgeItem, item_id)
        if not ki or ki.org_id != org_id:
            continue
        version_no = e.knowledge_version or ki.current_version
        kv = (
            db.query(KnowledgeVersion)
            .filter(KnowledgeVersion.item_id == ki.id, KnowledgeVersion.version == version_no)
            .first()
        )
        if kv:
            pins.append(kv)
    return pins


def _dominant(pins: list[KnowledgeVersion]) -> KnowledgeVersion:
    return max(pins, key=lambda kv: (kv.priority, len(kv.scope or {}), kv.version))


def compare_findings(
    pins_a: list[KnowledgeVersion] | None,
    pins_b: list[KnowledgeVersion] | None,
) -> tuple[str | None, str]:
    """Deterministic defeasible ordering. Returns ('a', criterion), ('b', criterion) or (None, reason)."""
    if not pins_a or not pins_b:
        return None, "no_citable_rule"
    a, b = _dominant(pins_a), _dominant(pins_b)
    a_ex = {str(x) for x in (a.exceptions or [])}
    b_ex = {str(x) for x in (b.exceptions or [])}
    if str(b.item_id) in a_ex:
        return "b", f"rule v{a.version} yields to v{b.version} by declared exception"
    if str(a.item_id) in b_ex:
        return "a", f"rule v{b.version} yields to v{a.version} by declared exception"
    if a.priority != b.priority:
        winner = "a" if a.priority > b.priority else "b"
        return winner, f"higher priority ({max(a.priority, b.priority)} beats {min(a.priority, b.priority)})"
    sa, sb = len(a.scope or {}), len(b.scope or {})
    if sa != sb:
        winner = "a" if sa > sb else "b"
        return winner, f"more specific scope ({max(sa, sb)} constraints beat {min(sa, sb)})"
    if a.version != b.version:
        winner = "a" if a.version > b.version else "b"
        return winner, f"newer rule version (v{max(a.version, b.version)} supersedes v{min(a.version, b.version)})"
    return None, "rules equally ranked"


def resolve_conflict_group(
    db: Session,
    org_id: uuid.UUID,
    group: list[ConsolidatedFinding],
) -> dict | None:
    """Try to defeat one side of a SUPPORTED vs CONTRADICTED/VIOLATION group deterministically.

    Returns {"winner_key", "criterion", "loser_keys"} or None when no strict order exists;
    in that case the conflict must go to a human, never to an LLM.
    """
    supported = [f for f in group if f.status == FindingStatus.SUPPORTED]
    defeating = [f for f in group if f.status in (FindingStatus.CONTRADICTED, FindingStatus.VIOLATION)]
    pins = {f.finding_key: _pins(db, org_id, f) for f in group}

    candidates: list[tuple[ConsolidatedFinding, str]] = []
    for f in group:
        others = defeating if f in supported else supported
        outcomes = [compare_findings(pins[f.finding_key], pins[o.finding_key]) for o in others]
        if others and outcomes and all(w == "a" for w, _ in outcomes):
            candidates.append((f, outcomes[0][1]))
    if len(candidates) == 1:
        winner, criterion = candidates[0]
        losers = [f for f in group if f is not winner]
        for lf in losers:
            lf.kept = False
            lf.defeated_by = winner.finding_key
            lf.resolution_note = (
                f"Deterministically defeated by {winner.finding_key} via {criterion}. Not a duplicate."
            )
        return {"winner_key": winner.finding_key, "criterion": criterion,
                "loser_keys": [lf.finding_key for lf in losers]}
    return None


def _refs(justification: dict) -> set[str]:
    return {
        str(ref.get("id"))
        for prod in justification.get("any_of", [])
        for ref in prod.get("all_of", [])
        if ref.get("type") == "assumption"
    }


def _as_of(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _assumption_held(a: Assumption | None, as_of: datetime | None) -> bool:
    if not a:
        return False
    if as_of is None:
        return a.status == AssumptionStatus.ACTIVE.value
    created = _as_of(a.created_at)
    return created <= as_of and (a.withdrawn_at is None or _as_of(a.withdrawn_at) > as_of)


def _holds(db: Session, justification: dict, as_of: datetime | None = None) -> tuple[bool, list[str]]:
    """True if at least one all_of product references only ACTIVE assumptions (or assumptions
    that were ACTIVE at as_of)."""
    missing: list[str] = []
    for prod in justification.get("any_of", []):
        bad: list[str] = []
        for ref in prod.get("all_of", []):
            if ref.get("type") != "assumption":
                continue
            try:
                a = db.get(Assumption, uuid.UUID(str(ref.get("id"))))
            except (ValueError, TypeError):
                a = None
            if not _assumption_held(a, as_of):
                bad.append(str(ref.get("id")))
        if not bad:
            return True, []
        missing.extend(bad)
    return False, sorted(set(missing))


def withdraw_assumptions_for_version(
    db: Session, org_id: uuid.UUID, item_id: uuid.UUID, version: int,
    user_id: uuid.UUID | None, reason: str,
) -> list[str]:
    """Withdraw ACTIVE evidence/rule assumptions pinned to an item version (ATMS-style retraction)."""
    withdrawn: list[str] = []
    rows = (
        db.query(Assumption)
        .filter(Assumption.org_id == org_id, Assumption.status == AssumptionStatus.ACTIVE.value,
                Assumption.kind.in_([AssumptionKind.EVIDENCE_AUTHORITATIVE.value,
                                     AssumptionKind.RULE_APPLIES.value]))
        .all()
    )
    for a in rows:
        basis = a.basis or {}
        if basis.get("knowledge_item_id") == str(item_id) and basis.get("knowledge_version") == version:
            a.status = AssumptionStatus.WITHDRAWN.value
            a.withdrawn_at = utcnow()
            a.withdrawn_by = user_id
            a.withdrawal_reason = reason
            withdrawn.append(str(a.id))
    db.flush()
    return withdrawn


def invalidate_dependents(
    db: Session, org_id: uuid.UUID, withdrawn_ids: list[str],
) -> list[ReviewFinding]:
    """Stale-mark ACTIVE findings whose every justification product contains a withdrawn
    assumption. Nothing is deleted; conclusions become queryable history."""
    ids = set(withdrawn_ids)
    staled: list[ReviewFinding] = []
    justifications = (
        db.query(FindingJustification).filter(FindingJustification.org_id == org_id).all()
    )
    for j in justifications:
        if not (_refs(j.justification) & ids):
            continue
        finding = db.get(ReviewFinding, j.finding_id)
        if not finding or finding.state != FindingState.ACTIVE.value:
            continue
        holds, missing = _holds(db, j.justification)
        if not holds:
            finding.state = FindingState.STALE.value
            finding.retraction_reason = (
                f"Depends on {len(missing)} withdrawn assumption(s); re-run to re-derive against current rules."
            )
            j.defeated_by = {"withdrawn_assumption_ids": missing}
            staled.append(finding)
    db.flush()
    return staled


def build_trace(db: Session, org_id: uuid.UUID, finding: ReviewFinding,
                review: Review, as_of: datetime | None = None) -> dict:
    """Proof tree for one conclusion: justifications -> assumptions -> pinned rule versions,
    plus evidence lineage, the graph path and the producing agent run. Read-only, point-in-time."""
    as_of = _as_of(as_of)
    justifications = (
        db.query(FindingJustification)
        .filter(FindingJustification.org_id == org_id, FindingJustification.finding_id == finding.id)
        .all()
    )
    assumptions_out: dict[str, dict] = {}
    tree_products = []
    for j in justifications:
        products = []
        for prod in j.justification.get("any_of", []):
            leaves = []
            for ref in prod.get("all_of", []):
                aid = str(ref.get("id"))
                a = db.get(Assumption, uuid.UUID(aid)) if ref.get("type") == "assumption" else None
                if a and aid not in assumptions_out:
                    assumptions_out[aid] = {
                        "id": aid, "kind": a.kind, "statement": a.statement, "status": a.status,
                        "basis": a.basis, "created_at": a.created_at.isoformat() if a.created_at else None,
                        "withdrawn_at": a.withdrawn_at.isoformat() if a.withdrawn_at else None,
                        "withdrawal_reason": a.withdrawal_reason,
                        "held_at_as_of": _assumption_held(a, as_of),
                    }
                leaves.append({
                    "ref_type": ref.get("type"), "id": aid,
                    "assumption": assumptions_out.get(aid),
                })
            holds_now, missing = _holds(db, {"any_of": [{"all_of": prod.get("all_of", [])}]}, as_of)
            products.append({"all_of": leaves, "holds": holds_now, "missing_assumption_ids": missing})
        tree_products.append({
            "justification_id": str(j.id), "defeated_by": j.defeated_by,
            "override_note": j.override_note, "products": products,
            "holds": any(p["holds"] for p in products),
        })

    evidence_rows = (
        db.query(EvidenceReference).filter(EvidenceReference.finding_id == finding.id).all()
    )
    citations, rule_history = [], []
    for e in evidence_rows:
        ki = db.get(KnowledgeItem, e.knowledge_item_id) if e.knowledge_item_id else None
        if not ki:
            continue
        pinned = e.knowledge_version or ki.current_version
        kv = (
            db.query(KnowledgeVersion)
            .filter(KnowledgeVersion.item_id == ki.id, KnowledgeVersion.version == pinned)
            .first()
        )
        citations.append({
            "evidence_id": str(e.id), "knowledge_item_id": str(ki.id), "title": ki.title,
            "type": ki.type, "item_status": ki.status, "pinned_version": pinned,
            "current_version": ki.current_version, "superseded": pinned != ki.current_version,
            "relation": e.relation, "excerpt": e.excerpt, "source_location": e.source_location,
            "pin_created_at": kv.created_at.isoformat() if kv and kv.created_at else None,
        })
        versions = (
            db.query(KnowledgeVersion).filter(KnowledgeVersion.item_id == ki.id)
            .order_by(KnowledgeVersion.version.desc()).all()
        )
        rule_history.append({
            "knowledge_item_id": str(ki.id), "title": ki.title,
            "versions": [{
                "version": v.version, "change_note": v.change_note, "superseded": v.superseded,
                "cited": v.version == pinned,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            } for v in versions],
        })

    nodes, edges = [], []
    f_node = (
        db.query(GraphNode)
        .filter(GraphNode.org_id == org_id, GraphNode.entity_type == "FINDING",
                GraphNode.ref_id == finding.id)
        .first()
    )
    if f_node:
        seen_node_ids = set()
        for edge in db.query(GraphEdge).filter(GraphEdge.src_id == f_node.id).all():
            dst = db.get(GraphNode, edge.dst_id)
            if not dst:
                continue
            if dst.id not in seen_node_ids:
                seen_node_ids.add(dst.id)
                nodes.append({"id": str(dst.id), "entity_type": dst.entity_type,
                              "ref_id": str(dst.ref_id) if dst.ref_id else None, "label": dst.label})
            edges.append({"src": str(f_node.id), "dst": str(dst.id), "relation": edge.relation,
                          "provenance": edge.provenance})
        nodes.insert(0, {"id": str(f_node.id), "entity_type": f_node.entity_type,
                         "ref_id": str(f_node.ref_id) if f_node.ref_id else None, "label": f_node.label})

    agent_run = (
        db.query(AgentRun)
        .filter(AgentRun.review_id == review.id, AgentRun.agent_id == finding.agent_id)
        .order_by(AgentRun.started_at.desc()).first()
    )

    conclusion_holds = any(t["holds"] for t in tree_products)
    return {
        "review_id": str(review.id),
        "finding_id": str(finding.id),
        "as_of": as_of.isoformat() if as_of else None,
        "finding": {
            "id": str(finding.id), "agent_id": finding.agent_id, "category": finding.category,
            "severity": finding.severity, "status": finding.status, "state": finding.state,
            "confidence": finding.confidence, "original_text": finding.original_text,
            "source_location": finding.source_location, "explanation": finding.explanation,
            "policy_reference": finding.policy_reference,
            "human_action_required": finding.human_action_required,
            "resolution_note": finding.resolution_note,
            "superseded_by": str(finding.superseded_by) if finding.superseded_by else None,
            "retraction_reason": finding.retraction_reason,
        },
        "conclusion_holds": conclusion_holds,
        "derived_status_at_as_of": "SUPPORTED_BY_EVIDENCE" if conclusion_holds else (
            "STALE" if finding.state == FindingState.STALE.value else "DEFEATED_OR_WITHDRAWN"
        ),
        "justification_tree": tree_products,
        "assumptions": list(assumptions_out.values()),
        "citations": citations,
        "rule_history": rule_history,
        "graph_path": {"nodes": nodes, "edges": edges},
        "produced_by": {
            "agent_id": agent_run.agent_id, "name": agent_run.name, "status": agent_run.status,
            "model": agent_run.model, "prompt_version": agent_run.prompt_version,
            "run_id": str(agent_run.id), "finished_at": agent_run.finished_at.isoformat()
            if agent_run.finished_at else None,
        } if agent_run else None,
    }
