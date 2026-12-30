"""A net's repeating message, and the timer kept on its session."""

import pytest

from tests.helpers import auth, login, register


@pytest.fixture
def owner(client):
    register(client)
    return auth(login(client, "W1TEST"))


def make(client, headers, **net):
    net = client.post("/nets", json={"name": "Net", "repeat_message": "Call now", "repeat_minutes": 15, **net}, headers=headers).json()
    return net, client.post(f"/nets/{net['id']}/sessions", json={}, headers=headers).json()["id"]


def sent(client, headers, sid, **body):
    return client.post(f"/sessions/{sid}/repeat-message", json=body, headers=headers)


class TestSettings:
    def test_off_unless_set(self, client, owner):
        net = client.post("/nets", json={"name": "Net", "repeat_minutes": 5}, headers=owner).json()
        assert (net["repeat_message"], net["repeat_minutes"]) == (None, None)

    def test_saved_changed_and_removed(self, client, owner):
        net, _ = make(client, owner)
        assert (net["repeat_message"], net["repeat_minutes"]) == ("Call now", 15)
        put = lambda **d: client.put(f"/nets/{net['id']}", json={"name": "Net", **d}, headers=owner).json()  # noqa: E731
        assert put(repeat_message=" Hello ")["repeat_minutes"] == 10
        assert put(repeat_message="  ", repeat_minutes=20)["repeat_minutes"] is None

    @pytest.mark.parametrize("minutes", [0, 241])
    def test_sensible_times_only(self, client, owner, minutes):
        assert client.post("/nets", json={"name": "Net", "repeat_message": "x", "repeat_minutes": minutes}, headers=owner).status_code == 422


class TestTimer:
    def test_counts_from_the_start_until_read(self, client, owner):
        _, sid = make(client, owner)
        now = client.get(f"/sessions/{sid}/repeat-message", headers=owner).json()
        assert now["count"] == 0 and now["seconds_ago"] < 5

    def test_reading_it_starts_again_and_is_logged(self, client, owner):
        _, sid = make(client, owner)
        assert sent(client, owner, sid).json()["count"] == 1
        assert client.get(f"/sessions/{sid}/repeat-message", headers=owner).json()["count"] == 1
        assert "1 time, last at" in client.get(f"/sessions/{sid}/ics205", headers=owner).text

    def test_the_same_reading_sent_twice_counts_once(self, client, owner):
        _, sid = make(client, owner)
        sent(client, owner, sid)
        assert sent(client, owner, sid).json()["count"] == 1

    def test_late_from_a_lost_connection_is_not_before_the_net(self, client, owner):
        _, sid = make(client, owner)
        now = sent(client, owner, sid, seconds_ago=3600).json()
        assert now["count"] == 1 and now["seconds_ago"] < 5

    def test_not_after_the_net(self, client, owner):
        _, sid = make(client, owner)
        client.patch(f"/sessions/{sid}/end", headers=owner)
        assert sent(client, owner, sid).status_code == 400

    def test_only_who_can_open_the_net(self, client, owner):
        _, sid = make(client, owner)
        assert client.get(f"/sessions/{sid}/repeat-message").status_code == 401
        assert sent(client, {}, sid).status_code == 401
