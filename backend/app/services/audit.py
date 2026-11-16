import hashlib
import json
import logging
import threading
import uuid

from sqlalchemy import event, literal, not_, select, text
from sqlalchemy.orm import Session, aliased

from app.models.audit import AuditEvent

# One process-wide lock for every SQLite chain append. It is held from the predecessor read until
# the caller's transaction ends, so a second writer chains from the row the first one committed
# instead of forking the chain behind it. Postgres serialises the same thing with a per-org
# advisory transaction lock, which is why the lock is not needed there.
_chain_lock = threading.RLock()
_CHAIN_DEPTH = "argus_audit_chain_depth"
_CHAIN_LISTENER = "argus_audit_chain_listener"
_TIPS = "argus_audit_chain_tips"
# A holder that will not give the chain up in this long is not going to give it up in any useful
# time — its thread died with the transaction open, or it is parked behind something the caller
# cannot see. Waiting out the clock on every later write would turn one dead worker into a product
# where nothing answers, so a run of timeouts gives up on the lock: appends still chain, and
# /audit/verify reports the fork if one was produced.
CHAIN_LOCK_TIMEOUT_S = 5.0
CHAIN_LOCK_MAX_WAITS = 3
_chain_lock_waits = 0
_chain_lock_given_up = False


def _release_chain(session: Session, transaction) -> None:  # noqa: ARG001
    """Drain every acquire this session made, once its root transaction ends."""
    if session.in_transaction():
        return  # a subtransaction ended; the outer transaction still owns the lock
    for _ in range(session.info.pop(_CHAIN_DEPTH, 0)):
        _chain_lock.release()
    # The remembered tips belong to this transaction. After a commit they are history the next
    # append must read back from the table; after a rollback the rows are gone, and chaining onto
    # one of them would break the chain for good.
    session.info.pop(_TIPS, None)


def _hold_chain(db: Session) -> bool:
    """Take the chain lock for as long as this session's transaction stays open.

    Returns False if a holder did not give it up in time, and the append then runs unlocked: a
    fork is the worse-but-honest outcome, and only the local SQLite path can reach that.

    Both the listener and the count live on the session rather than in a module dict keyed by
    id(session) — a recycled object address would hand the next session somebody else's uncounted
    acquire. The listener is deliberately not once=True: record() flushes, and the end of that
    subtransaction fires it before the root transaction ever does, so a one-shot listener is
    consumed there and the lock is never returned.
    """
    global _chain_lock_waits, _chain_lock_given_up
    log = logging.getLogger("argus.audit")
    if _chain_lock_given_up:
        return False
    if not db.info.get(_CHAIN_LISTENER):
        event.listen(db, "after_transaction_end", _release_chain)
        db.info[_CHAIN_LISTENER] = True
    if not _chain_lock.acquire(timeout=CHAIN_LOCK_TIMEOUT_S):
        _chain_lock_waits += 1
        log.warning("Audit chain lock still held after %.1fs; appending without it.",
                    CHAIN_LOCK_TIMEOUT_S)
        if _chain_lock_waits >= CHAIN_LOCK_MAX_WAITS:
            _chain_lock_given_up = True
            log.warning("Audit chain lock abandoned for this process: a writer died holding it. "
                        "Concurrent appends may fork the chain, which /audit/verify reports.")
        return False
    _chain_lock_waits = 0
    db.info[_CHAIN_DEPTH] = db.info.get(_CHAIN_DEPTH, 0) + 1
    return True


def _predecessor_hash(db: Session, org_id: uuid.UUID) -> str:
    """The hash this org's next event chains onto.

    An event this session has already appended is the tip, remembered rather than re-found: rows
    written in one transaction are the ones most likely to share a stored microsecond.

    Across transactions the tip is the tail of the chain — the row no other row chains onto —
    rather than the newest timestamp. Two writers landing in the same microsecond make "newest" a
    coin flip decided by a random UUID, and chaining onto the loser puts a second child on a hash
    that already has one. A whole chain has exactly one tail, so the choice is not a guess; when it
    is a fork with two tails, the newest wins, ordered the way /audit/verify walks.
    """
    tip = (db.info.get(_TIPS) or {}).get(str(org_id))
    if tip:
        return tip
    child = aliased(AuditEvent)
    has_child = (select(literal(1)).select_from(child)
                 .where(child.prev_hash == AuditEvent.hash, child.org_id == org_id)
                 .correlate(AuditEvent).exists())
    tail = (select(AuditEvent.hash)
            .where(AuditEvent.org_id == org_id, not_(has_child))
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1))
    return db.execute(tail).scalar() or ""


def record(
    db: Session,
    org_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    payload: dict | None = None,
) -> AuditEvent:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{org_id}"})
    else:
        _hold_chain(db)  # the return value only chooses whether to log; the append happens either way
    prev_hash = _predecessor_hash(db, org_id)

    body = {
        "org_id": str(org_id),
        "actor_id": str(actor_id) if actor_id else None,
        "action": action,
        "entity_type": entity_type,
        "entity_id": str(entity_id) if entity_id else None,
        "payload": payload or {},
    }
    digest = _digest(prev_hash, body)
    db.info.setdefault(_TIPS, {})[str(org_id)] = digest
    event_ = AuditEvent(
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload or {},
        prev_hash=prev_hash,
        hash=digest,
    )
    db.add(event_)
    db.flush()
    return event_


def _digest(prev_hash: str, body: dict) -> str:
    return hashlib.sha256((prev_hash + json.dumps(body, sort_keys=True, default=str)).encode()).hexdigest()


def verify(db: Session, org_id: uuid.UUID) -> dict:
    """Recompute the org's chain and report what does not add up.

    The walk is the mirror image of record(): rows are read oldest-first with the primary key as
    the tiebreaker, and a prev_hash with several children is a fork. Reporting forks and a
    checked/total count is deliberate — an honest "the chain broke at this event" is more useful
    than a bare boolean.
    """
    events = (db.query(AuditEvent)
              .filter(AuditEvent.org_id == org_id)
              .order_by(AuditEvent.created_at, AuditEvent.id)
              .all())
    total = len(events)
    if not events:
        return {"valid": True, "checked": 0, "total": 0, "forks": []}

    groups: dict[str, list[AuditEvent]] = {}
    for e in events:
        groups.setdefault(e.prev_hash, []).append(e)

    def detail(e: AuditEvent) -> dict:
        return {"id": str(e.id), "action": e.action, "created_at": e.created_at.isoformat()}

    forks = [detail(o) for group in groups.values() if len(group) > 1 for o in group[:-1]]
    hashes = {e.hash for e in events}
    forks += [detail(e) for e in events if e.prev_hash and e.prev_hash not in hashes]

    prev = ""
    checked = 0
    while prev in groups:
        e = groups[prev][-1]
        body = {
            "org_id": str(e.org_id),
            "actor_id": str(e.actor_id) if e.actor_id else None,
            "action": e.action,
            "entity_type": e.entity_type,
            "entity_id": str(e.entity_id) if e.entity_id else None,
            "payload": e.payload or {},
        }
        if e.hash != _digest(prev, body):
            return {"valid": False, "broken_at": str(e.id), "checked": checked, "total": total,
                    "forks": forks}
        prev = e.hash
        checked += 1

    if checked != total:
        return {"valid": False, "broken_at": "forked_or_disconnected_chain", "checked": checked,
                "total": total, "forks": forks}
    return {"valid": True, "checked": checked, "total": total, "forks": forks}