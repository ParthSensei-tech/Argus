"""Retrieval must not be the reason an approved fact goes uncited.

The agents only see what `retrieve_knowledge` returns, and the production embeddings are free hash
vectors. These tests pin the deterministic pass that guarantees a fact matching the content still
reaches the claim agent when the semantic ranking leaves it out.
"""
import pytest

from app.agents import a3_claims
from app.schemas.contracts import CanonicalContent
from app.services.embeddings import EmbeddingService
from app.services.knowledge import MAX_LEXICAL_ITEMS, retrieve_knowledge
from tests import helpers

CONTENT = (
    "Nexus Cloud 2.0 cuts onboarding time by 80% for new accounts. "
    "The platform is trusted by 10 million users. "
)


@pytest.fixture()
def no_ranking(monkeypatch):
    """Simulate the failure mode: the top-k search returns nothing at all."""
    monkeypatch.setattr(EmbeddingService, "search", lambda self, db, org_id, query, k=8: [])


def _types(retrieved):
    return {i.title: i.type for i in retrieved.items}


def test_a_matching_fact_is_retrieved_even_when_the_ranking_drops_it(db, org_id, user_id, no_ranking):
    helpers.make_rule(db, org_id, user_id, type_="FACT", title="Onboarding figure",
                      body="Nexus Cloud 2.0 cuts onboarding time by 80% for enterprise accounts.")
    retrieved = retrieve_knowledge(db, org_id, CONTENT)
    assert "Onboarding figure" in _types(retrieved)


def test_a_fact_written_with_a_different_unit_still_covers_the_content(db, org_id, user_id, no_ranking):
    helpers.make_rule(db, org_id, user_id, type_="CLAIM", title="Reach claim",
                      body="The platform is used by 10 million users, reported for 2025.")
    retrieved = retrieve_knowledge(db, org_id, CONTENT)
    assert "Reach claim" in _types(retrieved)


def test_an_unrelated_fact_is_not_swept_in(db, org_id, user_id, no_ranking):
    helpers.make_rule(db, org_id, user_id, type_="FACT", title="Office address",
                      body="The registered office is at 22 Harbor Lane, Lisbon.")
    retrieved = retrieve_knowledge(db, org_id, CONTENT)
    assert "Office address" not in _types(retrieved)


def test_pending_knowledge_is_never_offered_as_evidence(db, org_id, user_id, no_ranking):
    item = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Unapproved figure",
                             body="Onboarding is 80% faster than last year.")
    item.status = "PENDING"
    db.flush()
    assert "Unapproved figure" not in _types(retrieve_knowledge(db, org_id, CONTENT))


def test_the_pass_is_bounded(db, org_id, user_id, no_ranking):
    for n in range(MAX_LEXICAL_ITEMS + 6):
        helpers.make_rule(db, org_id, user_id, type_="FACT", title=f"Onboarding figure {n}",
                          body=f"Variant {n} cuts onboarding time by 80% for new accounts.")
    retrieved = retrieve_knowledge(db, org_id, CONTENT)
    assert len([i for i in retrieved.items if i.type == "FACT"]) <= MAX_LEXICAL_ITEMS


def test_retrieval_and_the_claim_agent_agree_end_to_end(db, org_id, user_id, no_ranking):
    """The journey the judge demo depends on: approved fact in, citable SUPPORTED finding out."""
    rule = helpers.make_rule(db, org_id, user_id, type_="FACT", title="Onboarding figure",
                             body="Nexus Cloud 2.0 cuts onboarding time by 80% for enterprise accounts.")
    knowledge = retrieve_knowledge(db, org_id, CONTENT)
    canonical = CanonicalContent(input_type="TEXT", full_text=CONTENT)

    findings = a3_claims.run(None, None, canonical, knowledge).payload["findings"]

    supported = [f for f in findings if f["status"] == "SUPPORTED"]
    assert [e["knowledge_item_id"] for e in supported[0]["evidence"]] == [str(rule.id)]
    assert supported[0]["original_text"].startswith("Nexus Cloud 2.0 cuts onboarding")
