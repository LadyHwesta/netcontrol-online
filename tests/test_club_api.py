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
        for path, body in (("slots", {}), ("signups", {"schedule_id": 1, "date": "2030-01-01", "role": "net_control"}), ("signups/cancel", {"signup_id": 1}),
                           ("reports", {}), ("reports/details", {"ids": [1]})):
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


def _reports(client, ids=None):
    body = {} if ids is None else {"ids": ids}
    resp = client.post("/club/the-club/reports" + ("" if ids is None else "/details"), json=body, headers=KEY)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run(client, headers, net_id, *callsigns, end=True, **kw):
    s = client.post(f"/nets/{net_id}/sessions", json=kw, headers=headers).json()
    for callsign in callsigns:
        resp = client.post(f"/sessions/{s['id']}/checkins", json={"callsign": callsign, "name": "Ann", "comments": "mobile", "has_traffic": callsign == "W7PAT"}, headers=headers)
        assert resp.status_code == 201, resp.text
    if end:
        assert client.patch(f"/sessions/{s['id']}/end", headers=headers).status_code == 200
    return s["id"]


def test_report_once_ended(client, club, net):
    _share(client, club, net, can_edit_all=False)
    sid = _run(client, club[1], net[0], "W7PAT", "K7ABC", end=False, name="Holiday edition")
    assert _reports(client) == [] and _reports(client, [sid]) == []
    client.patch(f"/sessions/{sid}/end", headers=club[1])
    assert [r["id"] for r in _reports(client)] == [sid]
    report, = _reports(client, [sid])
    assert (report["net"], report["title"], report["is_activation"]) == ("Weekly", "Holiday edition", False)
    assert report["ncs_callsign"] and report["ended_at"] and report["timezone"] == "America/Los_Angeles"
    assert [(c["callsign"], c["name"], c["comments"], c["has_traffic"], c["is_first"]) for c in report["checkins"]] == [
        ("W7PAT", "Ann", "mobile", True, True), ("K7ABC", "Ann", "mobile", False, True)]


def test_report_only_for_nets_shared_with_everyone_here(client, club, pat, net, admin_headers):
    sid = _run(client, club[1], net[0], "W7PAT")
    assert _reports(client) == [] and _reports(client, [sid]) == []
    _share(client, club, net)
    assert len(_reports(client)) == 1
    other = client.post("/nets", json={"name": "Elsewhere", "is_ares": False}, headers=admin_headers).json()["id"]
    client.put(f"/nets/{other}/shares", json={"share_with_all": True, "can_edit_all": True, "user_ids": []}, headers=admin_headers)
    theirs = _run(client, admin_headers, other, "W1AW")
    assert [r["id"] for r in _reports(client)] == [sid] and _reports(client, [theirs]) == []


def test_report_of_a_net_logged_afterwards(client, club, net):
    _share(client, club, net)
    sid = _run(client, club[1], net[0], "W7PAT", end=False, is_offline=True, occurred_at="2026-12-01T03:30:00Z")
    assert _reports(client) == []
    client.patch(f"/sessions/{sid}/end", headers=club[1])
    report, = _reports(client, [sid])
    assert report["ended_at"] is None and len(report["checkins"]) == 1


def test_activation_report_leaves_out_what_was_said(client, club):
    ares = client.post("/nets", json={"name": "ARES", "is_ares": True}, headers=club[1]).json()["id"]
    _share(client, club, (ares,))
    sid = _run(client, club[1], ares, "W7PAT", is_activation=True)
    report, = _reports(client, [sid])
    assert report["is_activation"] and "W7PAT" in [c["callsign"] for c in report["checkins"]]
    assert not any(c["comments"] for c in report["checkins"])


def test_report_request_size_is_limited(client, club):
    assert client.post("/club/the-club/reports/details", json={"ids": list(range(51))}, headers=KEY).status_code == 422


def test_which_nets_are_reported_is_configurable(client, club, net):
    """The organization's setting, then the net's own."""
    sid = _run(client, club[1], net[0], "W7PAT")      # not shared with anyone
    seen = lambda: [r["id"] for r in _reports(client)]

    def org(value):
        resp = client.put(f"/orgs/{club[0]}/odoo", json={"url": "https://club.example.org", "report_nets": value}, headers=club[1])
        assert resp.status_code == 200 and resp.json()["report_nets"] == (value or resp.json()["report_nets"])

    def own(value):
        body = {"name": "Weekly", "is_ares": False}
        if value:
            body["odoo_reports"] = value
        return client.put(f"/nets/{net[0]}", json=body, headers=club[1]).json()["odoo_reports"]

    assert seen() == []
    org("all")
    assert seen() == [sid]
    assert own("never") == "never" and seen() == []
    assert own(None) == "never"             # a page from before this setting
    org("chosen")
    assert own("default") == "default" and seen() == []
    _share(client, club, net)
    assert seen() == []
    assert own("always") == "always" and seen() == [sid]
    own("default")
    org("shared")
    assert seen() == [sid]
    org(None)
    assert client.get(f"/orgs/{club[0]}/odoo", headers=club[1]).json()["report_nets"] == "shared"
    assert client.put(f"/nets/{net[0]}", json={"name": "W", "is_ares": False, "odoo_reports": "x"}, headers=club[1]).status_code == 422
