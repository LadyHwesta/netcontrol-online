"""Correcting someone's account, and taking them out of an organization."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from helpers import auth, login, register
from test_organizations import _org_owner

SOON = datetime.now(timezone.utc) + timedelta(hours=2)


@pytest.fixture
def admin(client):
    register(client)
    return auth(login(client, "W1TEST"))


@pytest.fixture
def pat(client, admin):
    """An approved member of the same organization."""
    uid = register(client, callsign="W2PAT", name="Pat", email="pat@example.com").json()["id"]
    client.patch(f"/admin/users/{uid}/approve", headers=admin)
    return uid, auth(login(client, "W2PAT"))


@pytest.fixture
def org(client, admin):
    return client.get("/auth/me", headers=admin).json()["current_org_id"]


def edit(client, who, uid, **changes):
    return client.patch(f"/admin/users/{uid}", json=changes, headers=who)


def signs(client, who, org):
    return [m["callsign"] for m in client.get(f"/orgs/{org}/members", headers=who).json()]


def storm_net(client, admin):
    net = client.post("/nets", json={"name": "Storm Net", "storm_watch": True}, headers=admin).json()["id"]
    client.put(f"/nets/{net}/shares", json={"share_with_all": True}, headers=admin)
    shift = client.post(f"/nets/{net}/storm-shifts", headers=admin, json={
        "starts_at": SOON.isoformat(), "ends_at": (SOON + timedelta(hours=1)).isoformat(), "minutes": 60}).json()[0]["id"]
    return net, shift


def shift_sign(client, admin, net):
    return client.get(f"/nets/{net}/storm-shifts", headers=admin).json()["shifts"][0]["callsign"]


def weekly_signup(client, admin, pat, net):
    client.post(f"/nets/{net}/schedules", headers=admin, json={"day_of_week": 2, "start_time": "19:00", "timezone": "UTC"})
    slot = client.get(f"/nets/{net}/upcoming", headers=admin).json()[1]
    r = client.post(f"/nets/{net}/signups", headers=pat[1], json={"schedule_id": slot["schedule_id"], "slot_date": slot["slot_date"], "callsign": "W2PAT", "name": "Pat", "email": "pat@example.com"})
    assert r.status_code == 201, r.text


def weekly(client, admin, net):
    return [s for slot in client.get(f"/nets/{net}/upcoming", headers=admin).json() for s in slot["signups"]]


class TestEdit:
    def test_changes_only_what_is_given(self, client, admin, pat):
        r = edit(client, admin, pat[0], callsign=" w2patt ").json()
        assert (r["callsign"], r["name"], r["email"], r["email_verified"]) == ("W2PATT", "Pat", "pat@example.com", True)
        assert login(client, "W2PATT")

    def test_system_admin_only(self, client, admin, pat):
        assert edit(client, pat[1], pat[0], name="X").status_code == 403

    @pytest.mark.parametrize("bad", [{"callsign": "w1test"}, {"email": "TEST@example.com"}, {"callsign": " "}, {"name": " "}, {"callsign": "A" * 13}])
    def test_refused(self, client, admin, pat, bad):
        if "email" in bad:
            bad = {"email": client.get("/auth/me", headers=admin).json()["email"].upper()}
        assert edit(client, admin, pat[0], **bad).status_code == 400
        assert client.get("/auth/me", headers=pat[1]).json()["callsign"] == "W2PAT"

    def test_unknown_person(self, client, admin):
        assert edit(client, admin, 9999, name="X").status_code == 404

    def test_new_email_has_to_be_confirmed(self, client, admin, pat, smtp_configured, sent_emails, app_base_url):
        client.post("/auth/forgot-password", json={"identifier": "W2PAT"})
        reset = re.search(r"resetpw=([\w-]+)", sent_emails[-1]["body_text"]).group(1)
        r = edit(client, admin, pat[0], email="Pat@New.example.com").json()
        assert (r["email"], r["email_verified"]) == ("pat@new.example.com", False)
        assert sent_emails[-1]["to"] == ["pat@new.example.com"]
        assert "An administrator changed" in sent_emails[-1]["body_text"]
        signin = {"username": "W2PAT", "password": "testpass123"}
        assert client.post("/auth/login", data=signin).status_code == 403
        # The link sent to the old address is dead.
        assert client.post("/auth/reset-password", json={"token": reset, "password": "newpass1234"}).status_code == 400
        token = re.search(r"token=([\w-]+)", sent_emails[-1]["body_text"]).group(1)
        client.get(f"/auth/verify-email?token={token}")
        assert client.post("/auth/login", data=signin).status_code == 200

    def test_an_unused_invite_goes_to_the_new_address(self, client, admin, org, smtp_configured, sent_emails, app_base_url):
        uid = client.post(f"/orgs/{org}/users", headers=admin, json={"callsign": "W3NEW", "name": "New", "email": "typo@example.com"}).json()["id"]
        old = re.search(r"setpw=([\w-]+)", sent_emails[-1]["body_text"]).group(1)
        assert edit(client, admin, uid, email="right@example.com").json()["email_verified"] is True
        new = re.search(r"setpw=([\w-]+)", sent_emails[-1]["body_text"]).group(1)
        assert client.post("/auth/set-password", json={"token": old, "password": "newpass1234"}).status_code == 400
        assert client.post("/auth/set-password", json={"token": new, "password": "newpass1234"}).status_code == 200

    def test_upcoming_sign_ups_follow(self, client, admin, pat):
        net, shift = storm_net(client, admin)
        client.put(f"/nets/{net}/shares", json={"user_ids": [pat[0]], "editor_user_ids": [pat[0]]}, headers=admin)
        assert client.post(f"/storm-shifts/{shift}/sign-up", headers=pat[1]).status_code == 200
        weekly_signup(client, admin, pat, net)
        edit(client, admin, pat[0], callsign="W2PATT", email="new@example.com")
        assert shift_sign(client, admin, net) == "W2PATT"
        assert [(s["callsign"], s["email"]) for s in weekly(client, admin, net)] == [("W2PATT", "new@example.com")]

    def test_own_profile_does_the_same(self, client, admin, pat):
        net, shift = storm_net(client, admin)
        client.post(f"/storm-shifts/{shift}/sign-up", headers=pat[1])
        client.patch("/auth/profile", headers=pat[1], json={"name": "Pat", "email": "pat@example.com", "callsign": "W2PATT", "phone": "555"})
        assert shift_sign(client, admin, net) == "W2PATT"
        assert client.get("/auth/me", headers=pat[1]).json()["phone"] == "555"


class TestRemoveFromOrganization:
    def remove(self, client, who, org, uid):
        return client.delete(f"/orgs/{org}/members/{uid}", headers=who)

    def test_leaves_the_account(self, client, admin, org, pat):
        assert self.remove(client, admin, org, pat[0]).status_code == 204
        assert signs(client, admin, org) == ["W1TEST"]
        me = client.get("/auth/me", headers=auth(login(client, "W2PAT"))).json()
        assert me["current_org_id"] is None
        assert self.remove(client, admin, org, pat[0]).status_code == 404

    def test_access_and_upcoming_sign_ups_go(self, client, admin, org, pat):
        net, shift = storm_net(client, admin)
        client.put(f"/nets/{net}/shares", json={"user_ids": [pat[0]], "editor_user_ids": [pat[0]]}, headers=admin)
        client.post(f"/storm-shifts/{shift}/sign-up", headers=pat[1])
        weekly_signup(client, admin, pat, net)
        assert self.remove(client, admin, org, pat[0]).status_code == 204
        assert client.get(f"/nets/{net}", headers=pat[1]).status_code in (403, 404)
        assert client.get("/nets", headers=pat[1]).json() == []
        assert shift_sign(client, admin, net) is None
        assert weekly(client, admin, net) == []

    def test_refused_while_they_own_a_net(self, client, admin, org, pat):
        net = client.post("/nets", json={"name": "Pat's Net"}, headers=pat[1]).json()["id"]
        r = self.remove(client, admin, org, pat[0])
        assert r.status_code == 409 and "Pat's Net" in r.json()["detail"]
        client.patch(f"/nets/{net}/owner", json={"owner_id": client.get('/auth/me', headers=admin).json()["id"]}, headers=admin)
        assert self.remove(client, admin, org, pat[0]).status_code == 204

    def test_who_may(self, client, admin, org, pat):
        me = client.get("/auth/me", headers=admin).json()["id"]
        assert self.remove(client, admin, org, me).status_code == 400
        assert self.remove(client, pat[1], org, me).status_code == 403
        other = auth(_org_owner(client, admin["Authorization"].split()[1], "W9OTH", "other", "Other"))
        assert self.remove(client, other, org, pat[0]).status_code == 403

    def test_goes_back_to_their_other_organization(self, client, admin, org, pat):
        other = auth(_org_owner(client, admin["Authorization"].split()[1], "W9OTH", "other", "Other"))
        oid = client.get("/auth/me", headers=other).json()["current_org_id"]
        client.post(f"/admin/users/{pat[0]}/orgs", json={"org_id": oid}, headers=admin)
        self.remove(client, admin, org, pat[0])
        assert client.get("/auth/me", headers=pat[1]).json()["current_org_id"] == oid
