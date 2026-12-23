"""
The system admin tier (/system): runs the site, isn't part of any organization.
"""

from helpers import auth, login, register
from test_organizations import _org_owner


def _system_admin(client):
    """The first-ever user, registered without an organization."""
    resp = client.post("/auth/register", json={
        "callsign": "ADMIN", "name": "Admin", "email": "admin@example.com", "password": "testpass123",
    })
    assert resp.status_code == 201, resp.text
    assert resp.json()["current_org_id"] is None
    return login(client, "ADMIN")


def _org(client, admin_token, callsign, slug):
    token = _org_owner(client, admin_token, callsign, slug, slug.upper())
    return client.get("/auth/me", headers=auth(token)).json()["current_org_id"], token


def _orgs(client, admin_token):
    return {o["slug"]: o for o in client.get("/admin/organizations", headers=auth(admin_token)).json()}


class TestNoDefaultOrganization:
    def test_registering_needs_an_organization(self, client):
        _system_admin(client)
        resp = client.post("/auth/register", json={
            "callsign": "W1NEW", "name": "New", "email": "new@example.com", "password": "testpass123",
        })
        assert resp.status_code == 400
        assert "organization" in resp.json()["detail"]
        # ...and nothing is left behind
        assert _orgs(client, login(client, "ADMIN")) == {}
        assert register(client, "W1NEW", "New", "new@example.com").status_code == 201

    def test_blank_name_is_not_an_organization(self, client):
        _system_admin(client)
        resp = client.post("/auth/register", json={
            "callsign": "W1NEW", "name": "New", "email": "new@example.com", "password": "testpass123",
            "org_name": "  ", "org_website_url": "https://example.org",
        })
        assert resp.status_code == 400

    def test_joining_needs_an_organization(self, client):
        token = _system_admin(client)
        assert client.post("/orgs/join", json={}, headers=auth(token)).status_code == 400


class TestSeparation:
    def test_system_admin_has_no_organization_of_their_own(self, client):
        token = _system_admin(client)
        org_id, owner = _org(client, token, "W1A", "orga")
        net = client.post("/nets", json={"name": "Net", "is_ares": False}, headers=auth(owner)).json()
        session = client.post(f"/nets/{net['id']}/sessions", json={}, headers=auth(owner)).json()
        h = auth(token)
        assert client.get("/orgs/mine", headers=h).json() == []
        assert client.get("/nets", headers=h).json() == []
        assert client.post("/nets", json={"name": "Mine", "is_ares": False}, headers=h).status_code == 400
        assert client.get(f"/nets/{net['id']}", headers=h).status_code == 404
        assert client.get(f"/sessions/{session['id']}/checkins", headers=h).status_code == 404
        for path in ("members", "pending-members", "nets", "aprs-key", "dapnet-credentials", "activitypub", "languages"):
            assert client.get(f"/orgs/{org_id}/{path}", headers=h).status_code == 403, path

    def test_a_person_can_be_both(self, client):
        token = _system_admin(client)
        org_id, owner = _org(client, token, "W1A", "orga")
        me = client.get("/auth/me", headers=auth(owner)).json()
        assert client.patch(f"/admin/users/{me['id']}/make-admin", headers=auth(token)).status_code == 200
        assert client.get("/admin/organizations", headers=auth(owner)).status_code == 200
        assert client.get(f"/orgs/{org_id}/members", headers=auth(owner)).status_code == 200

    def test_ordinary_people_cannot_use_the_system_endpoints(self, client):
        token = _system_admin(client)
        org_id, owner = _org(client, token, "W1A", "orga")
        h = auth(owner)
        assert client.get("/admin/nets", headers=h).status_code == 403
        assert client.get(f"/admin/organizations/{org_id}/members", headers=h).status_code == 403
        assert client.patch(f"/admin/organizations/{org_id}/approve", headers=h).status_code == 403
        assert client.delete(f"/admin/organizations/{org_id}", headers=h).status_code == 403

    def test_net_list_shows_nothing_from_inside_the_net(self, client):
        token = _system_admin(client)
        _, owner = _org(client, token, "W1A", "orga")
        client.post("/nets", json={"name": "Net", "is_ares": False, "script": "private"}, headers=auth(owner))
        row, = client.get("/admin/nets", headers=auth(token)).json()
        assert set(row) == {"id", "name", "org_id", "owner_callsign"}
        assert row["owner_callsign"] == "W1A"


class TestApproveOrganization:
    def test_founded_at_registration(self, client, smtp_configured, sent_emails):
        token = _system_admin(client)
        client.post("/auth/register", json={
            "callsign": "W1A", "name": "Ann", "email": "ann@example.com", "password": "testpass123",
            "org_name": "New Club", "org_website_url": "https://club.example.org",
        })
        org = _orgs(client, token)["new-club"]
        assert org["needs_admin"] is True
        assert (org["founder_callsign"], org["website_url"]) == ("W1A", "https://club.example.org")
        assert client.patch(f"/admin/organizations/{org['id']}/approve", headers=auth(token)).status_code == 204
        assert _orgs(client, token)["new-club"]["needs_admin"] is False
        assert sent_emails[-1]["to"] == ["ann@example.com"]
        assert client.get("/orgs/mine", headers=auth(login(client, "W1A"))).json()[0]["role"] == "admin"

    def test_founded_from_an_existing_account(self, client):
        token = _system_admin(client)
        _, owner = _org(client, token, "W1A", "orga")
        client.post("/orgs/join", json={"org_name": "Second", "org_website_url": "https://two.example.org"}, headers=auth(owner))
        org = _orgs(client, token)["second"]
        assert org["needs_admin"] is True
        assert client.patch(f"/admin/organizations/{org['id']}/approve", headers=auth(token)).status_code == 204
        assert {o["slug"] for o in client.get("/orgs/mine", headers=auth(owner)).json()} == {"orga", "second"}

    def test_does_not_approve_requests_to_join_others(self, client):
        token = _system_admin(client)
        _org(client, token, "W1A", "orga")
        _, other = _org(client, token, "W2B", "orgb")
        client.post("/orgs/join", json={"org_slug": "orga"}, headers=auth(other))
        client.post("/orgs/join", json={"org_name": "Third", "org_website_url": "https://three.example.org"}, headers=auth(other))
        client.patch(f"/admin/organizations/{_orgs(client, token)['third']['id']}/approve", headers=auth(token))
        assert {o["slug"] for o in client.get("/orgs/mine", headers=auth(other)).json()} == {"orgb", "third"}


class TestDeleteOrganization:
    def test_refuses_while_it_has_nets(self, client):
        token = _system_admin(client)
        org_id, owner = _org(client, token, "W1A", "orga")
        client.post("/nets", json={"name": "Net", "is_ares": False}, headers=auth(owner))
        resp = client.delete(f"/admin/organizations/{org_id}", headers=auth(token))
        assert resp.status_code == 409
        assert "1 net." in resp.json()["detail"]
        assert "orga" in _orgs(client, token)

    def test_members_go_back_to_their_other_organization(self, client):
        """The clean-up for people who were put in "default" by mistake."""
        token = _system_admin(client)
        real_id, owner = _org(client, token, "W1A", "real")
        extra_id, _ = _org(client, token, "W2B", "default")
        me = client.get("/auth/me", headers=auth(owner)).json()
        client.post(f"/admin/users/{me['id']}/orgs", json={"org_id": extra_id}, headers=auth(token))
        assert client.patch("/auth/current-org", json={"org_id": extra_id}, headers=auth(owner)).status_code == 200

        resp = client.delete(f"/admin/organizations/{extra_id}", headers=auth(token))
        assert resp.status_code == 200, resp.text
        assert resp.json()["left_without_org"] == ["W2B"]
        assert client.get("/auth/me", headers=auth(owner)).json()["current_org_id"] == real_id
        assert [o["slug"] for o in client.get("/orgs/mine", headers=auth(owner)).json()] == ["real"]

        # The one with nowhere else to go keeps their account and can ask again.
        left = login(client, "W2B")
        assert client.get("/auth/me", headers=auth(left)).json()["current_org_id"] is None
        assert client.get("/orgs/mine", headers=auth(left)).json() == []
        assert client.post("/orgs/join", json={"org_slug": "real"}, headers=auth(left)).status_code == 201
        client.patch(f"/orgs/{real_id}/members/{client.get('/auth/me', headers=auth(left)).json()['id']}/approve", headers=auth(owner))
        assert client.get("/auth/me", headers=auth(left)).json()["current_org_id"] == real_id

    def test_someone_only_waiting_elsewhere_counts_as_left_without(self, client):
        token = _system_admin(client)
        _org(client, token, "W1A", "real")
        extra_id, _ = _org(client, token, "W2B", "default")
        client.post("/orgs/join", json={"org_slug": "real"}, headers=auth(login(client, "W2B")))
        resp = client.delete(f"/admin/organizations/{extra_id}", headers=auth(token))
        assert resp.json()["left_without_org"] == ["W2B"]


class TestCurrentOrganization:
    def test_rejected_registration_leaves_no_way_into_that_organization(self, client):
        """Registration points current_org_id at the club asked for. Once that
        club says no, being approved elsewhere mustn't open its shared nets."""
        token = _system_admin(client)
        a_id, a = _org(client, token, "W1A", "orga")
        b_id, b = _org(client, token, "W2B", "orgb")
        net = client.post("/nets", json={"name": "A net", "is_ares": False}, headers=auth(a)).json()
        client.put(f"/nets/{net['id']}/shares", json={"share_with_all": True, "user_ids": []}, headers=auth(a))

        uid = client.post("/auth/register", json={
            "callsign": "W3C", "name": "C", "email": "c@example.com", "password": "testpass123", "org_slug": "orga",
        }).json()["id"]
        assert client.post(f"/orgs/{a_id}/members/{uid}/reject", headers=auth(a)).status_code == 204
        assert client.post(f"/admin/users/{uid}/orgs", json={"org_id": b_id}, headers=auth(token)).status_code == 201

        c = login(client, "W3C")
        assert client.get("/auth/me", headers=auth(c)).json()["current_org_id"] == b_id
        assert client.get(f"/nets/{net['id']}", headers=auth(c)).status_code == 404
        assert client.get("/nets", headers=auth(c)).json() == []

    def test_adding_never_demotes(self, client):
        token = _system_admin(client)
        org_id, owner = _org(client, token, "W1A", "orga")
        uid = client.get("/auth/me", headers=auth(owner)).json()["id"]
        assert client.post(f"/admin/users/{uid}/orgs", json={"org_id": org_id, "role": "member"}, headers=auth(token)).status_code == 400
        assert client.get("/orgs/mine", headers=auth(owner)).json()[0]["role"] == "admin"
