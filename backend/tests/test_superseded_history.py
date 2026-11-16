"""The supersession pointers a proof tree needs, written where supersession already happens.

`state = SUPERSEDED` says a conclusion was withdrawn; it does not say what replaced it. Both
`ReviewFinding.superseded_by` and `Repair.superseded_by` existed for that second half of the answer
and were never written, so a reviewer reading a withdrawn finding or an old repair reached a dead
end. A re-run and a second repair are the two moments the successor genuinely exists, so the link is
written there and nowhere else — which is also why a history Argus cannot read is left unlinked
rather than guessed at.
"""
import uuid

from app.agents import orchestrator
from app.models.audit import AuditEvent
from app.models.repair import Repair
from app.models.review import ReviewFinding
from app.schemas.contracts import AdjudicationOutput, ConsolidatedFinding, CorrectionOutput
from app.services.reasoning import build_trace

from tests import helpers


def _conclusion_again(retired: ReviewFinding):
    """The same conclusion, re-established by the new run: same category, same words.

    Taken from the row being replaced rather than restated here, so the test cannot drift into
    matching nothing and still passing."""
    return AdjudicationOutput(consolidated=[ConsolidatedFinding(
        finding_key="F3", category=retired.category, severity=retired.severity,
        status=retired.status, original_text=retired.original_text,
        explanation="stale market share figure")])


def _persist(db, review, item, version, retired):
    orchestrator._persist_results(db, review, item, version, _conclusion_again(retired),
                                  CorrectionOutput())


def test_a_rerun_links_the_withdrawn_conclusion_to_the_one_that_replaced_it(db, org_id, user_id):
    item, version, review, finding = helpers.make_review_with_finding(db, org_id, user_id)
    orchestrator.reset_for_rerun(db, review)
    db.refresh(finding)
    assert finding.state == "SUPERSEDED" and finding.superseded_by is None

    _persist(db, review, item, version, finding)
    db.refresh(finding)
    replacement = (db.query(ReviewFinding)
                   .filter(ReviewFinding.review_id == review.id,
                           ReviewFinding.state == "ACTIVE").one())

    assert finding.superseded_by == replacement.id
    # The pointer is what the trace reports, so the proof tree can name the successor.
    assert build_trace(db, org_id, finding, review)["finding"]["superseded_by"] == str(replacement.id)


def test_two_withdrawn_conclusions_about_the_same_words_are_not_guessed_at(db, org_id, user_id):
    """Ambiguous history stays unlinked rather than pointing at whichever row a query returns first.

    Both retired rows say the same thing about the same sentence, so only one of them can be the
    successor — and Argus does not know which, so it says nothing instead of inventing an answer."""
    item, version, review, first = helpers.make_review_with_finding(db, org_id, user_id)
    second = ReviewFinding(org_id=org_id, review_id=review.id, agent_id=first.agent_id,
                           category=first.category, severity=first.severity, status=first.status,
                           original_text=first.original_text, explanation="same claim, earlier row")
    db.add(second)
    db.commit()

    orchestrator.reset_for_rerun(db, review)
    db.refresh(first)
    db.refresh(second)
    assert {first.state, second.state} == {"SUPERSEDED"}

    _persist(db, review, item, version, first)
    db.refresh(first)
    db.refresh(second)

    assert first.superseded_by is None and second.superseded_by is None


def _set_repair_state(db, repair_id, status):
    """Move a repair to the state the panel would be showing before the next human action.

    The solve itself runs on a worker thread, so waiting for it to settle here would make the test
    depend on how long the repair leg takes. Supersession is about the *request*, so the state is
    written directly."""
    row = db.get(Repair, uuid.UUID(repair_id))
    row.status = status
    db.commit()


def test_a_second_repair_supersedes_the_repair_before_it(client, db, org_id, user_id):
    """get_repair has read the newest run since the first row; the older row never said so."""
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)

    first = client.post(f"/api/v1/reviews/{review.id}/repair").json()
    _set_repair_state(db, first["id"], "REPAIRABLE")
    second = client.post(f"/api/v1/reviews/{review.id}/repair").json()

    assert uuid.UUID(second["id"]) != uuid.UUID(first["id"])
    replaced = db.query(Repair).filter(Repair.id == uuid.UUID(first["id"])).one()
    assert replaced.superseded_by == uuid.UUID(second["id"])
    assert client.get(f"/api/v1/reviews/{review.id}/repair").json()["id"] == second["id"]

    requested = db.query(AuditEvent).filter(
        AuditEvent.action == "review.repair_requested").all()
    assert {p for e in requested for p in e.payload["supersedes"]} == {first["id"]}


def test_a_repair_requested_while_one_is_solving_starts_nothing_new(client, db, org_id, user_id):
    """The expensive leg runs once per click, and a repeated click costs nothing.

    Each repair spends model requests, so a double press that created two rows would also create two
    solves and two superseded pointers for the same question. The reviewer gets the solve already in
    flight back instead, and the panel keeps polling the one job it was given."""
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    first = client.post(f"/api/v1/reviews/{review.id}/repair").json()
    _set_repair_state(db, first["id"], "RUNNING")

    again = client.post(f"/api/v1/reviews/{review.id}/repair").json()

    assert again["id"] == first["id"]
    assert db.query(Repair).filter(Repair.review_id == review.id).count() == 1
    assert db.query(AuditEvent).filter(
        AuditEvent.action == "review.repair_requested").count() == 1


def test_the_first_repair_of_a_review_supersedes_nothing(client, db, org_id, user_id):
    """A review's first repair is not a supersession, and the audit row says so.

    An empty `supersedes` is what tells that apart later in the history view, so a reviewer reading
    one repair cannot mistake it for a replaced one."""
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)

    first = client.post(f"/api/v1/reviews/{review.id}/repair").json()

    assert db.query(Repair).filter(Repair.id == uuid.UUID(first["id"])).one().superseded_by is None
    assert db.query(AuditEvent).filter(
        AuditEvent.action == "review.repair_requested").one().payload["supersedes"] == []
