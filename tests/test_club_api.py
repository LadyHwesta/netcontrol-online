"""What an organization's Odoo can ask (routers/club_api.py)."""

import pytest

from helpers import auth, login
from test_club_login import _sign_in, club, odoo  # noqa: F401  (fixtures)

KEY = {"Authorization": "Bearer secret-key"}
PAT = "db:7"     # who FakeOdoo signs in


@pytest.fixture
def pat(client, club):
    _sign_in(client)
    return auth(client.post("/auth/odoo/finish").json()["access_token"])


@pytest.fixture
def net(client, club):
    """The club admin's weekly net with a broadcaster, shared with nobody."""
    net = client.post("/nets", json={"name": "Weekly", "is_ares": False, "has_broadcast": True, "broadcast_label": "Newsline"}, headers=club[1]).json()
    sched = client.post(f"/nets/{net['id']}/schedules", json={"day_of_week": 1, "start_time": "19:30", "timezone": "America/Los_Angeles"}, headers=club[1]).json()
    return net["id"], sched["id"]


def _share(client, club, net, **kw):
    resp = client.put(f"/nets/{net[0]}/shares", json={"share_with_all": True, "can_edit_all": True, "user_ids": [], **kw}, headers=club[1])
    assert resp.status_code < 300, resp.text


def _slots(client, subject=PAT):
    return client.post("/club/the-club/slots", json={"subject": subject}, headers=KEY).json()


def _sign_up(client, net, day, role="net_control", subject=PAT):
    return client.post("/club/the-club/signups", json={"subject": subject, "schedule_id": net[1], "date": day, "role": role}, headers=KEY)


def test_wrong_key_or_club(client, club, pat):
    for slug, headers in (("the-club", {}), ("the-club", {"Authorization": "Bearer nope"}), ("no-club", KEY)):
        for path, body in (("slots", {}), ("signups", {"schedule_id": 1, "date": "2030-01-01", "role": "net_control"}), ("signups/cancel", {"signup_id": 1})):
            assert client.post(f"/club/{slug}/{path}", json={"subject": PAT, **body}, headers=headers).status_code == 401


def test_sign_up_and_off_shows_on_both_sides(client, club, pat, net):
    _share(client, club, net)
    slots = _slots(client)["slots"]
    assert len(slots) == 8 and slots[0]["net"] == "Weekly" and slots[0]["time"] == "19:30"
    assert [(d["label"], d["open"], d["callsign"]) for d in slots[0]["duties"]] == [("Net Control", True, None), ("Newsline", True, None)]
    day = slots[0]["date"]

    resp = _sign_up(client, net, day)
    assert resp.status_code == 201, resp.text
    there = client.get(f"/nets/{net[0]}/upcoming", headers=pat).json()[0]["signups"]
    assert [(s["callsign"], s["role"], s["is_mine"]) for s in there] == [("W7NEW", "net_control", True)]
    assert _slots(client)["slots"][0]["duties"][0]["signup_id"] == resp.json()["signup_id"]
    assert _sign_up(client, net, day).status_code == 409

    # Taken off in NetControl, open again in Odoo; and the other way round.
    client.delete(f"/signups/{resp.json()['signup_id']}", headers=pat)
    assert _slots(client)["slots"][0]["duties"][0]["open"]
    mine = _sign_up(client, net, day, "broadcaster").json()["signup_id"]
    for _ in range(2):
        assert client.post("/club/the-club/signups/cancel", json={"subject": PAT, "signup_id": mine}, headers=KEY).status_code == 204
    assert client.get(f"/nets/{net[0]}/signups", headers=pat).json() == []


def test_someone_elses_date(client, club, pat, net):
    _share(client, club, net)
    day = _slots(client)["slots"][0]["date"]
    theirs = client.post(f"/nets/{net[0]}/signups", json={"schedule_id": net[1], "slot_date": day, "role": "both", "callsign": "W1OWN"}, headers=club[1]).json()
    duties = _slots(client)["slots"][0]["duties"]
    assert [(d["callsign"], d["open"], d["signup_id"]) for d in duties] == [("W1OWN", False, None)] * 2
    client.post("/club/the-club/signups/cancel", json={"subject": PAT, "signup_id": theirs["id"]}, headers=KEY)
    assert len(client.get(f"/nets/{net[0]}/signups", headers=club[1]).json()) == 1


def test_same_rules_as_in_netcontrol(client, club, pat, net):
    day = client.get(f"/nets/{net[0]}/upcoming", headers=club[1]).json()[0]["slot_date"]
    assert _slots(client)["slots"] == []
    assert _sign_up(client, net, day).status_code == 404
    _share(client, club, net, can_edit_all=False)
    assert not any(d["open"] for s in _slots(client)["slots"] for d in s["duties"])
    assert _sign_up(client, net, day).status_code == 403
    _share(client, club, net)
    assert _sign_up(client, net, "2020-01-07").status_code == 400
    assert _sign_up(client, net, "2099-01-06").status_code == 400


def test_works_whichever_organization_they_have_open(client, club, pat, net, admin_headers):
    _share(client, club, net)
    me = client.get("/auth/me", headers=pat).json()
    client.post("/orgs/join", json={"org_name": "Other", "org_website_url": "https://o.example.org"}, headers=pat)
    other = next(o for o in client.get("/admin/organizations", headers=admin_headers).json() if o["name"] == "Other")
    client.patch(f"/admin/organizations/{other['id']}/approve", headers=admin_headers)
    assert client.patch("/auth/current-org", json={"org_id": other["id"]}, headers=pat).status_code == 200
    client.post("/nets", json={"name": "Elsewhere", "is_ares": False}, headers=pat)
    slots = _slots(client)["slots"]
    assert {s["net"] for s in slots} == {"Weekly"}
    assert _sign_up(client, net, slots[0]["date"]).status_code == 201
    assert client.get("/auth/me", headers=pat).json()["current_org_id"] == other["id"] and me


def test_only_connected_active_members(client, club, pat, net, admin_headers):
    _share(client, club, net)
    day = _slots(client)["slots"][0]["date"]
    assert _slots(client, "db:999") == {"connected": False, "slots": []}
    assert _sign_up(client, net, day, subject="db:999").status_code == 403
    me = client.get("/auth/me", headers=pat).json()["id"]
    client.patch(f"/admin/users/{me}/deactivate", headers=admin_headers)
    assert _slots(client)["connected"] is False
    assert _sign_up(client, net, day).status_code == 403
