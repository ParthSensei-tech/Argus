"""A non-eager deployment whose queue is not answering: 503, a stopped row, and no orphan.

The hosted build dispatches on the in-process pool, so these Celery legs are the self-hosted
reviewer's path — and the one where a broker that is configured but down currently surfaces as a
500 traceback plus a row sitting at QUEUED for a worker that will never arrive. A half-working
queue must read as a service that is briefly not taking work, never as a job that was accepted and
quietly lost.
"""
import uuid

import pytest
from kombu.exceptions import OperationalError

import app.api.v1.impact as impact_api
import app.api.v1.knowledge as knowledge_api
import app.api.v1.reviews as reviews_api
import app.worker.tasks as tasks
from app.core.config import get_settings
from app.models.knowledge import KnowledgeSource
from app.models.repair import Repair
from app.models.review import Review
from app.services import jobs
from tests import helpers

settings = get_settings()

BROKEN_QUEUE = OperationalError("no broker answered")

# conftest stubs dispatch so no test spawns a real thread; the outage is in the broker, so these
# tests put the production functions back and break the thing underneath them.
_REAL = {(reviews_api, "dispatch_review"), (reviews_api, "dispatch_repair"),
         (impact_api, "dispatch_review"), (knowledge_api, "dispatch_ingest")}


@pytest.fixture
def queue_down(monkeypatch):
    """Celery is configured and the broker is not there — the shape of a mis-set-up self host."""
    monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    for module, name in _REAL:
        monkeypatch.setattr(module, name, getattr(jobs, name))

    def raise_out_of_thin_air(*args, **kwargs):
        raise BROKEN_QUEUE

    for name in ("run_review_task", "ingest_source_task", "run_repair_task"):
        monkeypatch.setattr(getattr(tasks, name), "delay", raise_out_of_thin_air)
    return raise_out_of_thin_air


def test_a_review_submitted_into_a_dead_queue_is_refused_not_lost(client, db, queue_down):
    response = client.post("/api/v1/reviews", json={"title": "Q3 post", "input_type": "TEXT",
                                                    "raw_text": "we lead with 40% of the market"})

    assert response.status_code == 503, response.text
    assert "job queue" in response.json()["detail"]
    assert response.headers["retry-after"] == "15"

    review = db.query(Review).one()
    assert review.status == "FAILED"  # not QUEUED: nothing will ever work this row
    assert "job queue did not accept" in review.error


def test_a_url_source_submitted_into_a_dead_queue_says_why(client, db, queue_down, fake_dns):
    response = client.post("/api/v1/knowledge/sources/url", json={"url": "https://good.example/rules"})

    assert response.status_code == 503, response.text
    source = db.query(KnowledgeSource).one()
    assert source.status == "FAILED"
    assert "job queue did not accept" in source.error


def test_a_repair_dispatched_into_a_dead_queue_is_stopped(db, org_id, user_id, queue_down):
    _, _, review, _ = helpers.make_review_with_finding(db, org_id, user_id)
    repair = Repair(org_id=org_id, review_id=review.id, content_version_id=review.content_version_id,
                    original_text="we lead with 40% of the market", created_by=user_id)
    db.add(repair)
    db.commit()

    with pytest.raises(jobs.QueueUnavailable):
        jobs.dispatch_repair(db, repair.id)

    assert db.get(Repair, repair.id).status == "FAILED"
    assert "job queue did not accept" in db.get(Repair, repair.id).error


def test_the_in_process_path_never_asks_the_broker(db, org_id, user_id, monkeypatch):
    """The shipping deployment cannot be broken by a broker outage, and this is the proof.

    Eager dispatch goes to the bounded pool, so a host with no Redis installed still reviews."""
    monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", True)
    submitted, delayed = [], []
    monkeypatch.setattr(jobs, "_submit",
                        lambda fn, entity_id, *, model: submitted.append(model) or "worker-thread")
    monkeypatch.setattr(tasks.run_review_task, "delay", lambda *a, **k: delayed.append(a))

    assert jobs.dispatch_review(db, uuid.uuid4()) == "worker-thread (dev)"
    assert submitted == ["review"]
    assert delayed == []
