"""Who is in the organisation, and what the role gate lets an admin do about it.

These endpoints are the only place an ADMIN/EDITOR/REVIEWER/VIEWER role is written, and that role is
what every other route's `require_roles` reads — so a wrong write here silently opens or closes the
whole API. Tested through the API because that is the contract the team screen is built on: a list
of people rather than of ids, and a refusal that explains itself.
"""

import uuid
from types import SimpleNamespace

import pytest
from app.core import deps
from app.core.deps import OrgContext
from app.main import app
from app.models.audit import AuditEvent
from app.models.identity import OrganisationMember, User
from app.services import audit as audit_service


def _user(db, email, *, full_name=None, user_id=None):
    user = User(id=user_id or uuid.uuid4(), email=email, password_hash="x",
                full_name=full_name or email.split("@")[0].title())
    db.add(user)
    db.flush()
    return user


def _membership(db, org_id, user, role="EDITOR"):
    member = OrganisationMember(org_id=org_id, user_id=user.id, role=role)
    db.add(member)
    db.flush()
    db.commit()
    return member


@pytest.fixture
def as_role(org_id, user_id):
    """Ask for the same routes with a caller whose membership says otherwise."""
    def _install(role):
        ctx = OrgContext(org_id=org_id, user=SimpleNamespace(id=user_id), role=role)
        app.dependency_overrides[deps.get_org] = lambda: ctx
    yield _install
    app.dependency_overrides.pop(deps.get_org, None)


def test_the_list_shows_people_because_a_column_of_uuids_is_not_a_team(client, db, org_id, user_id):
    _membership(db, org_id, _user(db, "riley@acme.com", full_name="Riley Rev"), "REVIEWER")
    body = client.get("/api/v1/members").json()
    assert [(m["email"], m["role"]) for m in body] == [("riley@acme.com", "REVIEWER")]
    assert body[0]["full_name"] == "Riley Rev"


def test_an_admin_adds_a_teammate_by_the_email_they_already_have(client, db, org_id, user_id):
    _user(db, "sam@acme.com", full_name="Sam Editor")
    added = client.post("/api/v1/members", json={"email": "SAM@acme.com", "role": "EDITOR"})
    assert added.status_code == 200, added.text
    assert added.json()["email"] == "sam@acme.com"
    assert added.json()["role"] == "EDITOR"
    member = db.query(OrganisationMember).filter(OrganisationMember.org_id == org_id).one()
    assert member.role == "EDITOR"
    event = db.query(AuditEvent).filter(AuditEvent.action == "org.member_added").one()
    assert event.payload["email"] == "sam@acme.com"


def test_an_unknown_email_is_told_what_to_do_about_it(client, db, org_id):
    missing = client.post("/api/v1/members", json={"email": "ghost@acme.com", "role": "VIEWER"})
    assert missing.status_code == 404
    assert "register" in missing.json()["detail"]
    # A refused request must not leave a membership behind for a user who does not exist.
    assert db.query(OrganisationMember).filter(OrganisationMember.org_id == org_id).count() == 0


@pytest.mark.parametrize("email", ["not-an-email", "", "a@b"])
def test_a_malformed_address_is_rejected_before_it_reaches_the_database(client, db, org_id, email):
    bad = client.post("/api/v1/members", json={"email": email, "role": "VIEWER"})
    assert bad.status_code == 422
    assert db.query(OrganisationMember).filter(OrganisationMember.org_id == org_id).count() == 0


def test_a_teammate_is_only_added_once(client, db, org_id):
    user = _user(db, "sam@acme.com")
    assert client.post("/api/v1/members", json={"email": "sam@acme.com", "role": "VIEWER"}).status_code == 200
    again = client.post("/api/v1/members", json={"email": "sam@acme.com", "role": "ADMIN"})
    assert again.status_code == 409
    assert "already" in again.json()["detail"]
    # The refused second call must not have promoted the member either.
    assert db.query(OrganisationMember).filter(OrganisationMember.user_id == user.id).one().role == "VIEWER"


def test_a_role_change_is_written_and_audited(client, db, org_id):
    member = _membership(db, org_id, _user(db, "sam@acme.com"), "VIEWER")
    patched = client.patch(f"/api/v1/members/{member.id}", json={"role": "REVIEWER"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["role"] == "REVIEWER"
    db.expire_all()
    assert db.get(OrganisationMember, member.id).role == "REVIEWER"
    event = db.query(AuditEvent).filter(AuditEvent.action == "org.member_role_changed").one()
    assert event.entity_id == member.id


def test_a_role_change_does_not_need_the_email_again(client, db, org_id):
    member = _membership(db, org_id, _user(db, "sam@acme.com"), "VIEWER")
    no_email = client.patch(f"/api/v1/members/{member.id}", json={"role": "EDITOR"})
    assert no_email.status_code == 200, no_email.text
    assert client.patch(f"/api/v1/members/{member.id}", json={}).status_code == 422


def test_an_admin_cannot_lock_themselves_out_of_the_organisation(client, db, org_id, user_id):
    self_member = _membership(db, org_id, _user(db, "alex@acme.com", user_id=user_id), "ADMIN")
    demote = client.patch(f"/api/v1/members/{self_member.id}", json={"role": "VIEWER"})
    assert demote.status_code == 400
    assert "demote" in demote.json()["detail"]
    remove = client.delete(f"/api/v1/members/{self_member.id}")
    assert remove.status_code == 400
    assert "remove" in remove.json()["detail"]
    db.expire_all()
    assert db.get(OrganisationMember, self_member.id).role == "ADMIN"


def test_a_member_can_be_removed_once(client, db, org_id):
    member = _membership(db, org_id, _user(db, "sam@acme.com"))
    assert client.delete(f"/api/v1/members/{member.id}").status_code == 200
    assert db.query(OrganisationMember).filter(OrganisationMember.id == member.id).count() == 0
    assert client.delete(f"/api/v1/members/{member.id}").status_code == 404
    assert client.patch(f"/api/v1/members/{uuid.uuid4()}", json={"role": "VIEWER"}).status_code == 404


def test_a_membership_of_another_organisation_is_not_addressable(client, db):
    outsider = _membership(db, uuid.uuid4(), _user(db, "sam@acme.com"), "ADMIN")
    assert client.patch(f"/api/v1/members/{outsider.id}", json={"role": "VIEWER"}).status_code == 404
    assert client.delete(f"/api/v1/members/{outsider.id}").status_code == 404
    db.expire_all()
    assert db.get(OrganisationMember, outsider.id).role == "ADMIN"


@pytest.mark.parametrize("role", ["REVIEWER", "EDITOR", "VIEWER"])
def test_only_an_admin_can_read_or_change_the_team(client, db, org_id, as_role, role):
    _membership(db, org_id, _user(db, "sam@acme.com", user_id=None), role)
    as_role(role)
    seen = client.get("/api/v1/members")
    added = client.post("/api/v1/members", json={"email": "sam@acme.com", "role": "VIEWER"})
    assert seen.status_code == 403, seen.text
    assert added.status_code == 403
    assert "Admin" in seen.json()["detail"]


def test_the_team_list_never_shows_another_organisations_people(client, db):
    _membership(db, uuid.uuid4(), _user(db, "intruder@other.com"), "ADMIN")
    assert client.get("/api/v1/members").json() == []


def test_every_team_write_lands_on_the_audit_chain(client, db, org_id):
    _user(db, "sam@acme.com")
    member = client.post("/api/v1/members", json={"email": "sam@acme.com", "role": "VIEWER"}).json()
    client.patch(f"/api/v1/members/{member['id']}", json={"role": "EDITOR"})
    client.delete(f"/api/v1/members/{member['id']}")

    actions = [e.action for e in db.query(AuditEvent).filter(AuditEvent.org_id == org_id)
               .order_by(AuditEvent.created_at, AuditEvent.id).all()]
    assert actions == ["org.member_added", "org.member_role_changed", "org.member_removed"]
    assert audit_service.verify(db, org_id)["valid"]
