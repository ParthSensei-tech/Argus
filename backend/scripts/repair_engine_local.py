"""Run the repair engine in-process against a real persisted review, with the LLM
degraded to dev-mode (deterministic candidates only) so the constraint/solver/
verification path is exercised on live findings without spending provider requests."""
import json
import os
import sys
import uuid

os.environ["AI_DEV_MODE"] = "1"
os.environ["DATABASE_URL"] = "sqlite:///./data/argus_dev.db"
sys.path.insert(0, ".")

from app.db.session import SessionLocal  # noqa: E402
from app.models.content import ContentVersion  # noqa: E402
from app.models.repair import Repair  # noqa: E402
from app.models.review import Review  # noqa: E402
from app.services.repair_flow import execute_repair  # noqa: E402

review_id = uuid.UUID(sys.argv[1] if len(sys.argv) > 1 else
                      "6845f447-6777-43cb-82c1-e48ee54018e3")
db = SessionLocal()
review = db.get(Review, review_id)
version = db.get(ContentVersion, review.content_version_id)
text = (version.canonical or {}).get("full_text") or version.raw_text or ""
repair = Repair(org_id=review.org_id, review_id=review.id,
                content_version_id=version.id, original_text=text,
                status="QUEUED", created_by=review.created_by)
db.add(repair)
db.commit()
print("repair:", repair.id)
execute_repair(db, repair.id)
db.expire_all()
rep = db.get(Repair, repair.id)
out = {
    "status": rep.status, "failure_reason": rep.failure_reason, "error": rep.error,
    "model": rep.model, "human_review_required": rep.human_review_required,
    "original": rep.original_text, "repaired": rep.repaired_text,
    "constraints": rep.constraints, "segments": rep.segments, "solver": rep.solver,
    "verification": rep.verification, "explanation": rep.explanation,
    "unresolved": rep.unresolved, "diff": rep.diff,
}
print(json.dumps(out, indent=2, default=str))
with open("data/repair_live.json", "w", encoding="utf-8") as fh:
    json.dump({"review_id": str(review_id), "repair": out}, fh, indent=2, default=str)
