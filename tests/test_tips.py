"""Field tips on the account, and how early a net shows shift changes."""


def test_nobody_has_been_asked_until_they_answer(client, user_headers):
    assert client.get("/auth/me", headers=user_headers).json()["tips"] is None
    for on in (True, False):
        assert client.patch("/auth/tips", json={"tips": on}, headers=user_headers).json()["tips"] is on
        assert client.get("/auth/me", headers=user_headers).json()["tips"] is on
    assert client.patch("/auth/tips", json={"tips": None}, headers=user_headers).status_code == 422
    assert client.patch("/auth/tips", json={"tips": True}).status_code in (401, 403)


def test_shift_changes_show_ten_minutes_ahead_unless_changed(client, admin_headers):
    net = client.post("/nets", json={"name": "Shifts"}, headers=admin_headers).json()
    assert net["handoff_minutes"] == 10
    for minutes in (0, 25):
        changed = client.put(f"/nets/{net['id']}", json={"name": "Shifts", "handoff_minutes": minutes}, headers=admin_headers)
        assert changed.json()["handoff_minutes"] == minutes
    for minutes in (-1, 121):
        assert client.put(f"/nets/{net['id']}", json={"name": "Shifts", "handoff_minutes": minutes}, headers=admin_headers).status_code == 422
