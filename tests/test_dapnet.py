"""
Tests for POCSAG paging via DAPNET (issue follow-up):
  GET/PUT /orgs/{id}/dapnet-credentials  -- org-admin-gated secret, like aprs-key
  PATCH   /auth/dapnet-pager             -- self-service recipient opt-in
  GET     /nets/{id}/page/eligible       -- opted-in org members
  POST    /nets/{id}/page                -- the actual send
  GET     /orgs/{id}/page-log            -- org-admin send history

httpx.post is mocked throughout (dapnet_calls fixture below) -- no real
network call to DAPNET is ever made, matching this codebase's established
pattern (tests/conftest.py's pushed_nets/pushed_nets_and_stats,
tests/test_activitypub.py's ap_deliveries).
"""

import httpx
import pytest

from helpers import auth


@pytest.fixture
def dapnet_calls(monkeypatch):
    """Intercepts httpx.post, records each call's args, and returns a
    settable-status fake response -- same shape as conftest's
    pushed_nets_and_stats fixture."""
    class CallList(list):
        """Plain list can't take arbitrary attributes -- subclass so
        set_status can be attached to the returned calls list (matches
        conftest.py's pushed_nets_and_stats)."""
        pass

    calls = CallList()
    status = {"code": 201}

    class FakeResponse:
        def __init__(self, status_code):
            self.status_code = status_code
            self.text = "" if status_code == 201 else "DAPNET error detail"

    def fake_post(url, auth=None, json=None, timeout=None):
        calls.append({"url": url, "auth": auth, "json": json})
        return FakeResponse(status["code"])

    monkeypatch.setattr(httpx, "post", fake_post)
    calls.set_status = lambda code: status.update(code=code)
    return calls


@pytest.fixture
def dapnet_configured(client, admin_headers, net):
    """Gives the net's org working DAPNET credentials."""
    resp = client.put(f"/orgs/{net['org_id']}/dapnet-credentials", json={
        "dapnet_login": "testuser",
        "dapnet_password": "testpass",
        "dapnet_transmitter_groups": "dl-all,dl-mitte",
    }, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestDapnetCredentials:
    def test_requires_org_admin(self, client, user_headers, net):
        resp = client.get(f"/orgs/{net['org_id']}/dapnet-credentials", headers=user_headers)
        assert resp.status_code == 403

    def test_round_trips(self, client, admin_headers, net, dapnet_configured):
        resp = client.get(f"/orgs/{net['org_id']}/dapnet-credentials", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["dapnet_login"] == "testuser"
        assert data["dapnet_password"] == "testpass"
        assert data["dapnet_transmitter_groups"] == "dl-all,dl-mitte"

    def test_excluded_from_public_org_schema(self, client, admin_headers, net, dapnet_configured):
        resp = client.get("/orgs/mine", headers=admin_headers)
        assert resp.status_code == 200
        for org in resp.json():
            assert "dapnet_password" not in org
            assert "dapnet_login" not in org

    def test_blank_clears_credentials(self, client, admin_headers, net, dapnet_configured):
        resp = client.put(f"/orgs/{net['org_id']}/dapnet-credentials", json={
            "dapnet_login": "", "dapnet_password": "", "dapnet_transmitter_groups": "",
        }, headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["dapnet_login"] is None
        assert data["dapnet_password"] is None


class TestDapnetPagerOptIn:
    def test_defaults_to_false(self, client, user_headers):
        me = client.get("/auth/me", headers=user_headers).json()
        assert me["has_dapnet_pager"] is False

    def test_self_service_toggle(self, client, user_headers):
        resp = client.patch("/auth/dapnet-pager", json={"has_dapnet_pager": True}, headers=user_headers)
        assert resp.status_code == 200
        assert resp.json()["has_dapnet_pager"] is True

        me = client.get("/auth/me", headers=user_headers).json()
        assert me["has_dapnet_pager"] is True


class TestEligiblePagers:
    def test_only_returns_opted_in_members(self, client, admin_headers, user_headers, net):
        resp = client.get(f"/nets/{net['id']}/page/eligible", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json() == []  # no one's opted in yet

        client.patch("/auth/dapnet-pager", json={"has_dapnet_pager": True}, headers=user_headers)
        resp = client.get(f"/nets/{net['id']}/page/eligible", headers=admin_headers)
        assert resp.status_code == 200
        callsigns = {s["callsign"] for s in resp.json()}
        assert "W2USER" in callsigns

    def test_requires_editable_net_access(self, client, user_headers, net):
        resp = client.get(f"/nets/{net['id']}/page/eligible", headers=user_headers)
        assert resp.status_code == 403


class TestSendPage:
    def test_requires_editable_net_access(self, client, user_headers, net):
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Test page",
        }, headers=user_headers)
        assert resp.status_code == 403

    def test_400_when_not_configured(self, client, admin_headers, net):
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Test page",
        }, headers=admin_headers)
        assert resp.status_code == 400
        assert "not configured" in resp.text.lower()

    def test_400_on_empty_callsigns(self, client, admin_headers, net, dapnet_configured):
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": [], "text": "Test page",
        }, headers=admin_headers)
        assert resp.status_code == 400

    def test_400_on_empty_text(self, client, admin_headers, net, dapnet_configured):
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "   ",
        }, headers=admin_headers)
        assert resp.status_code == 400

    def test_400_when_no_transmitter_group(self, client, admin_headers, net):
        client.put(f"/orgs/{net['org_id']}/dapnet-credentials", json={
            "dapnet_login": "testuser", "dapnet_password": "testpass",
        }, headers=admin_headers)
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Test page",
        }, headers=admin_headers)
        assert resp.status_code == 400
        assert "transmitter group" in resp.text.lower()

    def test_success_sends_correct_payload(self, client, admin_headers, net, dapnet_configured, dapnet_calls):
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["w7abc", "w7def"], "text": "Net starting now", "emergency": False,
        }, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["sent_to"] == ["W7ABC", "W7DEF"]

        assert len(dapnet_calls) == 1
        call = dapnet_calls[0]
        assert call["url"] == "https://hampager.de/api/calls"
        assert call["auth"] == ("testuser", "testpass")
        assert call["json"]["text"] == "Net starting now"
        assert call["json"]["callSignNames"] == ["W7ABC", "W7DEF"]
        assert call["json"]["transmitterGroupNames"] == ["dl-all", "dl-mitte"]
        assert call["json"]["emergency"] is False

    def test_emergency_flag_passed_through(self, client, admin_headers, net, dapnet_configured, dapnet_calls):
        client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Evac now", "emergency": True,
        }, headers=admin_headers)
        assert dapnet_calls[0]["json"]["emergency"] is True

    def test_success_logs_page(self, client, admin_headers, net, dapnet_configured, dapnet_calls):
        client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Net starting now",
        }, headers=admin_headers)

        log = client.get(f"/orgs/{net['org_id']}/page-log", headers=admin_headers).json()
        assert len(log) == 1
        assert log[0]["success"] is True
        assert log[0]["recipient_callsigns"] == "W7ABC"
        assert log[0]["error_message"] is None

    def test_dapnet_rejection_returns_502_and_logs_failure(self, client, admin_headers, net, dapnet_configured, dapnet_calls):
        dapnet_calls.set_status(401)
        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Test page",
        }, headers=admin_headers)
        assert resp.status_code == 502

        log = client.get(f"/orgs/{net['org_id']}/page-log", headers=admin_headers).json()
        assert len(log) == 1
        assert log[0]["success"] is False
        assert log[0]["error_message"] is not None

    def test_connect_error_returns_502(self, client, admin_headers, net, dapnet_configured, monkeypatch):
        def raising_post(url, auth=None, json=None, timeout=None):
            raise httpx.ConnectError("boom")
        monkeypatch.setattr(httpx, "post", raising_post)

        resp = client.post(f"/nets/{net['id']}/page", json={
            "callsigns": ["W7ABC"], "text": "Test page",
        }, headers=admin_headers)
        assert resp.status_code == 502


class TestPageLog:
    def test_requires_org_admin(self, client, user_headers, net):
        resp = client.get(f"/orgs/{net['org_id']}/page-log", headers=user_headers)
        assert resp.status_code == 403

    def test_empty_when_nothing_sent(self, client, admin_headers, net):
        resp = client.get(f"/orgs/{net['org_id']}/page-log", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json() == []
