"""
"Sign in with your club account" (routers/club_login.py, club_link.py). The
club's Odoo is played by `odoo` below; the real one has its own tests.
"""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import club_link
from helpers import auth, login, register

URL = "https://club.example.org"


class FakeOdoo:
    def __init__(self):
        self.person = {"subject": "db:7", "callsign": "W7NEW", "email": "new@example.com", "name": "New Member", "current_member": True}
        self.netcontrol_url = "http://testserver"
        self.calls = []
        self.status = 200

    def post(self, url, json=None, headers=None, **kw):
        assert kw["follow_redirects"] is False
        self.calls.append((url, json, headers))
        body = self.person if url.endswith("/login") else {"netcontrol_url": self.netcontrol_url}
        return httpx.Response(self.status, json=body)


@pytest.fixture
def odoo(monkeypatch):
    fake = FakeOdoo()
    monkeypatch.setattr(club_link.httpx, "post", fake.post)
    monkeypatch.setattr(club_link.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    return fake


@pytest.fixture
def club(client, admin_headers, odoo):
    """An organization connected to its Odoo: (org_id, its admin's headers)."""
    client.post("/auth/register", json={"callsign": "W1OWN", "name": "Owner", "email": "own@example.com", "password": "testpass123",
                                        "org_name": "The Club", "org_website_url": "https://example.org"})
    org = next(o for o in client.get("/admin/organizations", headers=admin_headers).json() if o["name"] == "The Club")
    client.patch(f"/admin/organizations/{org['id']}/approve", headers=admin_headers)
    headers = auth(login(client, "W1OWN"))
    resp = client.put(f"/orgs/{org['id']}/odoo", json={"url": URL, "key": "secret-key"}, headers=headers)
    assert resp.status_code == 200, resp.text
    return org["id"], headers


def _sign_in(client, headers=None, state=None):
    """Go through the club's Odoo; returns what the main page is told."""
    resp = client.post("/auth/odoo/start", json={"org_slug": "the-club"}, headers=headers or {})
    assert resp.status_code == 200, resp.text
    sent = parse_qs(urlsplit(resp.json()["url"]).query)
    resp = client.get("/auth/odoo/callback", params={"code": "abc", "state": state or sent["state"][0]}, follow_redirects=False)
    assert resp.status_code == 303
    return {k: v[0] for k, v in parse_qs(urlsplit(resp.headers["location"]).query).items()}


def _pending(client, club):
    return [m["callsign"] for m in client.get(f"/orgs/{club[0]}/pending-members", headers=club[1]).json()]


class TestNewPerson:
    def test_current_member_goes_straight_in(self, client, club):
        assert _sign_in(client) == {"club": "ok"}
        data = client.post("/auth/odoo/finish").json()
        assert data["user"]["callsign"] == "W7NEW"
        assert data["user"]["current_org_id"] == club[0]
        assert client.post("/nets", json={"name": "Mine", "is_ares": False}, headers=auth(data["access_token"])).status_code == 201

    def test_second_time_is_the_same_account_even_if_details_changed(self, client, club, odoo):
        _sign_in(client)
        first = client.post("/auth/odoo/finish").json()["user"]["id"]
        odoo.person.update(callsign="K7CHANGED"[:8], email="other@example.com", current_member=False)
        assert _sign_in(client) == {"club": "ok"}
        assert client.post("/auth/odoo/finish").json()["user"]["id"] == first

    def test_not_a_current_member_waits(self, client, club, odoo, smtp_configured, sent_emails):
        odoo.person["current_member"] = False
        client.patch(f"/orgs/{club[0]}/members/{client.get('/auth/me', headers=club[1]).json()['id']}/notify", headers=club[1])
        assert _sign_in(client) == {"club": "waiting"}
        assert client.post("/auth/odoo/finish").status_code == 401
        assert _pending(client, club) == ["W7NEW"]
        assert any("Request to Join" in str(e) for e in sent_emails)

    def test_everyone_waits_if_the_club_wants_that(self, client, club):
        client.put(f"/orgs/{club[0]}/odoo", json={"url": URL, "auto_approve": False}, headers=club[1])
        assert _sign_in(client) == {"club": "waiting"}

    @pytest.mark.parametrize("missing", ["callsign", "email", "subject"])
    def test_incomplete_club_record(self, client, club, odoo, missing):
        odoo.person[missing] = False
        assert _sign_in(client)["club"] == "error"


class TestExistingAccount:
    """A club's Odoo can't be a way into accounts that aren't tied to it."""

    def test_needs_that_accounts_password_once(self, client, club, odoo, admin_headers):
        register(client, "W2OLD", email="old@example.com")
        user = next(u for u in client.get("/admin/users", headers=admin_headers).json() if u["callsign"] == "W2OLD")
        assert client.patch(f"/admin/users/{user['id']}/approve", headers=admin_headers).status_code == 200
        odoo.person.update(callsign="W2OLD", email="whatever@example.com")
        assert _sign_in(client) == {"club": "link", "callsign": "W2OLD"}
        assert client.post("/auth/odoo/finish").status_code == 401
        assert client.post("/auth/odoo/link", json={"password": "wrong"}).status_code == 401
        resp = client.post("/auth/odoo/link", json={"password": "testpass123"})
        assert resp.status_code == 200, resp.text
        assert club[0] in [o["id"] for o in client.get("/orgs/mine", headers=auth(resp.json()["access_token"])).json()]
        assert _sign_in(client) == {"club": "ok"}

    def test_matched_by_email_too(self, client, club, odoo):
        odoo.person.update(callsign="W9XYZ", email="OWN@example.com")
        assert _sign_in(client) == {"club": "link", "callsign": "W1OWN"}

    def test_call_sign_and_email_of_two_people(self, client, club, odoo):
        register(client, "W2OLD", email="old@example.com")
        odoo.person.update(callsign="W2OLD", email="own@example.com")
        assert _sign_in(client)["club"] == "error"

    def test_never_a_system_admin(self, client, club, odoo, admin_headers):
        me = client.get("/auth/me", headers=admin_headers).json()
        odoo.person.update(callsign=me["callsign"])
        assert _sign_in(client)["club"] == "error"
        assert client.post("/auth/odoo/start", json={"org_slug": "the-club"}, headers=admin_headers).status_code == 403

    def test_becoming_a_system_admin_ends_it(self, client, club, admin_headers):
        _sign_in(client)
        user = client.post("/auth/odoo/finish").json()["user"]
        client.patch(f"/admin/users/{user['id']}/make-admin", headers=admin_headers)
        assert _sign_in(client)["club"] == "error"

    def test_doesnt_switch_an_account_back_on(self, client, club, odoo, admin_headers):
        _sign_in(client)
        user = client.post("/auth/odoo/finish").json()["user"]
        client.patch(f"/admin/users/{user['id']}/deactivate", headers=admin_headers)
        assert _sign_in(client) == {"club": "waiting"}

    def test_connect_from_the_account_page(self, client, club, odoo):
        odoo.person.update(callsign="W5DIFF", email="diff@example.com")
        assert _sign_in(client, headers=club[1]) == {"club": "connected"}
        assert [c["connected"] for c in client.get("/auth/odoo/mine", headers=club[1]).json()] == [True]
        assert _sign_in(client) == {"club": "ok"}
        assert client.post("/auth/odoo/finish").json()["user"]["callsign"] == "W1OWN"
        client.delete(f"/auth/odoo/mine/{club[0]}", headers=club[1])
        assert [c["connected"] for c in client.get("/auth/odoo/mine", headers=club[1]).json()] == [False]


class TestBrowserSteps:
    def test_reason_is_shown_but_isnt_in_the_address(self, client, club, odoo):
        odoo.person["callsign"] = False
        assert _sign_in(client) == {"club": "error"}
        assert "no call sign" in client.get("/auth/odoo/problem").json()["why"]
        client.cookies.clear()
        assert "try again" in client.get("/auth/odoo/problem").json()["why"]

    def test_wrong_state_or_no_cookie(self, client, club, odoo):
        before = len(odoo.calls)
        assert _sign_in(client, state="made-up")["club"] == "error"
        client.cookies.clear()
        resp = client.get("/auth/odoo/callback", params={"code": "abc", "state": "x"}, follow_redirects=False)
        assert "club=error" in resp.headers["location"]
        assert len(odoo.calls) == before

    def test_finish_and_link_refuse_other_sites(self, client, club):
        _sign_in(client)
        for path, body in (("/auth/odoo/finish", None), ("/auth/odoo/link", {"password": "x"})):
            assert client.post(path, json=body, headers={"Origin": "https://demo.testserver"}).status_code == 403
        assert client.post("/auth/odoo/finish", headers={"Origin": "http://testserver"}).status_code == 200


class TestConnectingTheClub:
    def test_only_that_organizations_admin(self, client, club, admin_headers, user_headers):
        for headers in (admin_headers, user_headers):
            assert client.get(f"/orgs/{club[0]}/odoo", headers=headers).status_code == 403
            assert client.put(f"/orgs/{club[0]}/odoo", json={"url": URL, "key": "k"}, headers=headers).status_code == 403

    def test_key_is_never_shown_and_is_sent_as_a_header(self, client, club, odoo):
        assert "secret-key" not in client.get(f"/orgs/{club[0]}/odoo", headers=club[1]).text
        assert odoo.calls[0][2]["Authorization"] == "Bearer secret-key"

    def test_wrong_key_isnt_saved(self, client, club, odoo):
        odoo.status = 401
        assert client.put(f"/orgs/{club[0]}/odoo", json={"url": URL, "key": "bad"}, headers=club[1]).status_code == 400
        odoo.status = 200
        assert _sign_in(client) == {"club": "ok"}

    def test_odoo_set_up_for_another_site(self, client, club, odoo):
        odoo.netcontrol_url = "https://elsewhere.example.org"
        assert client.put(f"/orgs/{club[0]}/odoo", json={"url": URL}, headers=club[1]).status_code == 400

    def test_new_address_needs_a_key_and_forgets_everyone(self, client, club):
        _sign_in(client)
        other = "https://other.example.org"
        assert client.put(f"/orgs/{club[0]}/odoo", json={"url": other}, headers=club[1]).status_code == 400
        assert client.get(f"/orgs/{club[0]}/odoo", headers=club[1]).json()["people"] == 1
        assert client.put(f"/orgs/{club[0]}/odoo", json={"url": other, "key": "k"}, headers=club[1]).json()["people"] == 0

    def test_disconnecting(self, client, club):
        assert [c["slug"] for c in client.get("/auth/odoo/clubs").json()] == ["the-club"]
        assert client.delete(f"/orgs/{club[0]}/odoo", headers=club[1]).status_code == 204
        assert client.get("/auth/odoo/clubs").json() == []
        assert client.post("/auth/odoo/start", json={"org_slug": "the-club"}).status_code == 404


class TestAddress:
    @pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.8", "169.254.169.254", "192.168.1.5", "::1", "fd00::1"])
    def test_inside_addresses_refused(self, monkeypatch, ip):
        monkeypatch.setattr(club_link.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (ip, 443))])
        with pytest.raises(club_link.ClubLinkError):
            club_link.call(URL, "k", "/netcontrol/api/check")

    def test_tidied(self):
        assert club_link.normalize_url(" club.example.org/web#home ") == URL
        for bad in ("http://club.example.org", "ftp://x.org", "https://u:p@x.org", "https://"):
            with pytest.raises(club_link.ClubLinkError):
                club_link.normalize_url(bad)
