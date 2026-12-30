"""Storm Watch: finding on the map what a station said over the radio."""

import re

import pytest

import storm_places as places
from helpers import auth, login, register

AREA = {"lat": 38.5, "lon": -122.85, "box": [-123.6, 38.0, -122.3, 38.95]}


def photon(name, lat, lon, value="town", key="place", **more):
    return {"properties": {"name": name, "osm_key": key, "osm_value": value, "countrycode": "US", **more}, "geometry": {"coordinates": [lon, lat]}}


class Web:
    """Pretend search services. Notes what they were asked."""
    def __init__(self):
        self.asked, self.places, self.roads, self.addresses, self.down = [], {}, [], [], set()

    async def __call__(self, url, params=None, data=None):
        self.asked.append((url, (params or data)))
        if url in self.down:
            raise places.Unreachable
        if url == "photon":
            return {"features": self.places.get(params["q"].lower(), [])}
        return {"elements": self.roads} if url == "overpass" else self.addresses

    def count(self, url):
        return sum(1 for u, _values in self.asked if u == url)


@pytest.fixture
def web(monkeypatch):
    fake = Web()
    for name, url in (("PLACE", "photon"), ("ROAD", "overpass"), ("ADDRESS", "nominatim")):
        monkeypatch.setattr(places, f"{name}_SEARCH_URL", url)
    monkeypatch.setattr(places, "_get_json", fake)
    monkeypatch.setattr(places, "_address_last", -10.0)
    places._kept.clear()
    fake.places["forestville"] = [photon("Forestville", 38.48, -122.89), photon("Forestville Deli", 38.47, -122.88, "deli", "shop")]
    yield fake
    places._kept.clear()


class TestReading:
    @pytest.mark.parametrize("text,lat,lon", [
        ("38.47, -122.89", 38.47, -122.89), ("38.47N 122.89W", 38.47, -122.89), ("38 28.4 N 122 53.4 W", 38.47333, -122.89),
        ("38°28'24\"N 122°53'24\"W", 38.47333, -122.89), ("CM88nl", 38.47917, -122.875), ("cm88", None, None),
        ("12 101", None, None), ("4th and 5th", None, None), ("95.5, 10.5", None, None), ("Hwy 116", None, None),
    ])
    def test_coordinates(self, text, lat, lon):
        point = places.read_coordinates(text)
        assert (point and (point["lat"], point["lon"])) == ((lat, lon) if lat else None)

    @pytest.mark.parametrize("text,km,degrees,rest", [
        ("3 miles north of Forestville", 4.827, 0, "Forestville"), ("about 2.5 mi. NW of Hwy 12", 4.02, 315, "Hwy 12"),
        ("half a mile south-east of town", .8045, 135, "town"), ("10 km ESE from X", 10, 112.5, "X"), ("a mile west of X", 1.609, 270, "X"),
        ("1/2 mile east of X", .8045, 90, "X"),
    ])
    def test_offsets(self, text, km, degrees, rest):
        found = places.read_offset(text)
        assert found[0] == pytest.approx(km, abs=.01) and found[1:3] == (degrees, rest)

    @pytest.mark.parametrize("text", ["North of Forestville", "1/0 mile east of X", "3 miles new of X", "900 miles east of X", ""])
    def test_not_offsets(self, text):
        assert places.read_offset(text) is None

    def test_road_names(self):
        for name in ("Hwy 116", "highway 116", "CA-116", "State Route 116", "116", "US 116"):
            assert re.search(places._road(name), "CA 116"), name
        assert not re.search(places._road("Hwy 12"), "12th Street", re.I)
        assert re.search(places._road("Mirabel Rd"), "Mirabel Road")
        assert re.search(places._road("O'Farrell St"), "O'Farrell Street")
        assert places._road("St") is None

    @pytest.mark.parametrize("nasty", ['x"];out;//', "a\\b\n", "Main (St)|.*", "[$]{9}"])
    def test_nothing_gets_into_the_query(self, nasty):
        assert not set(places._road(nasty) or "") & set('"\\;[]{}\n') - set("[]^0-9") or places._road(nasty) is None

    @pytest.mark.parametrize("text,main,town", [
        ("Hwy 116 at Mirabel Rd, Forestville", "Hwy 116 at Mirabel Rd", "Forestville"), ("Highway 12 near Kenwood", "Highway 12", "Kenwood"),
        ("Hopper Ave and Coffey Ln Santa Rosa", "Hopper Ave and Coffey Ln", "Santa Rosa"), ("River Road Guerneville", "River Road", "Guerneville"),
        ("Hwy 1 Jenner", "Hwy 1", "Jenner"), ("Coffey Park", "Coffey Park", None), ("River Rd & Mirabel Rd", "River Rd & Mirabel Rd", None),
    ])
    def test_town_at_the_end(self, text, main, town):
        assert places._split_town(text) == (main, town)


class TestLocate:
    async def test_town(self, web):
        found = await places.locate("  Forestville ", AREA)
        assert [(p["label"], p["rough"]) for p in found] == [("Forestville", True)]   # not the deli
        await places.locate("forestville", AREA)
        assert web.count("photon") == 1   # kept

    async def test_offset(self, web):
        point, = await places.locate("3 miles north of Forestville", AREA)
        assert point["rough"] and point["lat"] == pytest.approx(38.5234, abs=.001) and point["lon"] == pytest.approx(-122.89)

    async def test_crossroads(self, web):
        web.roads = [{"type": "node", "lat": 38.4736, "lon": -122.8949}, {"type": "count"}, {"type": "node", "lat": 38.4738, "lon": -122.8950}, {"type": "node", "lat": 38.9, "lon": -122.4}]
        first, second = await places.locate("Hwy 116 at Mirabel Rd, Forestville", AREA)
        assert (first["lat"], first["lon"], first["rough"]) == (38.4736, -122.8949, False)   # where they meet, not where they're close
        assert second["lat"] == 38.9

    async def test_road_near_a_town(self, web):
        web.roads = [{"type": "way", "geometry": [{"lat": 38.6, "lon": -122.9}, {"lat": 38.485, "lon": -122.89}]}]
        point, = await places.locate("River Road, Forestville", AREA)
        assert (point["lat"], point["rough"]) == (38.485, True)

    async def test_at_least_the_town(self, web):
        point, = await places.locate("behind the old barn, Forestville", AREA)
        assert (point["label"], point["rough"]) == ("Forestville", True)

    async def test_address(self, web):
        web.addresses = [{"lat": "38.476", "lon": "-122.895", "display_name": "6550, Mirabel Road, Forestville, Sonoma County", "category": "place"}]
        point, = await places.locate("6550 Mirabel Rd, Forestville", AREA)
        assert (point["label"], point["rough"]) == ("6550, Mirabel Road, Forestville", False)

    async def test_nonsense(self, web):
        web.places["creek behind joe's house"] = [photon("Creekside Cafe", 38.4, -122.8, "cafe", "amenity")]
        assert await places.locate("creek behind Joe's house", AREA) == []

    async def test_too_far_away(self, web):
        web.places["springfield"] = [photon("Springfield", 39.8, -89.6)]
        assert await places.locate("Springfield", AREA) == []

    async def test_services_down(self, web):
        web.down = {"overpass"}
        assert (await places.locate("Hwy 116 at Mirabel Rd, Forestville", AREA))[0]["label"] == "Forestville"   # the rest still helps
        web.down = {"overpass", "photon"}
        with pytest.raises(places.Unreachable):
            await places.locate("Hwy 12 at Farmers Ln, Kenwood", AREA)
        web.down = set()
        web.places["kenwood"] = [photon("Kenwood", 38.41, -122.54)]
        assert await places.locate("Hwy 12 at Farmers Ln, Kenwood", AREA)   # a failure isn't kept

    async def test_area(self, web):
        web.places["sonoma county, california"] = [photon("Sonoma", 38.51, -122.85, "county", extent=[-123.6, 38.85, -122.3, 38.07])]
        area = await places.area_of("Sonoma County", "California")
        assert area["box"] == [-123.8, 37.92, -122.1, 39.0]
        assert await places.area_of("Nowhere", "California") is None and await places.area_of(None, "California") is None


class TestEndpoint:
    @pytest.fixture
    def net(self, client):
        register(client)
        self.headers = auth(login(client, "W1TEST"))
        r = client.post("/nets", json={"name": "Storm Net", "storm_watch": True}, headers=self.headers)
        return r.json()["id"]

    def find(self, client, net, **body):
        return client.post(f"/nets/{net}/storm-places", json={"lat": 38.52, "lon": -122.83, **body}, headers=self.headers)

    def test_find(self, client, net, web):
        r = self.find(client, net, text="Forestville")
        assert r.status_code == 200 and r.json()["places"][0]["lat"] == 38.48
        assert web.asked[0][1]["lat"] == 38.5   # only roughly where the map is

    def test_coordinates_stay_here(self, client, net, web):
        assert self.find(client, net, text="38.47, -122.89", coordinates_only=True).json()["places"][0]["lon"] == -122.89
        assert self.find(client, net, text="123 Secret Lane", coordinates_only=True).json()["places"] == []
        assert web.asked == []

    def test_not_answering(self, client, net, web):
        web.down = {"photon"}
        assert self.find(client, net, text="Forestville").json() == {"places": [], "anywhere": False, "unavailable": True}

    def test_who_and_which_nets(self, client, net, web):
        assert client.post(f"/nets/{net}/storm-places", json={"text": "x"}).status_code == 401
        register(client, callsign="W2TEST", email="w2@example.com")
        user = next(u for u in client.get("/admin/users", headers=self.headers).json() if u["callsign"] == "W2TEST")
        client.patch(f"/admin/users/{user['id']}/approve", headers=self.headers)
        other = auth(login(client, "W2TEST"))
        assert client.post(f"/nets/{net}/storm-places", json={"text": "Forestville"}, headers=other).status_code in (403, 404)
        plain = client.post("/nets", json={"name": "Plain"}, headers=self.headers).json()["id"]
        assert self.find(client, plain, text="Forestville").status_code == 400
        assert web.asked == []

    def test_area(self, client, net, web):
        assert client.get(f"/nets/{net}/storm-area", headers=self.headers).json() is None
        assert self.find(client, net, text="Forestville", lat=None, lon=None).json()["anywhere"]
        client.put(f"/nets/{net}", json={"name": "Storm Net", "storm_watch": True, "region": "Sonoma County", "state": "CA"}, headers=self.headers)
        web.places["sonoma county, ca"] = [photon("Sonoma", 38.51, -122.85, "county", extent=[-123.6, 38.85, -122.3, 38.07])]
        assert client.get(f"/nets/{net}/storm-area", headers=self.headers).json()["north"] == 39.0
        assert not self.find(client, net, text="Forestville", lat=None, lon=None).json()["anywhere"]

    def test_approximate_point(self, client, net, web):
        """Marked as such for the public and the Weather Service."""
        client.put(f"/nets/{net}", json={"name": "Storm Net", "storm_watch": True, "storm_exact_location": True}, headers=self.headers)
        sid = client.post(f"/nets/{net}/sessions", json={}, headers=self.headers).json()["id"]
        add = lambda **more: client.post(f"/sessions/{sid}/storm-reports", json={"callsign": "W6ABC", "kind": "hail", "place": "Forestville", "publish": True, **more}, headers=self.headers).json()  # noqa: E731
        rough, spot, none = add(lat=38.48123, lon=-122.89123, point_rough=True), add(lat=38.48123, lon=-122.89123), add(point_rough=True)
        assert [r["point_rough"] for r in (rough, spot, none)] == [True, False, False]
        text = lambda r: client.get(f"/storm-reports/{r['id']}/weather-service", headers=self.headers).json()["text"]  # noqa: E731
        assert "about 38.48, -122.89 (approximate)" in text(rough) and "38.4812, -122.8912" in text(spot)
        shown = {r["id"]: r["approximate"] for r in client.get("/public/storm-reports", params={"org": "default"}).json()["reports"]}
        assert (shown[rough["id"]], shown[spot["id"]]) == (True, False)
