"""
Where on the map is "Hwy 116 at Mirabel Rd, Forestville"?

Turns what a station says over the radio into a point, so net control doesn't
have to hunt for it on the map. In order: coordinates or a grid square; "3
miles north of ..."; where two roads cross; a road near a town; a street
address; and then any place by that name, spelling mistakes included.

The searches use OpenStreetMap data through free public services, each of
which can be replaced or turned off (empty) in .env. Only the text that was
typed and the area to look in are sent. Results are kept in memory for a
while, never stored.
"""

import asyncio
import logging
import math
import os
import re
import time
from collections import OrderedDict
from difflib import SequenceMatcher
from typing import Optional

import httpx

log = logging.getLogger("ham_net_tracker.places")

PLACE_SEARCH_URL = os.getenv("PLACE_SEARCH_URL", "https://photon.komoot.io/api/")                  # Photon
ROAD_SEARCH_URL = os.getenv("ROAD_SEARCH_URL", "https://overpass-api.de/api/interpreter")           # Overpass
ADDRESS_SEARCH_URL = os.getenv("ADDRESS_SEARCH_URL", "https://nominatim.openstreetmap.org/search")  # Nominatim

HEADERS = {"User-Agent": "NetControl-Online (https://github.com/LadyHwesta/netcontrol-online)"}
MAX_RESULTS = 4

_ROAD_WORDS = r"road|rd|street|st|avenue|ave|av|lane|ln|drive|dr|boulevard|blvd|court|ct|circle|cir|place|pl|way|highway|hwy|parkway|pkwy|terrace|ter|trail|trl|loop|expressway|expy|freeway|fwy|pike|turnpike|route|rte"
_NUMBERED = re.compile(r"^(?:(?:the|us|u\.s\.|state|county|interstate|highway|hwy|route|rte|rt|road|rd|sr|ca|cr|i)[\s.-]*)*(\d{1,4}[a-z]?)$", re.I)
_NUMBERED_START = re.compile(r"^((?:(?:us|state|county|interstate|highway|hwy|route|rte|rt|sr|cr|i)[\s.-]*)+\d{1,4}[a-z]?)\b[\s,]*(.*)$", re.I)
_SUFFIX = re.compile(rf"^(.*?\S\s+(?:{_ROAD_WORDS})\.?)(?:\s+(.*))?$", re.I)
_POINTS = {name: i * 22.5 for i, name in enumerate("N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split())}
_WORDS = {"north": "N", "south": "S", "east": "E", "west": "W", "northeast": "NE", "northwest": "NW", "southeast": "SE", "southwest": "SW"}
_OFFSET = re.compile(
    r"^(?:about\s+|approx\.?\s+)?(\d+(?:\.\d+)?|\d+/\d+|a|one|two|three|four|five|half(?:\s+a)?|a\s+half|a\s+quarter|quarter)\s*(miles?|mi\.?|kilometers?|kms?)\s+(?:to\s+the\s+|due\s+)?"
    r"(north[\s-]?east|north[\s-]?west|south[\s-]?east|south[\s-]?west|north|south|east|west|[nsew]{1,3})\.?\s+(?:of|from)\s+(.+)$", re.I)
_AMOUNTS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "half": .5, "half a": .5, "a half": .5, "a quarter": .25, "quarter": .25}


class Unreachable(Exception):
    """A search service didn't answer. Not the same as finding nothing."""


# ---------------------------------------------------------------------------
# Distances
# ---------------------------------------------------------------------------

def km_between(a: dict, b: dict) -> float:
    x = math.radians(b["lon"] - a["lon"]) * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return 6371 * math.hypot(x, math.radians(b["lat"] - a["lat"]))


def moved(point: dict, km: float, degrees: float) -> dict:
    turn = math.radians(degrees)
    return {"lat": point["lat"] + km * math.cos(turn) / 111.2,
            "lon": point["lon"] + km * math.sin(turn) / (111.2 * math.cos(math.radians(point["lat"])))}


def box_around(point: dict, km: float) -> list[float]:
    """[west, south, east, north]"""
    up, side = km / 111.2, km / (111.2 * max(.1, math.cos(math.radians(point["lat"]))))
    return [round(v, 4) for v in (point["lon"] - side, point["lat"] - up, point["lon"] + side, point["lat"] + up)]


def inside(point: dict, box: Optional[list[float]]) -> bool:
    return not box or (box[0] <= point["lon"] <= box[2] and box[1] <= point["lat"] <= box[3])


# ---------------------------------------------------------------------------
# Without asking anyone
# ---------------------------------------------------------------------------

def read_coordinates(text: str) -> Optional[dict]:
    """38.47, -122.89 · 38.47N 122.89W · 38 28.4 N 122 53.4 W · CM88nl"""
    text = text.strip()
    if re.fullmatch(r"[A-Ra-r]{2}\d{2}[A-Xa-x]{2}(\d{2})?", text):
        t = text.upper()
        lon, lat = (ord(t[0]) - 65) * 20 - 180 + int(t[2]) * 2, (ord(t[1]) - 65) * 10 - 90 + int(t[3])
        lon, lat = lon + (ord(t[4]) - 65) / 12, lat + (ord(t[5]) - 65) / 24
        wide, high = 1 / 12, 1 / 24
        if len(t) == 8:
            wide, high = wide / 10, high / 10
            lon, lat = lon + int(t[6]) * wide, lat + int(t[7]) * high
        return {"lat": round(lat + high / 2, 5), "lon": round(lon + wide / 2, 5), "label": t[:4] + t[4:6].lower() + t[6:], "rough": True}
    number = r"([+-]?\d{1,3}(?:\.\d+)?)[°\s]*(?:(\d{1,2}(?:\.\d+)?)['′\s]*)?(?:(\d{1,2}(?:\.\d+)?)[\"″\s]*)?"
    m = re.fullmatch(number + r"([NSns])?[\s,;/]+" + number + r"([EWew])?", text)
    if not m or not ("." in text or (m[4] and m[8])):
        return None
    values = []
    for whole, minutes, seconds, side in (m.groups()[:4], m.groups()[4:]):
        value = abs(float(whole)) + float(minutes or 0) / 60 + float(seconds or 0) / 3600
        values.append(-value if whole.startswith("-") or (side or "").upper() in ("S", "W") else value)
    lat, lon = values
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return {"lat": round(lat, 5), "lon": round(lon, 5), "label": f"{lat:.4f}, {lon:.4f}", "rough": False}


def read_offset(text: str) -> Optional[tuple[float, float, str, str]]:
    """"3 miles north of Forestville" -> (4.8 km, 0 degrees, "Forestville", "3 miles north of")"""
    m = _OFFSET.match(text.strip())
    if not m:
        return None
    amount = " ".join(m[1].lower().split())
    if "/" in amount:
        top, bottom = amount.split("/")
        many = int(top) / int(bottom) if int(bottom) else 0
    else:
        many = _AMOUNTS[amount] if amount in _AMOUNTS else float(amount)
    side = re.sub(r"[\s-]", "", m[3].lower())
    side = _WORDS.get(side, side.upper())
    if side not in _POINTS or not 0 < many <= 100:
        return None
    return many * (1 if m[2].lower().startswith("k") else 1.609), _POINTS[side], m[4], text.strip()[:m.start(4)].strip()


def _road(name: str) -> Optional[str]:
    """A pattern for a road's name on the map, or None if it can't be one.
    Only letters, digits, spaces and dots come through, so it's safe in a query."""
    name = " ".join(re.sub(r"[^\w\s'’.-]", " ", name).split())
    if m := _NUMBERED.match(name):
        return rf"(^|[^0-9]){m[1]}($|[^0-9a-z])"
    name = re.sub(rf"\s+(?:{_ROAD_WORDS})\.?$", "", name, flags=re.I)
    name = re.sub(r"^the\s+", "", name, flags=re.I)
    name = re.sub(r"['’.\-_]+", ".?", name)
    return f"(^| ){name}( |$)" if len(name) >= 3 else None


def _split_town(text: str) -> tuple[str, Optional[str]]:
    """The town at the end: after a comma, "near" or "in", or just after the
    road's own name ("Hopper Ave and Coffey Ln Santa Rosa")."""
    if "," in text:
        main, town = text.split(",", 1)
        return main.strip(), town.strip() or None
    m = re.match(r"^(.+?)\s+(?:just\s+)?(?:near|in|outside(?:\s+of)?|by)\s+(.+)$", text, re.I)
    if m:
        return m[1], m[2]
    *before, last = re.split(r"(\s+(?:at|and|x)\s+|\s*[/&@]\s*)", text, flags=re.I)
    m = _NUMBERED_START.match(last) or _SUFFIX.match(last)
    if m and m[2] and not re.fullmatch(r"(?:ext(?:ension)?|north|south|east|west|[nsew])\.?", m[2], re.I):
        return "".join(before) + m[1], m[2]
    return text, None


def _is_road(text: str) -> bool:
    return bool(_NUMBERED.match(text.strip()) or re.search(rf"\b(?:{_ROAD_WORDS})\.?$", text.strip(), re.I))


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------

async def _get_json(url: str, params: Optional[dict] = None, data: Optional[dict] = None) -> dict | list:
    try:
        async with httpx.AsyncClient(timeout=6.0, headers=HEADERS) as client:
            r = await (client.post(url, data=data) if data else client.get(url, params=params))
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        # The message can have the address in it, and with it what was typed.
        log.warning("Place search: %s from %s", type(e).__name__, httpx.URL(url).host)
        raise Unreachable from None


_TOWNS = {"city", "town", "village", "hamlet", "locality", "district", "borough", "suburb", "neighbourhood", "census", "administrative", "county", "state"}


async def _places(text: str, area: Optional[dict], **more) -> list[dict]:
    if not PLACE_SEARCH_URL:
        return []
    params = {"q": text, "limit": 6, "lang": "en", **more}
    if area:
        params.update(lat=area["lat"], lon=area["lon"], bbox=",".join(map(str, area["box"])))
    found = []
    for feature in (await _get_json(PLACE_SEARCH_URL, params)).get("features") or []:
        p, (lon, lat) = feature["properties"], feature["geometry"]["coordinates"][:2]
        name = p.get("name") or " ".join(filter(None, (p.get("housenumber"), p.get("street"))))
        if not name or (not area and p.get("countrycode") not in ("US", None)):
            continue
        county = p.get("county")
        town = p.get("city") or (f"{county} County" if county and not county.endswith("County") else county)
        kind = p.get("osm_value") or ""
        found.append({"lat": lat, "lon": lon, "label": ", ".join(dict.fromkeys(filter(None, (name, town, None if area else p.get("state"))))),
                      "rough": kind in _TOWNS or p.get("type") in ("street", "city", "locality", "district", "county", "state") or p.get("osm_key") == "highway" and kind != "bus_stop",
                      "town": kind in _TOWNS or p.get("osm_key") == "place", "words": " ".join(filter(None, (name, p.get("street"), p.get("city")))), "extent": p.get("extent")})
    return found


def _like(text: str, found: str, mostly: bool = False) -> bool:
    """The search always comes back with something. Every word that names a
    place has to be in it, or one spelled much like it. mostly: two in three
    will do ("Sebastopol Fire Station" is on the map as a department)."""
    words = lambda s: [w for w in re.findall(r"[\w']+", s.lower()) if w not in _COMMON]  # noqa: E731
    there = words(found)
    asked = words(text)
    hits = sum(any(w == o or len(w) > 3 and SequenceMatcher(None, w, o).ratio() >= .8 for o in there) for w in asked)
    return bool(asked) and (hits == len(asked) or mostly and hits >= 2 and hits / len(asked) > .6)


_COMMON = set(_ROAD_WORDS.split("|")) | {"the", "at", "and", "near", "in", "of", "on", "by", "just", "outside", "us", "ca", "sr", "old", "new", "downtown", "area"}


async def _town(name: str, area: Optional[dict]) -> Optional[dict]:
    found = [p for p in await _places(name, area) if p["town"] and _like(name.split(",")[0], p["words"])]
    return found[0] if found else None


def _clusters(points: list[dict], near: dict) -> list[dict]:
    """One point for each place where they're together, the closest first.
    Where the roads really meet counts for more than where they pass."""
    groups: list[list[dict]] = []
    for p in points:
        group = next((g for g in groups if km_between(g[0], p) < .5), None)
        group.append(p) if group else groups.append([p])
    groups = [[p for p in g if p["meet"]] or g for g in groups]
    return sorted(({k: sum(p[k] for p in g) / len(g) for k in ("lat", "lon")} for g in groups), key=lambda p: km_between(p, near))


async def _roads(query: str) -> list[dict]:
    answer = await _get_json(ROAD_SEARCH_URL, data={"data": "[out:json][timeout:5];" + query})
    if answer.get("remark"):   # ran out of time: what's there may be only half
        raise Unreachable
    return answer.get("elements") or []


def _way(pattern: str, where: str) -> str:
    return f'way({where})[highway][~"^(name|ref|alt_name)$"~"{pattern}",i]'


async def _crossing(first: str, second: str, box: list[float], near: dict) -> list[dict]:
    """Where two roads meet, or pass over each other."""
    a, b = _road(first), _road(second)
    if not a or not b or not ROAD_SEARCH_URL:
        return []
    where = "{1},{0},{3},{2}".format(*box)
    found = await _roads(f"{_way(a, where)}->.a;{_way(b, where)}->.b;node(w.a)(w.b);out 30;.a out count;node(w.b)->.n;node.n(around.a:80);out 60;")
    split = next((i for i, e in enumerate(found) if e["type"] == "count"), len(found))
    nodes = [{**e, "meet": i < split} for i, e in enumerate(found) if "lat" in e]
    spots = _clusters(nodes, near)[:MAX_RESULTS]
    label = f"{first.strip()} & {second.strip()}"
    return [{**p, "label": label if len(spots) == 1 else f"{label} ({p['lat']:.3f}, {p['lon']:.3f})", "rough": False} for p in spots]


async def _road_near(road: str, town: dict) -> list[dict]:
    pattern = _road(road)
    if not pattern or not ROAD_SEARCH_URL:
        return []
    found = await _roads(f"{_way(pattern, 'around:6000,%.5f,%.5f' % (town['lat'], town['lon']))};out geom 200;")
    points = [p for e in found for p in e.get("geometry") or [] if p]
    if not points:
        return []
    best = min(points, key=lambda p: km_between(p, town))
    return [{"lat": best["lat"], "lon": best["lon"], "label": f"{road.strip()}, {town['label']}", "rough": True}]


_address_turn = asyncio.Lock()
_address_last = 0.0


async def _address(text: str, area: Optional[dict]) -> list[dict]:
    """The service allows one search a second."""
    global _address_last
    if not ADDRESS_SEARCH_URL:
        return []
    params = {"q": text, "format": "jsonv2", "limit": 3, "countrycodes": "us"}
    if area:
        params.update(viewbox=",".join(map(str, area["box"])), bounded=1)
    async with _address_turn:
        await asyncio.sleep(max(0, 1.1 - (time.monotonic() - _address_last)))
        try:
            found = await _get_json(ADDRESS_SEARCH_URL, params)
        finally:
            _address_last = time.monotonic()
    return [{"lat": float(p["lat"]), "lon": float(p["lon"]), "label": ", ".join(p["display_name"].split(", ")[:3]), "rough": p.get("category") == "highway"} for p in found]


# ---------------------------------------------------------------------------
# All of it together
# ---------------------------------------------------------------------------

_kept: OrderedDict = OrderedDict()   # what was asked -> (when, answer)


async def _keep(key: tuple, work) -> object:
    hit = _kept.get(key)
    if hit and time.monotonic() - hit[0] < 6 * 3600:
        return hit[1]
    answer = await work()
    _kept[key] = (time.monotonic(), answer)
    while len(_kept) > 500:
        _kept.popitem(last=False)
    return answer


async def area_of(region: Optional[str], state: Optional[str]) -> Optional[dict]:
    """A net's own county or region: its middle, and a box with some room
    around it for reports from just over the line."""
    region = (region or "").strip()
    if not region or not PLACE_SEARCH_URL:
        return None

    async def work():
        text = ", ".join(filter(None, (region, state)))
        for more in ({"layer": "county"}, {"layer": "city"}):
            for p in await _places(text, None, **more):
                if _like(re.sub(r"\bcounty\b", "", region, flags=re.I), p["words"]):
                    west, north, east, south = p["extent"] or [box_around(p, 30)[i] for i in (0, 3, 2, 1)]
                    return {"lat": p["lat"], "lon": p["lon"], "box": [round(v, 4) for v in (west - .2, south - .15, east + .2, north + .15)]}
        return None
    return await _keep(("area", region.lower(), (state or "").lower()), work)


async def _locate(text: str, area: Optional[dict]) -> list[dict]:
    if offset := read_offset(text):
        km, degrees, rest, words = offset
        spots = [{**p, **moved(p, km, degrees)} for p in (await _locate(rest, area))[:1]]
        return [{"lat": round(p["lat"], 5), "lon": round(p["lon"], 5), "label": f"{words} {p['label']}", "rough": True} for p in spots]
    unreachable = 0

    async def attempt(work) -> list | dict | None:
        nonlocal unreachable
        try:
            return await work
        except Unreachable:
            unreachable += 1
            return None

    text = re.sub(r"^(?:downtown|central|the town of|in|near)\s+", "", text, flags=re.I)
    main, town_name = _split_town(text)
    town = await attempt(_town(town_name, area)) if town_name else None
    near = town or area
    found = []
    if re.match(r"^\d+[a-z]?\s+\S+.*[a-z]", main, re.I) and not _NUMBERED_START.match(main) and not re.search(r"\s(?:at|and)\s|[/&@]", main, re.I):
        found = await attempt(_address(text, area)) or []
    roads = [r for r in re.split(r"\s+(?:at|and|x)\s+|\s*[/&@]\s*", main, flags=re.I) if r.strip()]
    if not found and len(roads) == 2 and near:
        found = await attempt(_crossing(*roads, box_around(town, 12) if town else area["box"], near)) or []
    elif not found and len(roads) == 1 and town and _is_road(main):
        found = await attempt(_road_near(main, town)) or []
    if not found:
        places = await attempt(_places(text, area)) or []
        found = [p for p in places if _like(text, p["words"])] or [{**p, "rough": True} for p in places if _like(text, p["words"], mostly=True)]
        if found and found[0]["town"]:
            found = [p for p in found if p["town"]]   # not every shop and street named after it
    if not found and len(roads) == 2 and town:
        # One of the two wasn't on the map: somewhere along the other.
        for road in roads:
            if _is_road(road) and (found := await attempt(_road_near(road, town)) or []):
                break
    if not found and town:
        found = [town]   # at least the right town
    if not found and unreachable:
        raise Unreachable
    results = []
    for p in found:
        if inside(p, area and area["box"]) and all(km_between(p, r) > .3 for r in results):
            results.append({"lat": round(p["lat"], 5), "lon": round(p["lon"], 5), "label": p["label"], "rough": p["rough"]})
    return results[:MAX_RESULTS]


async def locate(text: str, area: Optional[dict]) -> list[dict]:
    """The likeliest points for what was typed, best first; [] if nothing
    fits. rough: the middle of a town or somewhere along a road, not the spot."""
    text = " ".join(text.split())
    if point := read_coordinates(text):
        return [point]
    if len(text) < 3:
        return []
    try:
        return await _keep(("place", text.lower(), area and (area["lat"], area["lon"], *area["box"])), lambda: asyncio.wait_for(_locate(text, area), 12))
    except asyncio.TimeoutError:
        raise Unreachable from None
