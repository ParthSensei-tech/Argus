"""Rewrite the prose stored on old predictions, from the values already recorded beside them.

The explanation and reason sentences of a ``PredictionDecision`` are assembled from
category/outcome/calibrated/score/threshold/alpha/gates and the evidence profile that were all
persisted on the same row, so re-rendering them needs no provider call and re-judges nothing: the
outcome, score, threshold, gates, calibration version and every human column stay byte-identical.
Reviews whose verdict sentence came from the same rollup are refreshed on the same basis.

Dry-run by default and idempotent — a row is only touched when its stored sentence differs from
the one the current builders produce, so a second pass reports zero changes.

    AI_DEV_MODE=1 python scripts/refresh_prediction_prose.py              # preview
    AI_DEV_MODE=1 python scripts/refresh_prediction_prose.py --apply      # write

Passing --apply to anything but a local sqlite file is refused without --i-am-sure-this-is-not-prod.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("AI_DEV_MODE", "1")
# Stored prose is UTF-8; the Windows console default is not, and a print should not be the thing
# that fails a data script.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.db.session import SessionLocal  # noqa: E402
from app.models.prediction import CalibrationRun, PredictionDecision  # noqa: E402
from app.models.review import Review  # noqa: E402
from app.services import calibration, selective_prediction  # noqa: E402
from app.services.prose import phrase  # noqa: E402

APPLY = "--apply" in sys.argv
FORCE = "--i-am-sure-this-is-not-prod" in sys.argv
# Sentences written before services/prose.py existed. Anything still matching these is stale copy.
LEGACY = (" Abstained on '", "finding(s)", "example(s)", "NOT calibrated", "no valid calibration",
          "INSUFFICIENT_DATA", "CRITICAL_RISK", "OUT_OF_SCOPE", "NOT_CALIBRATED", "CONFLICT_",
          "ESCALATED_BY_", "STATE_STALE", "AGENT_FAILED")


def rebuild_reasons(row: PredictionDecision) -> list[str]:
    """The reason list for a recorded outcome, exactly as calibration.decide phrases it.

    Only the two forms that roll up from stored columns are rebuilt: the statistical ceiling
    breach (an abstention with no gates) and one line per recorded gate. Stored numbers go
    through the same read-guard the scorer uses, so a row whose score is not a number is left
    alone rather than rendered as a sentence about a number that does not exist."""
    reasons: list[str] = []
    score = calibration.score_value(row.score)
    threshold = calibration.score_value(row.threshold)
    if row.outcome == "ABSTAINED" and not row.gates:
        if score is None or threshold is None:
            return list(row.reasons or [])
        reasons.append(
            f"evidence score {score:.3f} exceeds the calibrated ceiling "
            f"{threshold:.3f} for {phrase(row.category)} at error rate alpha={row.alpha}")
    for gate in row.gates or []:
        reasons.append(f"{phrase(gate)} — {calibration.GATE_REASONS.get(gate, phrase(gate))}")
    return reasons


def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if APPLY and not url.startswith("sqlite") and not FORCE:
        print(f"REFUSED: DATABASE_URL is not a local sqlite file ({url.split('://')[0]}://…). "
              "A hosted database is production data — re-run with --i-am-sure-this-is-not-prod "
              "only after the change has been approved for it.")
        return 2

    db = SessionLocal()
    try:
        rows = db.query(PredictionDecision).filter(
            PredictionDecision.state == "ACTIVE").order_by(PredictionDecision.created_at).all()
        changed = 0
        for row in rows:
            evidence = row.evidence or {}
            profile = {"supporting": evidence.get("supporting", []) or [],
                       "conflicting": evidence.get("conflicting", []) or [],
                       "context": evidence.get("context", []) or [],
                       "gaps": evidence.get("gaps", []) or []}
            run = db.get(CalibrationRun, row.calibration_run_id) if row.calibration_run_id else None
            out = {"category": row.category, "outcome": row.outcome, "calibrated": row.calibrated,
                   "score": calibration.score_value(row.score),
                   "threshold": calibration.score_value(row.threshold), "alpha": row.alpha,
                   "gates": list(row.gates or [])}
            if out["outcome"] == "ABSTAINED" and out["calibrated"] and not out["gates"] \
                    and (out["score"] is None or out["threshold"] is None):
                continue
            explanation = selective_prediction.explain(
                out, None, profile, {"version": run.version, "coverage": run.coverage} if run else {})
            reasons = rebuild_reasons(row)
            if explanation == row.explanation and reasons == list(row.reasons or []):
                continue
            changed += 1
            stale = any(m in (row.explanation or "") for m in LEGACY)
            print(f"\n[{row.category}] {row.outcome} · review {str(row.review_id)[:8]}"
                  f"{' · legacy copy' if stale else ''}")
            print(f"  was : {row.explanation}")
            print(f"  now : {explanation}")
            if not APPLY:
                continue
            row.explanation = explanation
            row.reasons = reasons

        verdicts = 0
        for review in db.query(Review).all():
            decisions = [d for d in db.query(PredictionDecision)
                         .filter(PredictionDecision.review_id == review.id,
                                 PredictionDecision.state == "ACTIVE").all()]
            if not decisions:
                continue
            verdict, text = selective_prediction.review_verdict(decisions)
            abstained = len([d for d in decisions if d.outcome == "ABSTAINED"])
            # Only the ordinary rollup is rebuilt. A coverage-blocked or failed stage wrote a
            # sentence this function never produces, and its recorded counts would not agree.
            if verdict != review.automated_decision or abstained != review.abstention_count:
                continue
            if text == review.selective_explanation:
                continue
            verdicts += 1
            print(f"\n[verdict] review {str(review.id)[:8]} · {verdict}")
            print(f"  was : {review.selective_explanation}")
            print(f"  now : {text}")
            if APPLY:
                review.selective_explanation = text

        if APPLY:
            db.commit()
        print(f"\n{'applied' if APPLY else 'dry run'}: "
              f"{len(rows)} active predictions scanned, {changed} explanations and {verdicts} "
              f"review verdicts {'rewritten' if APPLY else 'would change'}.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
