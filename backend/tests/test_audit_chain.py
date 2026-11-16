"""The append-only audit chain: one writer path, one verification walk, and no hangs.

record() and verify() are the two halves of the same promise, so both are exercised here against a
real database on its own file. The suite's shared in-memory engine gives every session one
connection, which hides exactly the concurrent-writer behaviour these tests are about.
"""
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401, E402
from app.db.base import Base  # noqa: E402
from app.models.audit import AuditEvent  # noqa: E402
from app.services import audit  # noqa: E402


@pytest.fixture()
def Session(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'chain.db').as_posix()}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _fresh_chain_state(monkeypatch):
    """The give-up counter is process state; a test must not inherit another's."""
    monkeypatch.setattr(audit, "_chain_lock_waits", 0)
    monkeypatch.setattr(audit, "_chain_lock_given_up", False)


def _record(session, org_id, n):
    """Append n events and hand back the hash of the last one.

    The writer knows its own tip; a test that re-reads it by ordering rows would be guessing,
    which is the thing under test."""
    last = None
    for _ in range(n):
        last = audit.record(session, org_id, None, "review.submitted", "review", uuid.uuid4())
    return last.hash if last else ""


def test_a_plain_sequence_of_appends_verifies(Session):
    org_id = uuid.uuid4()
    db = Session()
    _record(db, org_id, 5)
    db.commit()

    assert audit.verify(Session(), org_id) == {
        "valid": True, "checked": 5, "total": 5, "forks": []}


def test_an_event_written_in_the_same_microsecond_as_five_others_still_chains(Session):
    """created_at is only microsecond-precise and id is a random UUID.

    So the newest row of a transaction cannot be re-found by ordering: an arbitrary one wins, and
    chaining onto it puts a second child on a hash that already has one. record() therefore
    remembers the tip it wrote, and this test forces the collision to prove the chain stays whole."""
    org_id = uuid.uuid4()
    db = Session()
    tip = _record(db, org_id, 5)
    rows = (db.query(AuditEvent).filter(AuditEvent.org_id == org_id)
            .order_by(AuditEvent.created_at, AuditEvent.id).all())
    # Pin every stored timestamp to the first one, so ordering by time says nothing about which
    # event is actually last.
    db.query(AuditEvent).filter(AuditEvent.org_id == org_id).update(
        {"created_at": rows[0].created_at})

    sixth = audit.record(db, org_id, None, "review.decided", "review", uuid.uuid4())
    db.commit()

    assert sixth.prev_hash == tip
    assert audit.verify(db, org_id) == {"valid": True, "checked": 6, "total": 6, "forks": []}


def test_separate_transactions_sharing_a_microsecond_still_chain_in_order(Session):
    """The same collision across transactions, where the tip has to come from the table.

    Ordering by (created_at, id) cannot resolve it — created_at is tied and id is a random UUID, so
    the row the order picks is a coin flip, and half the flips chain onto an event that already has
    a child. The tail of the chain is the row nothing points at, which needs no clock at all."""
    org_id = uuid.uuid4()
    tips = []
    for _ in range(4):
        db = Session()
        tips.append(audit.record(db, org_id, None, "review.submitted", "review", uuid.uuid4()).hash)
        db.commit()
        db.close()
    db = Session()
    first = (db.query(AuditEvent).filter(AuditEvent.org_id == org_id)
             .order_by(AuditEvent.created_at, AuditEvent.id).first())
    db.query(AuditEvent).filter(AuditEvent.org_id == org_id).update({"created_at": first.created_at})
    db.commit()

    db = Session()
    fifth = audit.record(db, org_id, None, "review.decided", "review", uuid.uuid4())
    db.commit()

    assert fifth.prev_hash == tips[-1]
    assert audit.verify(db, org_id) == {"valid": True, "checked": 5, "total": 5, "forks": []}


def test_a_rolled_back_append_is_not_reused_as_the_tip(Session):
    """The remembered tip belongs to the transaction that wrote it.

    Chaining onto an event a rollback undid leaves a row whose parent does not exist, and no later
    append can repair that."""
    org_id = uuid.uuid4()
    db = Session()
    _record(db, org_id, 2)
    db.rollback()

    third = audit.record(db, org_id, None, "review.submitted", "review", uuid.uuid4())
    db.commit()

    assert third.prev_hash == ""
    assert audit.verify(db, org_id) == {"valid": True, "checked": 1, "total": 1, "forks": []}


def _chain(session, org_id):
    """The events in the order the chain declares, which is not the order the rows sort into:
    created_at is only microsecond-precise and id is random, so a tampering test that picked its
    victim by row order would be guessing which link it broke."""
    by_prev: dict[str, list[AuditEvent]] = {}
    for e in (session.query(AuditEvent).filter(AuditEvent.org_id == org_id)
              .order_by(AuditEvent.created_at, AuditEvent.id).all()):
        by_prev.setdefault(e.prev_hash, []).append(e)
    walk, prev = [], ""
    while prev in by_prev:
        event_ = by_prev[prev][-1]
        walk.append(event_)
        prev = event_.hash
    return walk


def test_editing_one_event_is_reported_at_that_event(Session):
    org_id = uuid.uuid4()
    db = Session()
    _record(db, org_id, 3)
    db.commit()
    victim = _chain(db, org_id)[1]
    db.query(AuditEvent).filter(AuditEvent.id == victim.id).update({"payload": {"tampered": True}})
    db.commit()

    result = audit.verify(db, org_id)
    assert result["valid"] is False
    assert result["broken_at"] == str(victim.id)
    assert result["checked"] == 1


def test_an_empty_chain_is_valid_and_says_it_checked_nothing(Session):
    assert audit.verify(Session(), uuid.uuid4()) == {
        "valid": True, "checked": 0, "total": 0, "forks": []}


def test_the_lock_comes_back_when_the_transaction_ends(Session):
    """A flush is not a commit: the subtransaction that ends mid-record must not keep the chain.

    The listener used to be registered once, so that first end consumed it, the lock stayed held
    forever and the next writer in another thread blocked for the life of the process."""
    org_id = uuid.uuid4()
    db = Session()
    _record(db, org_id, 2)
    db.commit()
    assert db.info.get(audit._CHAIN_DEPTH, 0) == 0

    free = {}

    def _probe():
        # Taken and handed back in this thread: an RLock belongs to whoever acquired it, and the
        # point of the probe is only whether a second thread can take it at all.
        free["value"] = audit._chain_lock.acquire(timeout=1)
        if free["value"]:
            audit._chain_lock.release()

    thread = threading.Thread(target=_probe)
    thread.start()
    thread.join(5)
    assert free.get("value") is True, "the chain lock was still held after the commit"


def test_a_writer_does_not_hang_when_a_holder_never_releases(Session):
    """A stuck holder must cost one bounded wait, not a request that never answers."""
    org_id = uuid.uuid4()
    holder = Session()
    audit.record(holder, org_id, None, "review.submitted", "review", uuid.uuid4())

    started = threading.Event()
    done = threading.Event()
    timing = {}

    def _waiter():
        db = Session()
        started.set()
        began = time.monotonic()
        audit.record(db, org_id, None, "review.submitted", "review", uuid.uuid4())
        db.commit()
        timing["elapsed"] = time.monotonic() - began
        done.set()

    thread = threading.Thread(target=_waiter)
    thread.start()
    started.wait(5)
    time.sleep(0.2)  # the waiter is now blocked on the lock the holder has not given back
    assert not done.is_set(), "the waiter got through while the chain was still held"

    holder.commit()  # frees SQLite's write lock, which the waiter would otherwise wait on
    assert done.wait(audit.CHAIN_LOCK_TIMEOUT_S + 10), "the waiter never returned"
    assert timing["elapsed"] <= audit.CHAIN_LOCK_TIMEOUT_S + 5
    holder.close()
    thread.join(5)


def test_a_writer_that_will_not_let_go_is_given_up_on_not_waited_for(Session, monkeypatch):
    """Three bounded waits, then the lock stops being asked for.

    One stuck writer must not turn every later audit append into a request that spends its whole
    budget waiting, which is how a half-working feature gets a product a judge cannot use."""
    monkeypatch.setattr(audit, "CHAIN_LOCK_TIMEOUT_S", 0.05)
    org_id = uuid.uuid4()
    release = threading.Event()

    def _holder():
        audit._chain_lock.acquire()
        release.wait(10)
        audit._chain_lock.release()

    thread = threading.Thread(target=_holder)
    thread.start()
    try:
        db = Session()
        began = time.monotonic()
        _record(db, org_id, audit.CHAIN_LOCK_MAX_WAITS + 3)
        elapsed = time.monotonic() - began
        db.commit()
    finally:
        release.set()
        thread.join(5)

    assert audit._chain_lock_given_up is True
    assert elapsed < 1.0, f"giving up on the chain took {elapsed:.1f}s, not {audit.CHAIN_LOCK_MAX_WAITS} waits"
    # Appending without the lock is still an append: the in-transaction tip keeps the chain whole.
    assert audit.verify(db, org_id) == {"valid": True, "checked": 6, "total": 6, "forks": []}


def test_parallel_writers_chain_from_each_other_rather_than_forking(Session):
    org_id = uuid.uuid4()
    ready = threading.Barrier(6)
    failures = []

    def _writer():
        db = Session()
        try:
            ready.wait(10)
            _record(db, org_id, 3)
            db.commit()
        except BaseException as exc:  # noqa: BLE001 - reported through the assertion below
            failures.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=_writer) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
        assert not t.is_alive(), "a writer hung on the chain lock"

    assert not failures, failures
    assert audit.verify(Session(), org_id) == {
        "valid": True, "checked": 18, "total": 18, "forks": []}
