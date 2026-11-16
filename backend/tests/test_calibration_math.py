"""Unit tests for the pure calibration math - no DB, no models, no network.

These pin the statistical claims the feature is allowed to make: the conformal rank formula,
that risk is reported as unknown rather than zero, and that hard gates precede the numbers."""
import pytest

from app.services import calibration as cal


def test_score_is_deterministic_and_bounded():
    case = {"predicted_label": "VIOLATION", "confidence": 0.9, "status": "UNSUPPORTED",
            "supporting": 2, "contradicting": 0}
    assert cal.score_case(case) == cal.score_case(dict(case))
    assert 0.0 <= cal.score_case(case) <= 1.0
    # Every penalty at once saturates instead of exceeding the unit interval.
    worst = dict(case, confidence=0.0, supporting=1, contradicting=1, unvalidated_citation=2,
                 scope_matched=False, ambiguous=True, stale=True)
    assert cal.score_case(worst) == 1.0


def test_score_responds_monotonically_to_evidence_quality():
    base = {"predicted_label": "VIOLATION", "confidence": 0.9, "status": "CONTRADICTED",
            "supporting": 2, "contradicting": 0}
    clean = cal.score_case(base)
    assert cal.score_case(dict(base, confidence=0.4)) > clean          # less sure
    assert cal.score_case(dict(base, contradicting=1)) > clean          # split sources
    assert cal.score_case(dict(base, unvalidated_citation=1)) > clean   # unverifiable citation
    assert cal.score_case(dict(base, ambiguous=True)) > clean
    assert cal.score_case(dict(base, stale=True)) > clean
    # A clearance asserted with nothing behind it is the worst kind of automated claim.
    assert cal.score_case({"predicted_label": "CLEARED", "confidence": 1.0, "status": "SUPPORTED",
                           "supporting": 0}) == pytest.approx(cal.WEIGHTS["uncited_clearance"])


def test_predicted_label_comes_from_status_not_from_confidence():
    assert cal.predicted_label("UNSUPPORTED") == "VIOLATION"
    assert cal.predicted_label("SUPPORTED") == "CLEARED"
    assert cal.predicted_label("AMBIGUOUS") == "CLEARED"
    assert cal.predicted_label(None) == "CLEARED"


def test_conformal_quantile_uses_the_documented_rank():
    # k = ceil((1 - alpha)(n + 1)) over 1..20 -> 19th smallest.
    scores = [float(i) for i in range(1, 21)]
    assert cal.conformal_quantile(scores, 0.10) == 19.0
    assert cal.conformal_quantile(scores, 0.50) == 11.0  # k = ceil(0.5 * 21) = 11
    assert cal.conformal_quantile([], 0.10) is None
    assert cal.conformal_quantile(scores, 0.0) is None
    assert cal.conformal_quantile(scores, 1.0) is None


def test_threshold_never_exceeds_the_observed_correct_scores():
    good = [{"score": 0.05, "correct": True} for _ in range(24)]
    fit = cal.calibrate(good, alpha=0.10, min_samples=20, category="FACTUAL_CLAIM")
    assert fit["status"] == "VALID"
    assert fit["threshold"] == 0.05


def test_insufficient_data_yields_no_threshold_rather_than_a_guess():
    fit = cal.calibrate([{"score": 0.1, "correct": True}] * 5, alpha=0.10, min_samples=20,
                        category="FACTUAL_CLAIM")
    assert fit["status"] == "INSUFFICIENT_DATA"
    assert fit["threshold"] is None
    assert fit["coverage"] is None and fit["selective_risk"] is None
    assert "5 correctly labelled examples of the 20 required" in fit["detail"]


def test_incorrect_examples_alone_cannot_produce_a_threshold():
    """The quantile is fitted on the score distribution of *correct* decisions only."""
    fit = cal.calibrate([{"score": 0.01, "correct": False} for _ in range(40)], min_samples=20)
    assert fit["status"] == "INSUFFICIENT_DATA" and fit["n_correct"] == 0


def test_threshold_margin_makes_the_rule_more_conservative():
    good = [{"score": 0.5, "correct": True} for _ in range(30)]
    plain = cal.calibrate(good, min_samples=20)
    strict = cal.calibrate(good, min_samples=20, threshold_margin=0.2)
    assert strict["threshold"] == round(plain["threshold"] - 0.2, 4)


def test_selective_risk_is_unknown_not_zero_without_labels():
    rows = [{"score": 0.1, "correct": None}, {"score": 0.9, "correct": None}]
    m = cal.measure(rows, threshold=0.5)
    assert m["automated"] == 1 and m["abstained"] == 1
    assert m["coverage"] == 0.5 and m["abstention_rate"] == 0.5
    assert m["labelled_automated"] == 0
    assert m["selective_risk"] is None


def test_selective_risk_counts_only_errors_on_automated_decisions():
    rows = [{"score": 0.1, "correct": True}, {"score": 0.2, "correct": False},
            {"score": 0.8, "correct": False}]  # the last one would have abstained
    m = cal.measure(rows, threshold=0.5)
    assert m["automated"] == 2 and m["errors_on_automated"] == 1
    assert m["selective_risk"] == 0.5


def test_risk_coverage_curve_trades_coverage_for_risk():
    rows = ([{"score": 0.05, "correct": True}] * 10
            + [{"score": 0.45, "correct": False}] * 5
            + [{"score": 0.95, "correct": False}] * 5)
    curve = cal.risk_coverage_curve(rows)
    assert curve[0]["threshold"] == 0.0 and curve[-1]["threshold"] == 1.0
    assert curve[0]["coverage"] == 0.0
    assert curve[-1]["coverage"] == 1.0 and curve[-1]["selective_risk"] == pytest.approx(0.5)
    risks = [c["selective_risk"] for c in curve if c["selective_risk"] is not None]
    assert risks == sorted(risks)


def _valid_cal(**over):
    out = {"threshold": 0.2, "status": "VALID", "alpha": 0.1, "score_version": cal.SCORE_VERSION,
           "run_id": "run-1", "coverage": 0.6}
    out.update(over)
    return out


def test_decide_automates_only_below_the_ceiling():
    good = {"predicted_label": "VIOLATION", "confidence": 0.95, "status": "CONTRADICTED",
            "severity": "MAJOR", "supporting": 2, "state": "ACTIVE"}
    out = cal.decide(good, category="FACTUAL_CLAIM", calibration=_valid_cal())
    assert out["outcome"] == "REJECTED" and out["calibrated"] is True and out["gates"] == []
    assert out["calibration_run_id"] == "run-1"

    clear = dict(good, predicted_label="CLEARED", status="SUPPORTED")
    assert cal.decide(clear, category="FACTUAL_CLAIM", calibration=_valid_cal())["outcome"] == "ACCEPTED"

    shaky = dict(good, confidence=0.3)  # score 0.21 > 0.2
    uncertain = cal.decide(shaky, category="FACTUAL_CLAIM", calibration=_valid_cal())
    assert uncertain["outcome"] == "ABSTAINED" and uncertain["gates"] == []
    assert "exceeds the calibrated ceiling" in uncertain["reasons"][0]


@pytest.mark.parametrize("case,expected_gate", [
    ({"severity": "CRITICAL"}, "CRITICAL_RISK"),
    ({"human_action_required": True}, "ESCALATED_BY_ADJUDICATION"),
    ({"conflict_unresolved": True}, "CONFLICT_UNRESOLVED"),
    ({"agent_failed": True}, "AGENT_FAILED"),
    ({"state": "STALE"}, "STATE_STALE"),
])
def test_hard_gates_abstain_even_below_the_threshold(case, expected_gate):
    """A critical or escalated conclusion can never be automated by a favourable score."""
    base = {"predicted_label": "VIOLATION", "confidence": 1.0, "status": "CONTRADICTED",
            "severity": "MINOR", "supporting": 3, "state": "ACTIVE"}
    out = cal.decide(dict(base, **case), category="FACTUAL_CLAIM", calibration=_valid_cal())
    assert out["outcome"] == "ABSTAINED" and expected_gate in out["gates"]
    assert expected_gate.replace("_", " ").lower() in out["reasons"][0].lower()


def test_unsupported_category_is_never_reported_as_calibrated():
    good = {"predicted_label": "VIOLATION", "confidence": 1.0, "status": "CONTRADICTED",
            "severity": "MINOR", "supporting": 3, "state": "ACTIVE"}
    out = cal.decide(good, category="ACCESSIBILITY", calibration=_valid_cal())
    assert out["outcome"] == "ABSTAINED" and out["gates"] == ["OUT_OF_SCOPE"]


@pytest.mark.parametrize("bad_cal", [
    None,
    {"threshold": 0.5, "status": "INSUFFICIENT_DATA", "score_version": cal.SCORE_VERSION},
    {"threshold": 0.5, "status": "VALID", "score_version": "an-older-score-function"},
    {"threshold": None, "status": "VALID", "score_version": cal.SCORE_VERSION},
])
def test_missing_or_stale_calibration_degrades_to_human_review(bad_cal):
    good = {"predicted_label": "VIOLATION", "confidence": 1.0, "status": "CONTRADICTED",
            "severity": "MINOR", "supporting": 3, "state": "ACTIVE"}
    out = cal.decide(good, category="FACTUAL_CLAIM", calibration=bad_cal)
    assert out["calibrated"] is False
    assert out["outcome"] == "ABSTAINED" and out["gates"] == ["NOT_CALIBRATED"]


def test_method_documentation_ships_with_the_numbers():
    """The dashboard shows these next to every metric so a score is never read as a guarantee."""
    assert "exchangeability" in cal.__doc__
    assert "ceil((1 - alpha)" in cal.CONFORMAL_METHOD
    assert len(cal.METHOD_NOTES) >= 5 and all(n for n in cal.METHOD_NOTES)
    assert set(cal.GATE_REASONS) >= {"CRITICAL_RISK", "NOT_CALIBRATED", "OUT_OF_SCOPE"}
