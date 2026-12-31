"""
Running a net on paper: printing a roster and scanning it back.
"""

from datetime import datetime, timedelta, timezone

import cv2
import numpy as np
import pytest

import paper_sheet
from database import SessionLocal
from models import PaperRoster

PX = 10   # pixels per mm in the pictures these tests make


def picture(code, page, stations, blank_rows, ticks=(), writing=(), tilt=0, marks=4, streaks=False):
    """A photo of a filled-in page, drawn from the same measurements as the
    SVG. ticks: (line, "in" | "traffic"); writing: (line, x, text)."""
    import segno
    S = paper_sheet
    img = np.full((S.HEIGHT * PX, S.WIDTH * PX), 255, np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    for n, (x, y) in list(enumerate(S.MARK_AT))[:marks]:
        img[y * PX:(y + S.MARK) * PX, x * PX:(x + S.MARK) * PX] = cv2.aruco.generateImageMarker(dictionary, n, S.MARK * PX)
    qr = np.pad(np.array([[0 if d else 255 for d in row] for row in segno.make(f"NC1:{code}:{page}", error="m", micro=False).matrix], np.uint8), 2, constant_values=255)
    size = S.QR_SIZE * PX
    img[:size, S.QR_AT[0] * PX:S.QR_AT[0] * PX + size] = cv2.resize(qr, (size, size), interpolation=cv2.INTER_NEAREST)
    for i, (kind, _) in enumerate(S.layout(len(stations), blank_rows)[page - 1]):
        y = S.TOP + i * S.ROW
        cv2.rectangle(img, (1, y * PX), (S.WIDTH * PX - 2, (y + S.ROW) * PX), 120, 2)
        if kind in ("station", "blank"):
            for x in (S.IN_X, S.TRAFFIC_X):
                cv2.rectangle(img, (int(x * PX), int((y + 1.5) * PX)), (int((x + S.BOX) * PX), int((y + 6.5) * PX)), 0, 4)
    if streaks:      # a clogged nozzle: thin white lines across everything printed
        for y in range(3, img.shape[0], 14):
            img[y:y + 3] = 255
    for line, which in ticks:
        x, y = (S.IN_X if which == "in" else S.TRAFFIC_X), S.TOP + line * S.ROW + 1.5
        cv2.polylines(img, [np.int32([((x + 1) * PX, (y + 2.5) * PX), ((x + 2) * PX, (y + 4) * PX), ((x + 5.5) * PX, (y - .5) * PX)])], False, 40, 5)
    for line, x, words in writing:
        cv2.putText(img, words, (x * PX, (S.TOP + line * S.ROW + 6) * PX), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 40, 4, cv2.LINE_AA)
    img = cv2.copyMakeBorder(img, 100, 100, 100, 100, cv2.BORDER_CONSTANT, value=235)
    if tilt:
        h, w = img.shape
        turn = cv2.getRotationMatrix2D((w / 2, h / 2), tilt, .85)
        img = cv2.warpAffine(img, turn, (w, h), borderValue=90)
    return cv2.imencode(".png", img)[1].tobytes()


@pytest.fixture
def regulars(client, admin_headers, net):
    """Two finished nets with W1AW and K7ABC at both, N0ONE at one."""
    for calls in (("W1AW", "K7ABC", "N0ONE"), ("W1AW", "K7ABC")):
        s = client.post(f"/nets/{net['id']}/sessions", json={}, headers=admin_headers).json()
        for c in calls:
            assert client.post(f"/sessions/{s['id']}/checkins", json={"callsign": c, "name": f"{c} Name"}, headers=admin_headers).status_code == 201
        client.patch(f"/sessions/{s['id']}/end", headers=admin_headers)
    client.put(f"/nets/{net['id']}/stations/K7ABC/remark", json={"preferred_name": "Katy"}, headers=admin_headers)
    return net


def print_roster(client, headers, net_id, **options):
    resp = client.post(f"/nets/{net_id}/paper-rosters", json=options, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def scan(client, headers, session_id, *images):
    return client.post(f"/sessions/{session_id}/paper-scan", headers=headers,
                       files=[("files", (f"page{i}.png", image, "image/png")) for i, image in enumerate(images, 1)])


@pytest.fixture
def printed(client, admin_headers, regulars):
    """A printed roster and a new session to scan it into."""
    roster = print_roster(client, admin_headers, regulars["id"])
    session = client.post(f"/nets/{regulars['id']}/sessions", json={}, headers=admin_headers).json()
    return roster["code"], session["id"]


STATIONS = [{}, {}]   # K7ABC then W1AW: suffix order


class TestPrint:
    def test_roster_lists_qualifying_stations_with_preferred_names(self, client, admin_headers, regulars):
        roster = print_roster(client, admin_headers, regulars["id"], when="Tuesday <b>")
        page = roster["pages"][0]
        assert roster["station_count"] == 2 and len(roster["pages"]) == 1
        assert "K7ABC" in page and "Katy" in page and "K7ABC Name" not in page and "W1AW Name" in page
        assert "N0ONE" not in page
        assert "Tuesday &lt;b&gt;" in page
        assert print_roster(client, admin_headers, regulars["id"], min_checkins=1)["station_count"] == 3

    def test_more_lines_take_more_pages(self, client, admin_headers, net):
        assert len(print_roster(client, admin_headers, net["id"], blank_rows=60)["pages"]) == 3

    def test_layout_keeps_every_station_and_enough_blank_lines(self):
        for stations in range(0, 60):
            for blank in (0, 12, 30):
                pages = paper_sheet.layout(stations, blank)
                lines = [line for page in pages for line in page]
                assert all(len(page) == paper_sheet.ROWS for page in pages)
                assert [n for kind, n in lines if kind == "station"] == list(range(stations))
                assert sum(kind == "blank" for kind, _ in lines) >= blank
                assert not any(page[-1][0] == "heading" and blank for page in pages)

    def test_corner_marks_match_opencv(self):
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        for n, bits in enumerate(paper_sheet.MARK_BITS):
            expected = (cv2.aruco.generateImageMarker(dictionary, n, 6)[1:5, 1:5] > 0).astype(int)
            assert [[int(b) for b in row] for row in bits] == expected.tolist()

    def test_dates_come_with_who_signed_up(self, client, admin_headers, net):
        assert client.get(f"/nets/{net['id']}/paper-dates", headers=admin_headers).json()[0]["starts_at"] is None
        client.post(f"/nets/{net['id']}/schedules", json={"day_of_week": 1, "start_time": "19:30", "timezone": "America/Los_Angeles"}, headers=admin_headers)
        dates = client.get(f"/nets/{net['id']}/paper-dates", headers=admin_headers).json()
        assert len(dates) == 5 and dates[0]["timezone"] == "America/Los_Angeles"
        assert all(datetime.fromisoformat(d["starts_at"]).strftime("%H:%M %w") == "19:30 2" for d in dates)
        assert dates[0]["duty"]["ncs_callsign"] is None
        schedule = client.get(f"/nets/{net['id']}/schedules", headers=admin_headers).json()[0]
        resp = client.post(f"/nets/{net['id']}/signups", json={
            "schedule_id": schedule["id"], "slot_date": dates[1]["starts_at"][:10], "role": "net_control", "callsign": "W1AW", "name": "Hiram"}, headers=admin_headers)
        assert resp.status_code == 201, resp.text
        dates = client.get(f"/nets/{net['id']}/paper-dates", headers=admin_headers).json()
        assert dates[1]["duty"]["ncs_callsign"] == "W1AW" and dates[0]["duty"]["next_ncs_callsign"] == "W1AW"

    def test_needs_edit_access(self, client, admin_headers, user_headers, net):
        assert client.post(f"/nets/{net['id']}/paper-rosters", json={}, headers=user_headers).status_code in (403, 404)
        assert client.get(f"/nets/{net['id']}/paper-dates", headers=user_headers).status_code in (403, 404)


class TestScan:
    # Lines: 0 K7ABC, 1 W1AW, 2 the heading, 3 onwards empty.
    def test_ticks_and_writing_are_found(self, client, admin_headers, printed):
        code, sid = printed
        for tilt in (0, 4, 180):
            image = picture(code, 1, STATIONS, 12, ticks=[(0, "in"), (0, "traffic"), (4, "traffic")], writing=[(4, 31, "W7NEW"), (4, 65, "TIESA"), (1, 125, "WEAK")], tilt=tilt)
            resp = scan(client, admin_headers, sid, image)
            assert resp.status_code == 200, resp.text
            data = resp.json()
            k7abc, w1aw, written = data["lines"]
            assert (k7abc["callsign"], k7abc["name"], k7abc["checked_in"], k7abc["has_traffic"]) == ("K7ABC", "Katy", True, True)
            assert (w1aw["callsign"], w1aw["checked_in"], w1aw["has_traffic"]) == ("W1AW", False, False)
            assert w1aw["notes_picture"].startswith("data:image/jpeg") and k7abc["notes_picture"] is None
            assert written["kind"] == "written" and written["checked_in"] and written["has_traffic"] and written["callsign"] == "W7NEW" and written["name"] == "Tiesa"
            assert w1aw["notes"] == "WEAK"
            assert written["picture"].startswith("data:image/jpeg")
            assert not any(line["unsure"] for line in data["lines"])
            assert data["missing_pages"] == [] and data["problems"] == []
        # Reading it saved nothing.
        assert client.get(f"/sessions/{sid}/checkins", headers=admin_headers).json() == []

    def test_a_guest_the_net_knows_gets_the_name_on_file(self, client, admin_headers, printed):
        code, sid = printed
        image = picture(code, 1, STATIONS, 12, writing=[(4, 31, "N0ONE"), (4, 65, "SOMEBODY")])
        guest = scan(client, admin_headers, sid, image).json()["lines"][-1]
        assert (guest["callsign"], guest["callsign_sure"], guest["name"], guest["name_on_file"]) == ("N0ONE", True, "N0ONE Name", True)
        client.post(f"/sessions/{sid}/checkins", json={"callsign": "N0ONE"}, headers=admin_headers)
        assert scan(client, admin_headers, sid, image).json()["lines"][-1]["already_in"]

    def test_still_works_when_handwriting_cannot_be_read(self, client, admin_headers, printed, monkeypatch):
        monkeypatch.setattr("handwriting.MODEL", "/nowhere")
        code, sid = printed
        guest = scan(client, admin_headers, sid, picture(code, 1, STATIONS, 12, writing=[(4, 31, "W7NEW")])).json()["lines"][-1]
        assert guest["callsign"] is None and guest["picture"] and guest["checked_in"]

    def test_call_sign_shapes(self):
        from handwriting import _fits
        for call in ("W1AW", "KF7KOL", "K7A", "VE3ABC", "2E0ABC", "9A1AA", "W7PAT/M", "AA1A/QRP"):
            assert _fits(call, False, True), call
        for call in ("W1", "1AW", "WRAB123", "KF7KOLX"):
            assert not _fits(call, False, True), call
        assert _fits("WRAB123", True, True) and _fits("KAE1234", True, True)

    def test_three_corners_are_enough_but_two_are_not(self, client, admin_headers, printed):
        code, sid = printed
        assert scan(client, admin_headers, sid, picture(code, 1, STATIONS, 12, marks=3)).status_code == 200
        resp = scan(client, admin_headers, sid, picture(code, 1, STATIONS, 12, marks=2))
        assert resp.status_code == 400 and "corner squares" in resp.json()["detail"]

    def test_streaky_printing_is_read(self, client, admin_headers, printed):
        code, session_id = printed
        streaky = picture(code, 1, STATIONS, 12, ticks=[(1, "in")], streaks=True)
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        found = cv2.aruco.ArucoDetector(dictionary).detectMarkers(cv2.imdecode(np.frombuffer(streaky, np.uint8), 0))[1]
        assert found is None or len(found) < 3      # or this tests nothing
        resp = scan(client, admin_headers, session_id, streaky)
        assert resp.status_code == 200, resp.text
        assert [(x["callsign"], x["checked_in"], x["unsure"]) for x in resp.json()["lines"]] == [("K7ABC", False, False), ("W1AW", True, False)]

    def test_one_bad_file_does_not_stop_the_rest(self, client, admin_headers, printed):
        code, sid = printed
        data = scan(client, admin_headers, sid, b"not a picture", picture(code, 1, STATIONS, 12)).json()
        assert data["pages_read"] == 1 and data["problems"][0]["file"] == "page1.png"
        for junk in (b"", b"%PDF-1.7 junk"):
            assert scan(client, admin_headers, sid, junk).status_code == 400

    def test_missing_page_is_named(self, client, admin_headers, regulars):
        code = print_roster(client, admin_headers, regulars["id"], blank_rows=40)["code"]
        sid = client.post(f"/nets/{regulars['id']}/sessions", json={}, headers=admin_headers).json()["id"]
        data = scan(client, admin_headers, sid, picture(code, 2, STATIONS, 40, writing=[(3, 31, "W7NEW")])).json()
        assert data["missing_pages"] == [1] and [line["kind"] for line in data["lines"]] == ["written"]

    def test_two_pictures_of_one_page_count_once(self, client, admin_headers, printed):
        code, sid = printed
        data = scan(client, admin_headers, sid, picture(code, 1, STATIONS, 12, ticks=[(0, "in")]), picture(code, 1, STATIONS, 12, ticks=[(1, "in")])).json()
        assert [line["checked_in"] for line in data["lines"]] == [True, True]

    def test_already_checked_in_is_marked(self, client, admin_headers, printed):
        code, sid = printed
        client.post(f"/sessions/{sid}/checkins", json={"callsign": "W1AW"}, headers=admin_headers)
        lines = scan(client, admin_headers, sid, picture(code, 1, STATIONS, 12)).json()["lines"]
        assert [line["already_in"] for line in lines] == [False, True]

    def test_roster_from_another_net_is_refused(self, client, admin_headers, printed):
        other = client.post("/nets", json={"name": "Other"}, headers=admin_headers).json()
        sid = client.post(f"/nets/{other['id']}/sessions", json={}, headers=admin_headers).json()["id"]
        resp = scan(client, admin_headers, sid, picture(printed[0], 1, STATIONS, 12))
        assert resp.status_code == 400 and "different net" in resp.json()["detail"]

    def test_closed_session_is_refused_but_a_logged_past_net_works(self, client, admin_headers, regulars, printed):
        code, sid = printed
        client.patch(f"/sessions/{sid}/end", headers=admin_headers)
        assert "Log Past Net" in scan(client, admin_headers, sid, b"x").json()["detail"]
        assert client.post(f"/sessions/{sid}/paper-checkins", json={"checkins": []}, headers=admin_headers).status_code == 400
        past = client.post(f"/nets/{regulars['id']}/sessions", json={"is_offline": True, "occurred_at": "2026-12-01T03:00:00Z"}, headers=admin_headers).json()
        assert scan(client, admin_headers, past["id"], picture(code, 1, STATIONS, 12, ticks=[(0, "in")])).status_code == 200
        resp = client.post(f"/sessions/{past['id']}/paper-checkins", json={"checkins": [{"callsign": "K7ABC"}]}, headers=admin_headers)
        assert resp.json()["imported"] == 1
        added = client.get(f"/sessions/{past['id']}/checkins", headers=admin_headers).json()[0]
        assert added["checked_in_at"].startswith("2026-12-01T03:00")

    def test_other_people_cannot_scan(self, client, user_headers, printed):
        assert scan(client, user_headers, printed[1], b"x").status_code in (403, 404)


class TestSave:
    def test_adds_what_it_can_and_reports_the_rest(self, client, admin_headers, session):
        resp = client.post(f"/sessions/{session['id']}/paper-checkins", headers=admin_headers, json={"checkins": [
            {"callsign": "w7new", "name": "N" * 150, "has_traffic": True, "comments": "59"},
            {"callsign": "W7NEW"}, {"callsign": " "}, {"callsign": "MUCHTOOLONGCALL"}]})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported"] == 1 and [e["row"] for e in data["errors"]] == [2, 3, 4]
        checkin, = client.get(f"/sessions/{session['id']}/checkins", headers=admin_headers).json()
        assert (checkin["callsign"], checkin["has_traffic"], checkin["comments"], len(checkin["name"])) == ("W7NEW", True, "59", 100)


async def test_old_rosters_are_cleared(client, admin_headers, net):
    async with SessionLocal() as db:
        db.add(PaperRoster(net_id=net["id"], code="OLD", stations=[], blank_rows=1, created_at=datetime(2020, 1, 1, tzinfo=timezone.utc)))
        await db.commit()
    print_roster(client, admin_headers, net["id"])
    async with SessionLocal() as db:
        from sqlalchemy import select
        codes = (await db.execute(select(PaperRoster.code))).scalars().all()
    assert len(codes) == 1 and "OLD" not in codes


class TestDuringANet:
    """A roster printed while the net is on: everyone checked in so far is on it, ticked."""

    @pytest.fixture
    def under_way(self, client, admin_headers, regulars):
        sid = client.post(f"/nets/{regulars['id']}/sessions", json={}, headers=admin_headers).json()["id"]
        for call, traffic in (("N0ONE", True), ("W1AW", False), ("W7NEW", False)):
            client.post(f"/sessions/{sid}/checkins", json={"callsign": call, "name": f"{call} Now", "has_traffic": traffic}, headers=admin_headers)
        roster = print_roster(client, admin_headers, regulars["id"], session_id=sid, printed_at="Dec 30, 8:42 PM")
        return roster, sid

    async def _stations(self, code):
        async with SessionLocal() as db:
            from sqlalchemy import select
            return (await db.execute(select(PaperRoster.stations).filter(PaperRoster.code == code))).scalar_one()

    async def test_lists_everyone_once(self, under_way):
        roster, _ = under_way
        stations = await self._stations(roster["code"])
        assert {(s["callsign"], s.get("in"), s.get("traffic")) for s in stations} == {
            ("K7ABC", None, None), ("N0ONE", True, True), ("W1AW", True, None), ("W7NEW", True, None)}
        assert roster["station_count"] == 4 and roster["checked_in"] == 3
        assert "Printed ticks: checked in before Dec 30, 8:42 PM." in roster["pages"][0]
        assert roster["pages"][0].count('stroke-width=".8"') == 4      # three in, one with traffic

    def test_printed_ticks_are_not_new_check_ins(self, client, admin_headers, regulars, under_way):
        roster, sid = under_way
        # Order by suffix: K7ABC, W1AW, W7NEW, N0ONE. Printed ticks look like handmade ones.
        ticks = [(1, "in"), (2, "in"), (3, "in"), (3, "traffic")]
        image = picture(roster["code"], 1, [{}] * 4, 12, ticks=[*ticks, (0, "in"), (1, "traffic")])
        lines = {line["callsign"]: line for line in scan(client, admin_headers, sid, image).json()["lines"]}
        assert lines["K7ABC"]["checked_in"] and not lines["K7ABC"]["printed_in"]
        for call in ("W1AW", "W7NEW", "N0ONE"):
            assert lines[call]["printed_in"] and lines[call]["already_in"] and not lines[call]["checked_in"]
        assert lines["W1AW"]["has_traffic"]                                             # added by hand
        assert not lines["N0ONE"]["has_traffic"] and lines["N0ONE"]["printed_traffic"]  # was there

    def test_notes_are_added_to_the_check_in(self, client, admin_headers, under_way):
        _, sid = under_way
        send = {"checkins": [{"callsign": "K7ABC"}], "updates": [
            {"callsign": "w1aw", "has_traffic": True, "comments": "Leaving at 9"}, {"callsign": "W9GONE", "comments": "x"}]}
        data = client.post(f"/sessions/{sid}/paper-checkins", json=send, headers=admin_headers).json()
        assert (data["imported"], data["updated"], data["skipped"], data["errors"][0]["row"]) == (1, 1, 1, 3)
        for comments in ("Leaving at 9", "Back at 10", "", None):     # the same note again changes nothing
            client.post(f"/sessions/{sid}/paper-checkins", json={"checkins": [], "updates": [{"callsign": "W1AW", "comments": comments}]}, headers=admin_headers)
        w1aw = next(c for c in client.get(f"/sessions/{sid}/checkins", headers=admin_headers).json() if c["callsign"] == "W1AW")
        assert w1aw["has_traffic"] and w1aw["comments"] == "Leaving at 9; Back at 10"

    def test_session_has_to_be_this_nets(self, client, admin_headers, under_way):
        other = client.post("/nets", json={"name": "Other"}, headers=admin_headers).json()
        assert client.post(f"/nets/{other['id']}/paper-rosters", json={"session_id": under_way[1]}, headers=admin_headers).status_code == 400

    async def test_a_family_on_one_gmrs_license_is_listed_by_name(self, client, admin_headers):
        net = client.post("/nets", json={"name": "Family", "net_type": "gmrs"}, headers=admin_headers).json()
        sid = client.post(f"/nets/{net['id']}/sessions", json={}, headers=admin_headers).json()["id"]
        for name in ("Ann", "Bob"):
            client.post(f"/sessions/{sid}/checkins", json={"callsign": "WRAB123", "name": name}, headers=admin_headers)
        roster = print_roster(client, admin_headers, net["id"], session_id=sid)
        assert [s["name"] for s in await self._stations(roster["code"])] == ["Ann", "Bob"]
        client.post(f"/sessions/{sid}/paper-checkins", json={"checkins": [], "updates": [{"callsign": "WRAB123", "name": "Bob", "comments": "Portable"}]}, headers=admin_headers)
        assert {c["name"]: c["comments"] for c in client.get(f"/sessions/{sid}/checkins", headers=admin_headers).json()} == {"Ann": None, "Bob": "Portable"}


class TestShifts:
    """Blank sheets, and rosters from the shift schedule."""

    async def _stations(self, code):
        async with SessionLocal() as db:
            from sqlalchemy import select
            return (await db.execute(select(PaperRoster.stations).filter(PaperRoster.code == code))).scalar_one()

    @staticmethod
    def _at(minutes):
        return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()

    @pytest.fixture
    def activation(self, client, admin_headers):
        net = client.post("/nets", json={"name": "Flood", "is_ares": True}, headers=admin_headers).json()["id"]
        sid = client.post(f"/nets/{net}/sessions", json={"is_activation": True}, headers=admin_headers).json()["id"]
        post = lambda path, data: client.post(path, json=data, headers=admin_headers)   # noqa: E731
        control = client.get(f"/sessions/{sid}/tactical-positions", headers=admin_headers).json()[0]
        assert post(f"/tactical-positions/{control['id']}/sign-on", {"callsign": "W1NOW", "name": "Now"}).status_code == 201
        for call, minutes in (("W1NEXT", 60), ("W1LATER", 120)):
            assert post(f"/sessions/{sid}/net-control-shifts", {"callsign": call, "name": call.title(), "scheduled_start": self._at(minutes)}).status_code == 201
        shelter = post(f"/sessions/{sid}/tactical-positions", {"tactical_callsign": "Shelter 1", "location": "School", "assigned_callsign": "K7REL", "scheduled_start": self._at(90)}).json()
        post(f"/tactical-positions/{shelter['id']}/sign-on", {"callsign": "K7ON", "name": "Olga"})
        post(f"/sessions/{sid}/tactical-positions", {"tactical_callsign": "EOC"})
        return net, sid

    async def test_blank_sheet_can_be_scanned(self, client, admin_headers, regulars):
        roster = print_roster(client, admin_headers, regulars["id"], listing="blank")
        assert roster["station_count"] == 0 and len(roster["pages"]) == 1
        assert "K7ABC" not in roster["pages"][0] and "NOT ON THE ROSTER" not in roster["pages"][0]
        sid = client.post(f"/nets/{regulars['id']}/sessions", json={}, headers=admin_headers).json()["id"]
        image = picture(roster["code"], 1, [], 12, ticks=[(1, "in")], writing=[(1, 31, "W7NEW"), (1, 65, "TIESA")])
        lines = scan(client, admin_headers, sid, image).json()["lines"]
        assert [(line["callsign"], line["checked_in"]) for line in lines] == [("W7NEW", True)]

    async def test_who_is_on_shift(self, client, admin_headers, activation):
        net, sid = activation
        for listing, expected in (("on_shift", {"W1NOW", "W1NEXT", "K7ON", "K7REL"}), ("schedule", {"W1NOW", "W1NEXT", "W1LATER", "K7ON", "K7REL"})):
            roster = print_roster(client, admin_headers, net, listing=listing, session_id=sid)
            stations = {s["callsign"]: s for s in await self._stations(roster["code"])}
            assert set(stations) == expected | {"W1ADMIN"}      # who started it is checked in
            assert stations["K7REL"]["post"] == "SHELTER 1" and stations["W1NEXT"]["post"] == "NET CONTROL"
            assert stations["K7ON"].get("in") and stations["K7ON"]["post"] == "SHELTER 1" and not stations["K7REL"].get("in")
            assert "SHELTER 1" in roster["pages"][0]
        roster = print_roster(client, admin_headers, net, listing="blank", session_id=sid, checked_in=False)
        assert roster["station_count"] == 0
        assert print_roster(client, admin_headers, net, listing="blank", session_id=sid)["checked_in"] == 3

    def test_schedule_to_print(self, client, admin_headers, activation):
        net, sid = activation
        (plan,) = client.get(f"/nets/{net}/paper-plans?session_id={sid}", headers=admin_headers).json()
        assert [(s["position"], s["callsign"], s["on_now"], s["up_next"]) for s in plan["shifts"]] == [
            (None, "W1NOW", True, False), (None, "W1NEXT", False, True), (None, "W1LATER", False, False),
            ("EOC", None, False, True), ("SHELTER 1", "K7ON", True, False), ("SHELTER 1", "K7REL", False, True)]
        assert plan["shifts"][0]["ends_at"] == plan["shifts"][1]["starts_at"]
        assert plan["shifts"][4]["location"] == "School"

    async def test_saved_schedules_before_an_activation(self, client, admin_headers, activation):
        net, _ = activation
        assert client.get(f"/nets/{net}/paper-plans", headers=admin_headers).json() == []
        saved = client.post(f"/nets/{net}/activation-schedules", json={"name": "Full"}, headers=admin_headers).json()["id"]
        client.post(f"/activation-schedules/{saved}/tactical-positions", json={"tactical_callsign": "EOC", "assigned_callsign": "K7EOC"}, headers=admin_headers)
        (plan,) = client.get(f"/nets/{net}/paper-plans", headers=admin_headers).json()
        assert (plan["schedule_id"], plan["name"], plan["shifts"][0]["callsign"]) == (saved, "Full", "K7EOC")
        roster = print_roster(client, admin_headers, net, listing="schedule", schedule_id=saved)
        assert [s["callsign"] for s in await self._stations(roster["code"])] == ["K7EOC"]
        other = client.post("/nets", json={"name": "Other", "is_ares": True}, headers=admin_headers).json()["id"]
        assert client.post(f"/nets/{other}/paper-rosters", json={"listing": "schedule", "schedule_id": saved}, headers=admin_headers).status_code == 404

    async def test_storm_watch_shifts(self, client, admin_headers):
        net = client.post("/nets", json={"name": "Storm", "storm_watch": True}, headers=admin_headers).json()["id"]
        shifts = client.post(f"/nets/{net}/storm-shifts", json={"starts_at": self._at(-30), "ends_at": self._at(89), "minutes": 60}, headers=admin_headers).json()
        first = shifts[0]
        assert client.put(f"/storm-shifts/{first['id']}", json={"starts_at": first["starts_at"], "ends_at": first["ends_at"], "callsign": "W1AW"}, headers=admin_headers).status_code == 200
        (plan,) = client.get(f"/nets/{net}/paper-plans", headers=admin_headers).json()
        assert [s["callsign"] for s in plan["shifts"]] == ["W1AW", None]
        roster = print_roster(client, admin_headers, net, listing="schedule")
        assert [(s["callsign"], s["post"]) for s in await self._stations(roster["code"])] == [("W1AW", "NET CONTROL")]

    def test_other_people_cannot_see_it(self, client, user_headers, activation):
        assert client.get(f"/nets/{activation[0]}/paper-plans", headers=user_headers).status_code in (403, 404)
