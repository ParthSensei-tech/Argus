"""The claim sweep's arithmetic: what counts as a number worth checking against approved facts.

A percentage is the most common figure in marketing copy, and the nonconformity between a claimed
number and an approved one is the whole basis of a FACTUAL_CLAIM finding. If the detector cannot
see "80%", every such claim is silently treated as having no number at all — so this file pins the
patterns the deterministic engine is required to notice, with no provider involved.
"""
import pytest

from app.agents import a3_claims
from app.schemas.contracts import CanonicalContent, RetrievedItem, RetrievedKnowledge
from tests import helpers

ONBOARDING = "Nexus Cloud 2.0 cuts onboarding time by 80% for new accounts."


def _knowledge(db, org_id, user_id):
    rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Verified onboarding figure",
                             body="Nexus Cloud 2.0 cuts onboarding time by 80% for enterprise accounts.")
    return RetrievedKnowledge(items=[RetrievedItem(
        item_id=str(rule.id), version=rule.current_version, type=rule.type,
        title=rule.title, body=rule.body)]), rule


def _run(text, knowledge):
    canonical = CanonicalContent(input_type="TEXT", full_text=text)
    result = a3_claims.run(None, None, canonical, knowledge)
    return result.payload["findings"]


@pytest.mark.parametrize("phrase", [
    "80%", "80 percent", "2 million users", "5,000 customers", "3x faster", "48 hours",
])
def test_common_figures_are_detected_as_numeric_claims(phrase):
    assert a3_claims.NUMBER_RE.findall(f"Our platform delivers {phrase} every quarter."), phrase


def test_a_percentage_claim_is_matched_against_the_approved_fact(db, org_id, user_id):
    knowledge, rule = _knowledge(db, org_id, user_id)
    findings = _run(ONBOARDING, knowledge)
    supported = [f for f in findings if f["status"] == "SUPPORTED"]
    assert supported, findings
    assert supported[0]["evidence"][0]["knowledge_item_id"] == str(rule.id)
    assert supported[0]["severity"] == "INFORMATIONAL"


def test_a_superlative_without_a_matching_figure_is_still_not_supported(db, org_id, user_id):
    knowledge, _ = _knowledge(db, org_id, user_id)
    findings = _run("It is the fastest workspace on the market.", knowledge)
    assert [f["status"] for f in findings] == ["UNSUPPORTED"]
    assert findings[0]["evidence"] == []


def test_a_different_figure_is_never_given_a_borrowed_citation(db, org_id, user_id):
    """The rule sweep matches on the figure itself, so "65%" against an approved "80%" gets no
    conclusion at all — catching that mismatch is the model's job, and this stage must not invent
    the citation to look like it did. Recorded here because it is a real limit of rules-only mode."""
    knowledge, _ = _knowledge(db, org_id, user_id)
    findings = _run("Nexus Cloud 2.0 cuts onboarding time by 65% for new accounts.", knowledge)
    assert not [f for f in findings if f["status"] == "SUPPORTED"]
    assert all(f["status"] != "SUPPORTED" or not f["evidence"] for f in findings), findings

