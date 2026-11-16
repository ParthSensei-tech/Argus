"""Run the selective-prediction layer over reviews that were verified before it existed.

Agent findings and their citations are already persisted, so scoring them against the calibrated
ceiling needs no provider call and re-reads no content: :func:`evaluate_review` is the same
function the pipeline calls at the end of a run, and it is idempotent per finding. Nothing here
re-judges text, and no row is created for a review that already has live predictions.

Dry-run by default.

    AI_DEV_MODE=1 python scripts/predict_existing_reviews.py            # preview
    AI_DEV_MODE=1 python scripts/predict_existing_reviews.py --apply    # write

Passing --apply to anything but a local sqlite file is refused without --i-am-sure-this-is-not-prod.
"""
import os
import sys
from collections import namedtuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("AI_DEV_MODE", "1")
# Stored prose is UTF-8; the Windows console default is not, and a print should not be the thing
# that fails a data script.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.db.session import SessionLocal  # noqa: E402
from app.models.content import ContentItem, ContentVersion  # noqa: E402
from app.models.prediction import PredictionDecision  # noqa: E402
from app.models.review import Review, ReviewFinding  # noqa: E402
from app.services import selective_prediction  # noqa: E402

# What a preview needs to report, so nothing has to be read back off a rolled-back row.
Outcome = namedtuple("Outcome", "category outcome calibrated explanation")

APPLY = "--apply" in sys.argv
FORCE = "--i-am-sure-this-is-not-prod" in sys.argv


def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if APPLY and not url.startswith("sqlite") and not FORCE:
        print(f"REFUSED: DATABASE_URL is not a local sqlite file ({url.split('://')[0]}://…). "
              "A hosted database is production data — re-run with --i-am-sure-this-is-not-prod "
              "only after the change has been approved for it.")
        return 2

    db = SessionLocal()
    try:
        # Only a review the verification stages finished can be scored: a FAILED or still-running
        # review has no conclusion to test, and inventing a review-level "nothing was flagged"
        # prediction for it would claim the opposite of what happened.
        finished = ("AWAITING_REVIEW", "COMPLETED")
        targets = []
        for review in db.query(Review).filter(Review.status.in_(finished)) \
                        .order_by(Review.created_at).all():
            live = db.query(PredictionDecision).filter(
                PredictionDecision.review_id == review.id,
                PredictionDecision.state == "ACTIVE").count()
            flagged = db.query(ReviewFinding).filter(ReviewFinding.review_id == review.id,
                                                    ReviewFinding.state == "ACTIVE").count()
            if live:
                continue
            targets.append((review, flagged))
        print(f"{len(targets)} review(s) carry no active prediction")
        for review, flagged in targets:
            version = db.get(ContentVersion, review.content_version_id)
            item = db.get(ContentItem, version.content_id) if version else None
            title = (item.title if item else "") or "(untitled)"
            if APPLY:
                made = selective_prediction.evaluate_review(db, review)
            else:
                # Score inside a savepoint and read the result into plain values before releasing
                # it, so previewing cannot leave rows behind.
                nested = db.begin_nested()
                made = [Outcome(p.category, p.outcome, p.calibrated, p.explanation)
                        for p in selective_prediction.evaluate_review(db, review)]
                nested.rollback()
            verdict, text = selective_prediction.review_verdict(made)
            abstained = len([p for p in made if p.outcome == "ABSTAINED"])
            print(f"\n{str(review.id)[:8]} · {title[:48]} · {flagged} finding(s) → {verdict}")
            print(f"  {text}")
            for m in made:
                print(f"    {m.category:<18} {m.outcome:<10} "
                      f"{'calibrated' if m.calibrated else 'uncalibrated'} · {m.explanation[:110]}")
            if APPLY:
                review.automated_decision = verdict
                review.selective_explanation = text
                review.abstention_count = abstained
        if APPLY:
            db.commit()
        print(f"\n{'applied' if APPLY else 'dry run'}: "
              f"{len(targets)} review(s) {'updated' if APPLY else 'would gain predictions'}.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
