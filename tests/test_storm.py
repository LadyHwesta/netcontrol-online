"""Storm Watch nets: taking reports, and what the public can and can't see."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update

from database import SessionLocal
from helpers import auth, login, register
from models import NetSession

REPORT = {
    "callsign": "w6abc", "name": "Pat Private", "trained": True, "kind": "wind", "detail": "gust", "amount": 58, "measured": True,
    "description": "Large branches down", "place": "Forestville", "exact_location": "123 Secret Lane", "lat": 38.47361, "lon": -122.89014,
    "notes": "call back at 555-0100", "urgent": True,
}


@pytest.fixture
def owner(client):
    register(client)
    return auth(login(client, "W1TEST"))


def make_net(client, headers, **more):
    r = client.post("/nets", json={"name": "Storm Net", "storm_watch": True, **more}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def start(client, headers, net, **more):
    return client.post(f"/nets/{net['id']}/sessions", json=more, headers=headers).json()["id"]


def add(client, headers, sid, **more):
    r = client.post(f"/sessions/{sid}/storm-reports", json={**REPORT, **more}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def status(client, headers, report, **change):
    return client.patch(f"/storm-reports/{report['id']}/status", json=change, headers=headers)


def public(client, org="default"):
    return client.get("/public/storm-reports", params={"org": org}).json()


class TestNetSettings:
    def test_start_private(self, client, owner):
        net = client.post("/nets", json={"name": "Plain"}, headers=owner).json()
        assert [net[k] for k in ("storm_watch", "storm_auto_publish", "storm_show_callsign", "storm_exact_location", "storm_public_hours")] == [False, False, False, False, 24]

    def test_saved_on_either_net_type(self, client, owner):
        net = make_net(client, owner, net_type="gmrs")
        assert net["storm_watch"]
        r = client.put(f"/nets/{net['id']}", json={"name": "x", "net_type": "gmrs", "storm_watch": True, "storm_auto_publish": True, "storm_public_hours": 3}, headers=owner).json()
        assert (r["storm_auto_publish"], r["storm_public_hours"]) == (True, 3)

    @pytest.mark.parametrize("hours", [-1, 169])
    def test_hours_have_limits(self, client, owner, hours):
        assert client.post("/nets", json={"name": "x", "storm_public_hours": hours}, headers=owner).status_code == 422


class TestTakingReports:
    def test_saved_for_net_control(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid)
        assert r["callsign"] == "W6ABC" and r["published_at"] is None
        assert client.get(f"/sessions/{sid}/storm-reports", headers=owner).json() == [r]

    @pytest.mark.parametrize("bad", [
        {"callsign": "  "}, {"place": ""}, {"kind": "ufo"}, {"kind": "hail", "detail": "gust"}, {"amount": -3}, {"amount": 5000},
        {"lat": None}, {"lat": 95}, {"kind": "hail", "detail": None, "amount": 40}, {"description": "x" * 501},
    ])
    def test_refuses_what_makes_no_sense(self, client, owner, bad):
        sid = start(client, owner, make_net(client, owner))
        assert client.post(f"/sessions/{sid}/storm-reports", json={**REPORT, **bad}, headers=owner).status_code == 422

    def test_time_seen(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        earlier = datetime.now(timezone.utc) - timedelta(minutes=40)
        assert datetime.fromisoformat(add(client, owner, sid, observed_at=earlier.isoformat())["observed_at"]) == earlier
        later = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        assert client.post(f"/sessions/{sid}/storm-reports", json={**REPORT, "observed_at": later}, headers=owner).status_code == 400

    def test_amount_only_where_it_means_something(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid, kind="damage", detail="trees")
        assert r["amount"] is None and r["measured"] is False

    def test_sent_twice_is_saved_once(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        assert add(client, owner, sid, client_ref="abc")["id"] == add(client, owner, sid, client_ref="abc")["id"]
        assert add(client, owner, sid)["id"] != add(client, owner, sid)["id"]

    def test_not_on_other_nets_or_after_the_end(self, client, owner):
        plain = start(client, owner, make_net(client, owner, storm_watch=False))
        assert client.post(f"/sessions/{plain}/storm-reports", json=REPORT, headers=owner).status_code == 400
        sid = start(client, owner, make_net(client, owner))
        client.patch(f"/sessions/{sid}/end", json={}, headers=owner)
        assert client.post(f"/sessions/{sid}/storm-reports", json=REPORT, headers=owner).status_code == 400

    def test_net_logged_afterwards(self, client, owner):
        when = datetime(2026, 1, 5, 20, 0, tzinfo=timezone.utc)
        sid = start(client, owner, make_net(client, owner), is_offline=True, occurred_at=when.isoformat())
        r = add(client, owner, sid, publish=True)
        assert datetime.fromisoformat(r["observed_at"]) == when
        assert public(client)["reports"] == []   # long over

    def test_only_people_on_the_net(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid)
        register(client, "W2OTH", "Other", "other@example.com")
        for u in client.get("/admin/users", headers=owner).json():
            if u["callsign"] == "W2OTH":
                client.patch(f"/admin/users/{u['id']}/approve", headers=owner)
        other = auth(login(client, "W2OTH"))
        for method, url, body in (("get", f"/sessions/{sid}/storm-reports", None), ("post", f"/sessions/{sid}/storm-reports", REPORT), ("put", f"/storm-reports/{r['id']}", REPORT),
                                  ("patch", f"/storm-reports/{r['id']}/status", {"published": True}), ("get", f"/sessions/{sid}/storm-reports/export", None)):
            for headers, codes in ((other, (403, 404)), ({}, (401,))):
                assert client.request(method, url, json=body, headers=headers).status_code in codes, (method, url)
        assert public(client)["reports"] == []

    def test_goes_with_its_session(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid, publish=True)
        assert client.delete(f"/sessions/{sid}", headers=owner).status_code == 204
        assert status(client, owner, r, published=True).status_code == 404
        assert public(client)["reports"] == []


class TestPublic:
    def test_nothing_until_published(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid)
        assert public(client)["reports"] == []
        assert [n["net_name"] for n in public(client)["live_nets"]] == ["Storm Net"]
        assert status(client, owner, r, published=True).status_code == 200
        assert [p["id"] for p in public(client)["reports"]] == [r["id"]]
        status(client, owner, r, published=False)
        assert public(client)["reports"] == []

    def test_private_things_stay_private(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        add(client, owner, sid, publish=True)
        answer = client.get("/public/storm-reports?org=default").text
        for private in ("W6ABC", "Pat Private", "Secret", "555-0100", "38.4736", "122.8901", "w1test", "W1TEST"):
            assert private not in answer
        p = json.loads(answer)["reports"][0]
        assert p["trained"] and p["place"] == "Forestville" and p["approximate"]
        assert 0 < abs(p["lat"] - REPORT["lat"]) <= 0.0101 and 0 < abs(p["lon"] - REPORT["lon"]) <= 0.0101

    def test_rough_point_is_always_the_same_one(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        for d in (0, 0.0005, 0.001):
            add(client, owner, sid, publish=True, lat=38.4705 + d, lon=-122.8905 - d)
        assert len({(p["lat"], p["lon"]) for p in public(client)["reports"]}) == 1

    def test_settings_open_it_up(self, client, owner):
        sid = start(client, owner, make_net(client, owner, storm_show_callsign=True, storm_exact_location=True, storm_auto_publish=True))
        add(client, owner, sid)
        p = public(client)["reports"][0]
        assert (p["callsign"], p["exact_location"], p["lat"], p["approximate"]) == ("W6ABC", "123 Secret Lane", REPORT["lat"], False)
        text = json.dumps(p)
        assert "Pat Private" not in text and "555-0100" not in text   # never public

    def test_correction_shows(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid, publish=True)
        assert not public(client)["reports"][0]["corrected"]
        assert client.put(f"/storm-reports/{r['id']}", json={**REPORT, "amount": 45}, headers=owner).json()["observed_at"] == r["observed_at"]
        p = public(client)["reports"][0]
        assert p["amount"] == 45 and p["corrected"]

    def test_withdrawn_is_gone_and_does_not_come_back_by_itself(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        r = add(client, owner, sid, publish=True)
        status(client, owner, r, withdrawn=True)
        assert public(client)["reports"] == []
        assert status(client, owner, r, published=True).status_code == 400
        status(client, owner, r, withdrawn=False)
        assert public(client)["reports"] == []

    async def test_after_the_net_ends(self, client, owner):
        sid = start(client, owner, make_net(client, owner, storm_public_hours=2))
        r = add(client, owner, sid, publish=True)
        client.patch(f"/sessions/{sid}/end", json={}, headers=owner)
        assert len(public(client)["reports"]) == 1 and public(client)["live_nets"] == []
        assert status(client, owner, r, passed_to_nws=True).json()["nws_at"]   # still works
        async with SessionLocal() as db:
            await db.execute(update(NetSession).values(ended_at=datetime.now(timezone.utc) - timedelta(hours=2, minutes=1)))
            await db.commit()
        assert public(client)["reports"] == []
        assert len(client.get(f"/sessions/{sid}/storm-reports", headers=owner).json()) == 1

    def test_turning_storm_watch_off_hides_them(self, client, owner):
        net = make_net(client, owner)
        add(client, owner, start(client, owner, net), publish=True)
        client.put(f"/nets/{net['id']}", json={"name": "x"}, headers=owner)
        assert public(client)["reports"] == [] and public(client)["live_nets"] == []

    def test_only_that_organization(self, client, owner):
        add(client, owner, start(client, owner, make_net(client, owner)), publish=True)
        assert client.get("/public/storm-reports?org=someone-else").status_code == 404

    def test_page_and_picker(self, client, owner):
        make_net(client, owner)
        assert client.get("/public/storm-organizations").json() == []   # not in the public directory
        make_net(client, owner, public_listed=True)
        assert [o["slug"] for o in client.get("/public/storm-organizations").json()] == ["default"]
        assert client.get("/storm-reports").status_code == 200
        name = public(client)["org_name"]
        for page, title in (("storm-reports", "Storm Reports"), ("incident-map", "Incidents")):
            text = client.get(f"/{page}/default").text
            assert f'<title id="seo-title">{title} — {name}</title>' in text
            assert f'property="og:title" content="{title} — {name}"' in text
            assert f'href="http://testserver/{page}/default"' in text


class TestRecords:
    def test_net_log_and_csv(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        add(client, owner, sid, notes="=1+1", description="<script>alert(1)</script>")
        log = client.get(f"/sessions/{sid}/ics205", headers=owner).text
        assert "Storm Reports (1)" in log and "Wind, Gust, 58 mph (measured)" in log and "123 Secret Lane" in log and "<script>alert" not in log
        csv = client.get(f"/sessions/{sid}/storm-reports/export", headers=owner).text
        assert "W6ABC" in csv and "'=1+1" in csv and ",-122.89014," in csv


class TestCleared:
    def test_stays_public_marked_cleared(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)), publish=True)
        assert public(client)["reports"][0]["cleared_at"] is None
        out = status(client, owner, r, cleared=True, cleared_by=" w6abc ", cleared_note=" Road is open ").json()
        assert out["cleared_at"] and (out["cleared_by"], out["cleared_note"]) == ("W6ABC", "Road is open")
        shown = public(client)["reports"][0]
        assert shown["cleared_at"] and shown["cleared_note"] == "Road is open"
        assert "W6ABC" not in str(shown)

    def test_undo_forgets_who_and_what(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)))
        status(client, owner, r, cleared=True, cleared_by="W6ABC", cleared_note="x")
        out = status(client, owner, r, cleared=False).json()
        assert (out["cleared_at"], out["cleared_by"], out["cleared_note"]) == (None, None, None)

    def test_other_changes_leave_it_alone(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)))
        status(client, owner, r, cleared=True, cleared_note="Over")
        assert status(client, owner, r, published=True).json()["cleared_note"] == "Over"

    def test_not_a_withdrawn_one(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)))
        status(client, owner, r, withdrawn=True)
        assert status(client, owner, r, cleared=True).status_code == 400

    def test_in_the_log_and_the_csv(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        status(client, owner, add(client, owner, sid), cleared=True, cleared_by="W6ABC", cleared_note="<b>Open</b>")
        page = client.get(f"/sessions/{sid}/ics205", headers=owner).text
        assert "by W6ABC: &lt;b&gt;Open&lt;/b&gt;" in page and "<b>Open" not in page
        assert "W6ABC,<b>Open</b>" in client.get(f"/sessions/{sid}/storm-reports/export", headers=owner).text


class TestNetControlShifts:
    def positions(self, client, owner, sid):
        return client.get(f"/sessions/{sid}/tactical-positions", headers=owner)

    def test_whoever_starts_is_signed_on_and_can_hand_off(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        nc, = self.positions(client, owner, sid).json()
        assert nc["is_net_control"] and nc["current_callsign"] == "W1TEST"
        assert client.post(f"/tactical-positions/{nc['id']}/sign-on", json={"callsign": "W6ABC", "name": "Pat"}, headers=owner).status_code == 201
        assert self.positions(client, owner, sid).json()[0]["current_callsign"] == "W6ABC"
        assert len(client.get(f"/tactical-positions/{nc['id']}/shifts", headers=owner).json()) == 2
        assert "<td>NET CONTROL</td>" in client.get(f"/sessions/{sid}/ics205", headers=owner).text

    def test_other_positions_still_need_an_activation(self, client, owner):
        sid = start(client, owner, make_net(client, owner))
        assert client.post(f"/sessions/{sid}/tactical-positions", json={"tactical_callsign": "SHELTER 1"}, headers=owner).status_code == 400

    def test_not_on_other_nets(self, client, owner):
        sid = start(client, owner, make_net(client, owner, storm_watch=False))
        assert self.positions(client, owner, sid).status_code == 400
        assert client.get(f"/sessions/{sid}/checkins", headers=owner).json() == []

    def test_turned_on_while_on_the_air(self, client, owner):
        net = make_net(client, owner, storm_watch=False)
        sid = start(client, owner, net)
        for _ in range(2):   # saving again doesn't make a second one
            client.put(f"/nets/{net['id']}", json={"name": "Storm Net", "storm_watch": True}, headers=owner)
            client.put(f"/nets/{net['id']}", json={"name": "Storm Net", "storm_watch": False}, headers=owner)
        client.put(f"/nets/{net['id']}", json={"name": "Storm Net", "storm_watch": True}, headers=owner)
        assert [p["current_callsign"] for p in self.positions(client, owner, sid).json()] == ["W1TEST"]

    def test_not_for_a_net_logged_afterwards(self, client, owner):
        sid = start(client, owner, make_net(client, owner), is_offline=True, occurred_at="2026-01-01T03:00:00Z")
        assert self.positions(client, owner, sid).json() == []

    def test_an_activation_has_one_net_control(self, client, owner):
        sid = start(client, owner, make_net(client, owner, is_ares=True), is_activation=True)
        assert len(self.positions(client, owner, sid).json()) == 1


class TestWeatherServiceText:
    def text(self, client, headers, report, tz="America/Los_Angeles"):
        r = client.get(f"/storm-reports/{report['id']}/weather-service", params={"tz": tz}, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    def test_everything_but_the_notes(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)), notes="SECRET NOTE", exact_location="123 Example Rd",
                observed_at="2026-01-02T03:04:00Z", lat=38.5, lon=-122.9)
        out = self.text(client, owner, r)
        assert out["text"].startswith("NEW STORM REPORT") and "SECRET" not in out["text"]
        assert "Jan 1, 2026, 7:04 PM PST (03:04 UTC)" in out["text"]
        assert "123 Example Rd" in out["text"] and "38.5000, -122.9000" in out["text"]
        assert out["url"].startswith("https://public-partnerservices.nws.noaa.gov/")

    def test_says_when_its_an_update_or_over(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)))
        first = status(client, owner, r, passed_to_nws=True).json()["nws_at"]
        assert status(client, owner, r, passed_to_nws=True).json()["nws_at"] == first
        client.put(f"/storm-reports/{r['id']}", json={**REPORT, "description": "Worse now"}, headers=owner)
        assert self.text(client, owner, r)["text"].startswith("UPDATE")
        assert status(client, owner, r, passed_to_nws=True).json()["nws_at"] > first
        status(client, owner, r, cleared=True, cleared_note="Road open")
        assert "Road open" in self.text(client, owner, r)["text"] and self.text(client, owner, r)["text"].startswith("CLEARED")

    def test_the_groups_own_address(self, client, owner):
        net = make_net(client, owner, storm_report_url=" https://example.org/report ")
        assert self.text(client, owner, add(client, owner, start(client, owner, net)))["url"] == "https://example.org/report"
        assert client.post("/nets", json={"name": "x", "storm_report_url": "javascript:alert(1)"}, headers=owner).status_code == 422

    def test_unknown_time_zone_and_strangers(self, client, owner):
        r = add(client, owner, start(client, owner, make_net(client, owner)))
        assert "UTC" in self.text(client, owner, r, tz="../nonsense")["text"]
        assert client.get(f"/storm-reports/{r['id']}/weather-service").status_code == 401


def test_power_out(client, owner):
    net = make_net(client, owner)
    sid = start(client, owner, net)
    r = add(client, owner, sid, kind="power_out", detail="neighborhood", amount=None, measured=False)
    assert (r["kind"], r["detail"], r["amount"]) == ("power_out", "neighborhood", None)
    assert "What: Power out, Neighborhood" in client.get(f"/storm-reports/{r['id']}/weather-service", headers=owner).json()["text"]
