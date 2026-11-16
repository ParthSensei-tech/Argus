import json

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.adapter import chat_structured_safe
from app.agents.base import StageResult
from app.core.config import get_settings
from app.models.review import Review
from app.schemas.contracts import AdjudicationOutput, ConsolidatedFinding
from app.schemas.enums import RiskLevel, Severity
from app.services import reasoning
from app.services.prose import counted, phrase

settings = get_settings()


class RationaleOut(BaseModel):
    rationale: str = ""
    notes: list[dict] = Field(default_factory=list)


def run(db: Session, review: Review, specialist_payloads: list[dict]):
    findings: list[ConsolidatedFinding] = []
    seen: dict[tuple, str] = {}
    for payload in specialist_payloads:
        if payload.get("not_applicable"):
            continue
        for idx, raw in enumerate(payload.get("findings", [])):
            finding = ConsolidatedFinding.model_validate(raw)
            finding.finding_key = f"a{payload.get('agent_id', 0)}f{idx}"
            key = (finding.category.value, finding.original_text.strip().lower())
            if finding.original_text.strip() and key in seen:
                finding.kept = False
                finding.dedupe_of = seen[key]
                finding.resolution_note = f"Duplicate of {seen[key]}; retained for traceability."
            else:
                seen[key] = finding.finding_key
            findings.append(finding)

    conflicts = []
    by_text: dict[str, list[ConsolidatedFinding]] = {}
    for f in findings:
        if f.kept and f.original_text.strip():
            by_text.setdefault(f.original_text.strip().lower(), []).append(f)
    for text, group in by_text.items():
        statuses = {f.status.value for f in group}
        if "SUPPORTED" in statuses and ("CONTRADICTED" in statuses or "VIOLATION" in statuses):
            entry = {
                "text": text,
                "finding_keys": [f.finding_key for f in group],
                "statuses": sorted(statuses),
            }
            resolved = reasoning.resolve_conflict_group(db, review.org_id, group)
            if resolved:
                remaining = [f.finding_key for f in group if f.kept]
                entry["resolution"] = (
                    f"Resolved deterministically: {resolved['winner_key']} prevails via "
                    f"{resolved['criterion']}; {', '.join(resolved['loser_keys'])} defeated and excluded from risk."
                )
                entry["winner_key"] = resolved["winner_key"]
                entry["criterion"] = resolved["criterion"]
                entry["defeated_keys"] = resolved["loser_keys"]
                entry["escalated_to_human"] = False
            else:
                entry["resolution"] = (
                    "Priority ladder (exceptions, priority, scope specificity, version recency) produced no "
                    "strict order; both findings preserved for the human reviewer."
                )
                entry["escalated_to_human"] = True
                for f in group:
                    if f.kept:
                        f.human_action_required = True
            conflicts.append(entry)

    kept = [f for f in findings if f.kept]
    if any(f.severity == Severity.CRITICAL or f.status.value == "CONTRADICTED" for f in kept):
        risk = RiskLevel.CRITICAL
    elif any(f.severity == Severity.MAJOR or f.status.value == "UNSUPPORTED" for f in kept):
        risk = RiskLevel.HIGH
    elif any(f.severity == Severity.MINOR for f in kept):
        risk = RiskLevel.MEDIUM
    else:
        risk = RiskLevel.LOW

    resolved_conflicts = [c for c in conflicts if not c.get("escalated_to_human")]
    escalated = [c for c in conflicts if c.get("escalated_to_human")]
    rationale = (
        f"Consolidated {counted(len(findings), 'finding')} from the specialist stages: "
        f"{counted(len(findings) - len(kept), 'duplicate')} marked, "
        f"{counted(len(conflicts), 'conflict')} "
        f"({len(resolved_conflicts)} resolved by rule priority, {len(escalated)} escalated). "
        f"Risk {phrase(risk.value)}, set by the highest severity that survived. "
        "Argus never grants approval — a human decides."
    )
    model, tin, tout = "deterministic-adjudication", 0, 0
    outcome = "not_asked"
    if escalated and settings.ai_available:
        result = chat_structured_safe(
            role="fast",
            system="You resolve nothing silently. Explain the escalated conflict and why both findings are "
                   "preserved for the human reviewer.",
            user=json.dumps({"conflicts": escalated}),
            schema=RationaleOut,
            dev_default={"rationale": ""},
        )
        extra = RationaleOut.model_validate(result.payload)
        if extra.rationale:
            rationale += " " + extra.rationale
        if result.degraded:
            # The rule ladder still ranks the conflict; only the model's sentence about it is lost.
            rationale += f" (Model explanation unavailable: {result.reason[:120]})"
        if result.is_live:
            model, tin, tout = result.model, result.tokens_in, result.tokens_out
        outcome = result.outcome

    output = AdjudicationOutput(
        consolidated=findings,
        conflicts=conflicts,
        unresolved_questions=[c["resolution"] for c in escalated],
        risk=risk,
        human_review_required=bool(escalated) or risk in (RiskLevel.HIGH, RiskLevel.CRITICAL),
        rationale=rationale,
    )
    return StageResult(output.model_dump(), model, tin, tout, outcome)