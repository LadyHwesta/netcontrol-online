"""Storm Watch net control schedule: who may do what, and how it follows the net."""

from datetime import datetime, timedelta, timezone

import pytest

import send_reminders
from tests.helpers import auth, login, register

NOW = datetime.now(timezone.utc)


def at(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def owner(client):
    register(client)
    return auth(login(client, "W1TEST"))


@pytest.fixture
def pat(client, owner):
    """Another member, who can open the net but not edit it."""
    register(client, callsign="W2PAT", name="Pat", email="pat@example.com")
    user = next(u for u in client.get("/admin/users", headers=owner).json() if u["callsign"] == "W2PAT")
    client.patch(f"/admin/users/{user['id']}/approve", headers=owner)
    return auth(login(client, "W2PAT"))


@pytest.fixture
def net(client, owner):
    n = client.post("/nets", json={"name": "Storm Net", "storm_watch": True}, headers=owner).json()
    client.put(f"/nets/{n['id']}/shares", json={"share_with_all": True}, headers=owner)
    return n["id"]


def make(client, who, net, start=60, end=240, minutes=60):
    return client.post(f"/nets/{net}/storm-shifts", json={"starts_at": at(start), "ends_at": at(end), "minutes": minutes}, headers=who)


def listed(client, who, net):
    return client.get(f"/nets/{net}/storm-shifts", headers=who).json()


def signs(client, who, net):
    return [s["callsign"] for s in listed(client, who, net)["shifts"]]


def go_live(client, who, net, **more):
    sid = client.post(f"/nets/{net}/sessions", json=more, headers=who).json()["id"]
    return sid, client.get(f"/sessions/{sid}/tactical-positions", headers=who).json()[0]


def sign_on(client, who, position, callsign):
    return client.post(f"/tactical-positions/{position['id']}/sign-on", json={"callsign": callsign}, headers=who)


class TestSchedule:
    def test_split_into_open_shifts(self, client, owner, net):
        shifts = make(client, owner, net, 60, 210).json()
        assert [(s["callsign"], s["mine"]) for s in shifts] == [(None, False)] * 3
        assert datetime.fromisoformat(shifts[2]["ends_at"]) == NOW + timedelta(minutes=210)   # a short last one

    def test_no_overlaps(self, client, owner, net):
        make(client, owner, net)
        assert make(client, owner, net, 200, 300).status_code == 409
        assert make(client, owner, net, 240, 300).status_code == 201   # straight after is fine

    @pytest.mark.parametrize("start,end,minutes", [(60, 60, 60), (60, 120, 5), (-300, -200, 60), (0, 60 * 24 * 13, 60)])
    def test_sensible_times_only(self, client, owner, net, start, end, minutes):
        assert make(client, owner, net, start, end, minutes).status_code in (400, 422)

    def test_storm_watch_nets_only(self, client, owner):
        n = client.post("/nets", json={"name": "Plain"}, headers=owner).json()["id"]
        assert make(client, owner, n).status_code == 400

    def test_goes_with_the_net(self, client, owner, net):
        make(client, owner, net)
        assert client.delete(f"/nets/{net}", headers=owner).status_code == 204


class TestSigningUp:
    def test_anyone_who_can_open_the_net(self, client, owner, pat, net):
        shift = make(client, owner, net).json()[0]
        mine = client.post(f"/storm-shifts/{shift['id']}/sign-up", headers=pat).json()
        assert (mine["callsign"], mine["name"], mine["mine"]) == ("W2PAT", "Pat", True)
        r = client.post(f"/storm-shifts/{shift['id']}/sign-up", headers=owner)
        assert r.status_code == 409 and "W2PAT" in r.json()["detail"]

    def test_give_back_only_your_own(self, client, owner, pat, net):
        shift = make(client, owner, net).json()[0]
        client.post(f"/storm-shifts/{shift['id']}/sign-up", headers=owner)
        assert client.delete(f"/storm-shifts/{shift['id']}/sign-up", headers=pat).status_code == 403
        assert client.delete(f"/storm-shifts/{shift['id']}/sign-up", headers=owner).json()["callsign"] is None

    def test_members_cannot_change_the_schedule(self, client, owner, pat, net):
        shift = make(client, owner, net).json()[0]
        assert listed(client, pat, net)["can_manage"] is False
        change = {"starts_at": shift["starts_at"], "ends_at": shift["ends_at"], "callsign": "W2PAT"}
        assert make(client, pat, net, 300, 400).status_code == 403
        assert client.put(f"/storm-shifts/{shift['id']}", json=change, headers=pat).status_code == 403
        assert client.delete(f"/storm-shifts/{shift['id']}", headers=pat).status_code == 403

    def test_not_signed_in_or_not_shared(self, client, owner, pat, net):
        shift = make(client, owner, net).json()[0]
        client.put(f"/nets/{net}/shares", json={"share_with_all": False}, headers=owner)
        assert client.get(f"/nets/{net}/storm-shifts").status_code == 401
        assert client.post(f"/storm-shifts/{shift['id']}/sign-up", headers=pat).status_code in (403, 404)


class TestCurrentNetControl:
    def test_may_change_and_hand_off_without_edit_rights(self, client, owner, pat, net):
        make(client, owner, net)
        _, nc = go_live(client, owner, net)
        assert sign_on(client, owner, nc, "W2PAT").status_code == 201
        view = listed(client, pat, net)
        assert view["can_manage"]
        first = view["shifts"][0]
        change = {"starts_at": first["starts_at"], "ends_at": first["ends_at"], "callsign": "k6vol", "name": "Volunteer"}
        assert client.put(f"/storm-shifts/{first['id']}", json=change, headers=pat).json()["callsign"] == "K6VOL"
        assert sign_on(client, pat, nc, "K6VOL").status_code == 201
        assert listed(client, pat, net)["can_manage"] is False   # handed off
        assert sign_on(client, pat, nc, "W2PAT").status_code == 403

    def test_whoever_is_scheduled_starts_the_net(self, client, owner, pat, net):
        shift = make(client, owner, net, -10, 60).json()[0]
        client.post(f"/storm-shifts/{shift['id']}/sign-up", headers=pat)
        _, nc = go_live(client, owner, net)
        assert nc["current_callsign"] == "W2PAT"
        assert listed(client, owner, net)["shifts"][0]["signed_on_at"]
        assert client.delete(f"/storm-shifts/{shift['id']}/sign-up", headers=pat).status_code == 400

    def test_starter_fills_an_open_shift(self, client, owner, net):
        make(client, owner, net, -10, 110)
        go_live(client, owner, net)
        assert signs(client, owner, net) == ["W1TEST", None]

    def test_stand_in_replaces_the_no_show_only(self, client, owner, pat, net):
        shifts = make(client, owner, net, -30, 45, 45).json()
        client.post(f"/storm-shifts/{shifts[1]['id']}/sign-up", headers=pat)
        _, nc = go_live(client, owner, net, ncs_override_callsign="W1TEST")
        sign_on(client, owner, nc, "K6VOL")
        assert signs(client, owner, net) == ["K6VOL", "W2PAT"]   # the next operator keeps theirs

    def test_far_off_shifts_are_left_alone(self, client, owner, net):
        make(client, owner, net)
        go_live(client, owner, net)
        assert signs(client, owner, net) == [None, None, None]


class TestReminders:
    @pytest.fixture
    def sent(self, monkeypatch):
        out = []
        monkeypatch.setattr(send_reminders, "send_email", lambda to, subject, *a: out.append((to, subject)))
        return out

    async def test_once_and_only_when_due(self, client, owner, pat, db, sent):
        n = client.post("/nets", json={"name": "Storm", "storm_watch": True, "reminder_enabled": True, "reminder_minutes_before": 30}, headers=owner).json()["id"]
        client.put(f"/nets/{n}/shares", json={"share_with_all": True}, headers=owner)
        shifts = make(client, owner, n, 60, 240).json()
        client.post(f"/storm-shifts/{shifts[0]['id']}/sign-up", headers=pat)
        await send_reminders.send_due_reminders(db, NOW)
        assert sent == []
        for minutes in (35, 40):
            await send_reminders.send_due_reminders(db, NOW + timedelta(minutes=minutes))
        assert [to for to, _ in sent] == ["pat@example.com"] and "25 min" in sent[0][1]
