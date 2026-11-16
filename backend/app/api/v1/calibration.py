"""Calibration, the evaluation dataset and the human abstention queue.

Deliberately separate from /reviews: fitting a threshold is an explicit offline operation,
while the verification pipeline only ever *reads* the active calibration for a category."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_db, get_org, require_roles
from app.models.identity import utcnow
from app.models.prediction import CalibrationRun, EvaluationExample, PredictionDecision
from app.schemas.enums import FindingCategory, Role
from app.schemas.prediction import (
    CalibrationRunIn,
    CalibrationRunOut,
    EvaluationExampleIn,
    EvaluationExampleOut,
    EvaluationExamplePatch,
    PredictionOut,
)
from app.services import audit, calibration, selective_prediction

settings = get_settings()

router = APIRouter(prefix="/calibration", tags=["calibration"])

ALL_CATEGORIES = {c.value for c in FindingCategory}
SOURCES = ("DEMO", "IMPORTED", "HUMAN_RESOLUTION")


def _check_category(category: str) -> str:
    category = (category or "").upper()
    if category not in ALL_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Unknown verification category '{category}'")
    return category


def _example_out(e: EvaluationExample) -> dict:
    """An example plus the judgement the dataset exists to measure: would automating it be right?"""
    return {
        **EvaluationExampleOut.model_validate(e).model_dump(),
        "automating_it_would_be": ("unlabelled" if selective_prediction.correctness(e) is None
                                   else "correct" if selective_prediction.correctness(e)
                                   else "error"),
    }


def _run_out(run: CalibrationRun) -> dict:
    return {
        **CalibrationRunOut.model_validate(run).model_dump(),
        "synthetic_only": run.n_demo > 0 and run.n_real == 0,
        "reproducible_from": {"dataset_hash": run.dataset_hash, "dataset_version": run.dataset_version,
                              "score_version": run.score_version, "config": run.config or {}},
    }


def _prediction_out(db: Session, p: PredictionDecision) -> dict:
    body = PredictionOut.model_validate(p).model_dump()
    body["human_resolved"] = bool(p.resolved_at)
    return body


def _bump_dataset_version(current: str | None) -> str:
    """Monotonic, bounded revision of a dataset version: ``demo-1`` -> ``demo-1.1`` -> ``demo-1.2``.

    Appending one '*' per edit grew the string into the String(40) column, so after enough edits a
    PATCH was a Postgres value error rather than an update. The revision number is the part that
    has to survive, so the stem is what gets shortened if the column limit is reached.
    """
    text = (current or "1").strip() or "1"
    stem, dot, tail = text.rpartition(".")
    base, revision = (stem, int(tail) + 1) if dot and tail.isdigit() else (text, 1)
    suffix = f".{revision}"
    return f"{base[: 40 - len(suffix)]}{suffix}"


@router.get("/summary")
def summary(ctx=Depends(get_org), db: Session = Depends(get_db)):
    """Everything the evaluation dashboard shows: the method in force, per-category dataset,
    active calibration and measured live metrics, plus the abstention queue depth."""
    return {
        "supported": list(settings.selective_categories),
        "all_categories": sorted(ALL_CATEGORIES),
        "method": {"name": "split_conformal_quantile", "description": calibration.CONFORMAL_METHOD,
                   "score_version": calibration.SCORE_VERSION, "weights": calibration.WEIGHTS,
                   "gate_reasons": calibration.GATE_REASONS, "assumptions": list(calibration.METHOD_NOTES)},
        "config": {"alpha": settings.SELECTIVE_ALPHA, "min_samples": settings.SELECTIVE_MIN_SAMPLES,
                   "threshold_margin": settings.SELECTIVE_THRESHOLD_MARGIN,
                   "include_demo_by_default": settings.SELECTIVE_ALLOW_DEMO_EXAMPLES},
        "categories": selective_prediction.category_summary(db, ctx.org_id),
        "queue": selective_prediction.abstention_counts(db, ctx.org_id),
    }


@router.get("/examples")
def list_examples(category: str | None = Query(None), source: str | None = Query(None),
                  dataset_version: str | None = Query(None), active_only: bool = Query(True),
                  limit: int = Query(500, ge=1, le=2000), ctx=Depends(get_org),
                  db: Session = Depends(get_db)):
    q = db.query(EvaluationExample).filter(EvaluationExample.org_id == ctx.org_id)
    if category:
        q = q.filter(EvaluationExample.category == _check_category(category))
    if source:
        source = source.upper()
        if source not in SOURCES:
            raise HTTPException(status_code=400, detail=f"source must be one of {', '.join(SOURCES)}")
        q = q.filter(EvaluationExample.source == source)
    if dataset_version:
        q = q.filter(EvaluationExample.dataset_version == dataset_version)
    if active_only:
        q = q.filter(EvaluationExample.active.is_(True))
    rows = q.order_by(EvaluationExample.created_at.desc()).limit(limit).all()
    return {"items": [_example_out(r) for r in rows], "total": len(rows)}


@router.post("/examples", status_code=201)
def add_example(payload: EvaluationExampleIn, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                db: Session = Depends(get_db)):
    """Add a labelled case. The nonconformity score is always recomputed from the features so a
    caller can never smuggle in a score the evidence does not support."""
    category = _check_category(payload.category)
    # The example's own label wins over any label inside the features: the score has to describe
    # the conclusion the row claims was automated.
    case = payload.features.model_dump() | {"predicted_label": payload.predicted_label}
    ex = EvaluationExample(
        org_id=ctx.org_id, category=category, text=payload.text,
        predicted_label=payload.predicted_label, gold_label=payload.gold_label,
        features=case, score=calibration.score_case(case),
        score_version=calibration.SCORE_VERSION, source=payload.source,
        dataset_version=payload.dataset_version, notes=payload.notes, created_by=ctx.user.id)
    db.add(ex)
    db.flush()
    audit.record(db, ctx.org_id, ctx.user.id, "calibration.example_added", "evaluation_example", ex.id,
                 {"category": category, "gold_label": ex.gold_label, "source": ex.source,
                  "score": ex.score, "dataset_version": ex.dataset_version})
    db.commit()
    return _example_out(ex)


@router.patch("/examples/{example_id}")
def patch_example(example_id: uuid.UUID, payload: EvaluationExamplePatch,
                  ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)), db: Session = Depends(get_db)):
    """Update or retire (active=false) a case. Any edit bumps dataset_version: calibration
    provenance names the dataset it was fitted from, so a silent edit would falsify it."""
    ex = db.get(EvaluationExample, example_id)
    if not ex or ex.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Evaluation example not found")
    changed = payload.model_dump(exclude_unset=True)
    if changed.get("gold_label"):
        ex.gold_label = changed["gold_label"]
    if changed.get("features") is not None:
        # Merged, not replaced: a patch that names one feature must not silently reset the others
        # to their defaults and re-score the case on inputs the reviewer never sent.
        ex.features = {**(ex.features or {}), **changed["features"],
                       "predicted_label": ex.predicted_label}
        ex.score = calibration.score_case(ex.features)
    if changed.get("notes") is not None:
        ex.notes = changed["notes"]
    if "active" in changed and changed["active"] is not None:
        ex.active = changed["active"]
    if any(k in changed for k in ("gold_label", "features", "active")):
        ex.dataset_version = _bump_dataset_version(ex.dataset_version)
        ex.updated_at = utcnow()
    audit.record(db, ctx.org_id, ctx.user.id, "calibration.example_updated", "evaluation_example",
                 ex.id, {"changed": sorted(changed), "score": ex.score,
                         "dataset_version": ex.dataset_version, "active": ex.active})
    db.commit()
    return _example_out(ex)


@router.post("/demo-dataset", status_code=201)
def create_demo_dataset(category: str | None = Query(None), dataset_version: str = Query(
    selective_prediction.DEMO_DATASET_VERSION),
    ctx=Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)):
    """Seed the small synthetic evaluation set so the mechanism can be demonstrated before any
    real reviewer labels exist. Every row is source=DEMO and says so in its notes; it is excluded
    from calibration unless a run explicitly asks for it."""
    cats = [category] if category else list(settings.selective_categories)
    if category:
        cats = [_check_category(category)]
    if any(c not in settings.selective_categories for c in cats):
        raise HTTPException(status_code=400,
                            detail=f"demo data exists only for {', '.join(settings.selective_categories)}")
    result = selective_prediction.seed_demo_dataset(db, ctx.org_id, ctx.user.id, categories=cats,
                                                   dataset_version=dataset_version)
    audit.record(db, ctx.org_id, ctx.user.id, "calibration.demo_seeded", "calibration", None,
                 {**result, "synthetic": True})
    db.commit()
    return result


@router.post("/runs", status_code=201)
def create_run(payload: CalibrationRunIn, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
               db: Session = Depends(get_db)):
    """Fit and record a conformal threshold for one category from its labelled examples.
    DEMO examples are excluded unless include_demo is set explicitly."""
    category = _check_category(payload.category)
    include_demo = (payload.include_demo if payload.include_demo is not None
                    else settings.SELECTIVE_ALLOW_DEMO_EXAMPLES)
    run = selective_prediction.run_calibration(
        db, ctx.org_id, ctx.user.id, category, alpha=payload.alpha, min_samples=payload.min_samples,
        threshold_margin=payload.threshold_margin, dataset_version=payload.dataset_version,
        include_demo=include_demo)
    audit.record(db, ctx.org_id, ctx.user.id, "calibration.run", "calibration_run", run.id,
                 {"category": category, "version": run.version, "status": run.status,
                  "threshold": run.threshold, "n_examples": run.n_examples, "n_demo": run.n_demo,
                  "n_real": run.n_real, "alpha": run.alpha, "include_demo": include_demo})
    db.commit()
    return _run_out(run)


@router.get("/runs")
def list_runs(category: str | None = Query(None), limit: int = Query(50, ge=1, le=500),
              ctx=Depends(get_org), db: Session = Depends(get_db)):
    q = db.query(CalibrationRun).filter(CalibrationRun.org_id == ctx.org_id)
    if category:
        q = q.filter(CalibrationRun.category == _check_category(category))
    rows = q.order_by(CalibrationRun.created_at.desc()).limit(limit).all()
    return {"items": [_run_out(r) for r in rows]}


@router.post("/runs/{run_id}/activate")
def activate_run(run_id: uuid.UUID, confirm_uncalibrated: bool = Query(False),
                 ctx=Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)):
    """Make one recorded run the live threshold for its category (only admins may do this).

    Activating an INSUFFICIENT_DATA run needs an explicit flag and still automates nothing: the
    predictor treats a non-VALID calibration as 'not calibrated' and abstains."""
    run = db.get(CalibrationRun, run_id)
    if not run or run.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Calibration run not found")
    if run.status != "VALID" and not confirm_uncalibrated:
        raise HTTPException(status_code=409, detail=(
            f"Run {run.version} is {run.status}: {run.detail} Pass confirm_uncalibrated=true only "
            "if you accept that this category keeps routing every conclusion to a reviewer."))
    if run.score_version != calibration.SCORE_VERSION:
        raise HTTPException(status_code=409, detail=(
            f"Run {run.version} was fitted with score function '{run.score_version}', which is no "
            "longer in force. Re-run the calibration."))
    selective_prediction.set_active_calibration(db, run)
    audit.record(db, ctx.org_id, ctx.user.id, "calibration.activated", "calibration_run", run.id,
                 {"category": run.category, "version": run.version, "status": run.status,
                  "threshold": run.threshold, "synthetic_only": run.n_real == 0})
    db.commit()
    return _run_out(run)


@router.get("/abstentions")
def abstentions(limit: int = Query(50, ge=1, le=500), unresolved_only: bool = Query(True),
                ctx=Depends(get_org), db: Session = Depends(get_db)):
    """The reviewer queue: conclusions Argus refused to automate, newest first."""
    rows = selective_prediction.abstention_queue(db, ctx.org_id, limit=limit)
    if unresolved_only:
        rows = [r for r in rows if not r["resolved"]]
    return {"items": rows, "total": len(rows),
            "counts": selective_prediction.abstention_counts(db, ctx.org_id)}


@router.get("/predictions")
def list_predictions(review_id: uuid.UUID | None = Query(None), outcome: str | None = Query(None),
                     limit: int = Query(100, ge=1, le=1000), ctx=Depends(get_org),
                     db: Session = Depends(get_db)):
    q = db.query(PredictionDecision).filter(PredictionDecision.org_id == ctx.org_id,
                                            PredictionDecision.state == "ACTIVE")
    if review_id:
        q = q.filter(PredictionDecision.review_id == review_id)
    if outcome:
        outcome = outcome.upper()
        if outcome not in ("ACCEPTED", "REJECTED", "ABSTAINED"):
            raise HTTPException(status_code=400,
                                detail="outcome must be ACCEPTED, REJECTED or ABSTAINED")
        q = q.filter(PredictionDecision.outcome == outcome)
    rows = q.order_by(PredictionDecision.created_at.desc()).limit(limit).all()
    return {"items": [_prediction_out(db, r) for r in rows], "total": len(rows)}
