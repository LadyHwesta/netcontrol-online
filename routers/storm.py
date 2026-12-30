"""
Storm Watch nets: storm reports taken by net control during a session, and
the public page that shows the ones they publish.

What the public gets is built in one place, _to_public(). Nothing else may
hand a StormReport to someone who isn't signed in.
"""

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import storm_places
from database import get_db
from models import Net, NetSession, Organization, StormReport, User, utcnow
from routers.deps import get_current_user, limiter
from routers.helpers import STATIC_DIR, _get_net_for_user, _get_session_for_user
from routers.orgs import _org_to_out
from routers.public import _inject_seo_meta
from routers.schemas import OrganizationOut

router = APIRouter()

# Labels are here for the printed log and CSV; the pages have their own,
# translatable copy in static/js/storm-map.js.
KINDS = {
    "tornado":  {"label": "Tornado / funnel cloud", "unit": None, "details": {"tornado": "Tornado", "funnel_cloud": "Funnel cloud", "wall_cloud": "Wall cloud"}},
    "hail":     {"label": "Hail", "unit": "in", "max": 12, "details": {}},
    "wind":     {"label": "Wind", "unit": "mph", "max": 300, "details": {"gust": "Gust", "sustained": "Sustained"}},
    "flooding": {"label": "Flooding", "unit": None, "details": {"rising": "Water rising", "road": "Over a road", "buildings": "In buildings"}},
    "rain":     {"label": "Heavy rain", "unit": "in", "max": 60, "details": {"last_hour": "In the last hour", "last_24h": "In the last 24 hours", "storm_total": "Storm total"}},
    "snow_ice": {"label": "Snow / ice", "unit": "in", "max": 200, "details": {"snow": "Snow", "ice": "Ice", "sleet": "Sleet"}},
    "damage":   {"label": "Damage", "unit": None, "details": {"trees": "Trees down", "power_lines": "Power lines down", "building": "Building damage"}},
    "power_out": {"label": "Power out", "unit": None, "details": {"building": "One building", "neighborhood": "Neighborhood", "wide_area": "Town or wider area"}},
    "other":    {"label": "Other", "unit": None, "details": {}},
}

# The public map point is moved to the middle of a square this many degrees
# across, which puts it within about a mile. Always the same square for the
# same point, so several reports from one house can't be averaged.
PUBLIC_GRID = 0.02


class StormReportIn(BaseModel):
    callsign: str = Field(min_length=1, max_length=20)
    name: Optional[str] = Field(None, max_length=100)
    trained: bool = False
    kind: str
    detail: Optional[str] = None
    amount: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    measured: bool = False
    description: Optional[str] = Field(None, max_length=500)
    place: str = Field(min_length=1, max_length=200)
    exact_location: Optional[str] = Field(None, max_length=300)
    lat: Optional[float] = Field(None, ge=-90, le=90)
    lon: Optional[float] = Field(None, ge=-180, le=180)
    point_rough: bool = False
    notes: Optional[str] = Field(None, max_length=2000)
    urgent: bool = False
    observed_at: Optional[datetime] = None   # none = now

    @field_validator("callsign", "name", "description", "place", "exact_location", "notes", "detail", mode="before")
    @classmethod
    def trimmed(cls, v):
        return (v.strip() or None) if isinstance(v, str) else v

    @field_validator("observed_at")
    @classmethod
    def with_time_zone(cls, v):
        return v.replace(tzinfo=timezone.utc) if v and v.tzinfo is None else v

    @model_validator(mode="after")
    def fits_its_kind(self):
        kind = KINDS.get(self.kind)
        if not kind:
            raise ValueError("Unknown kind of report")
        if self.detail and self.detail not in kind["details"]:
            raise ValueError("That detail doesn't go with this kind of report")
        if not kind["unit"]:
            self.amount = None
        elif self.amount and self.amount > kind["max"]:
            raise ValueError(f"{self.amount:g} {kind['unit']} is more than is possible; check the number")
        if self.amount is None:
            self.measured = False
        if (self.lat is None) != (self.lon is None):
            raise ValueError("Latitude and longitude go together")
        self.point_rough = self.point_rough and self.lat is not None
        self.callsign = self.callsign.upper()
        return self


class StormReportCreate(StormReportIn):
    client_ref: Optional[str] = Field(None, max_length=40)
    publish: bool = False   # straight away, in the same request


class StormReportStatus(BaseModel):
    """Only what's sent changes."""
    published: Optional[bool] = None
    withdrawn: Optional[bool] = None
    cleared: Optional[bool] = None
    cleared_by: Optional[str] = Field(None, max_length=20)     # these two only count with cleared=true
    cleared_note: Optional[str] = Field(None, max_length=300)
    passed_to_nws: Optional[bool] = None


class StormReportOut(BaseModel):
    id: int
    session_id: int
    callsign: str
    name: Optional[str]
    trained: bool
    kind: str
    detail: Optional[str]
    amount: Optional[float]
    measured: bool
    description: Optional[str]
    place: str
    exact_location: Optional[str]
    lat: Optional[float]
    lon: Optional[float]
    point_rough: bool
    notes: Optional[str]
    urgent: bool
    observed_at: datetime
    nws_at: Optional[datetime]
    published_at: Optional[datetime]
    withdrawn_at: Optional[datetime]
    cleared_at: Optional[datetime]
    cleared_by: Optional[str]
    cleared_note: Optional[str]
    created_at: datetime
    updated_at: Optional[datetime]

    model_config = {"from_attributes": True}


def _seen_at(value: Optional[datetime]) -> datetime:
    now = utcnow()
    if value and value > now + timedelta(minutes=10):
        raise HTTPException(400, "The time it was seen is in the future")
    return min(value, now) if value else now


def _changed_since_nws(report: StormReport) -> bool:
    return bool(report.nws_at) and any(t and t > report.nws_at for t in (report.updated_at, report.cleared_at))


async def _get_report(report_id: int, user: User, db: AsyncSession) -> StormReport:
    report = (await db.execute(select(StormReport).filter(StormReport.id == report_id))).scalar_one_or_none()
    if not report:
        raise HTTPException(404, "Report not found")
    await _get_session_for_user(report.session_id, user, db)
    return report


async def session_storm_reports(session_id: int, db: AsyncSession) -> list[StormReport]:
    return (await db.execute(
        select(StormReport).filter(StormReport.session_id == session_id).order_by(StormReport.observed_at.desc(), StormReport.id.desc())
    )).scalars().all()


def describe(report: StormReport) -> str:
    """The kind, detail and amount as one line, for the printed log and CSV."""
    kind = KINDS.get(report.kind, KINDS["other"])
    parts = [kind["label"]]
    if report.detail:
        parts.append(kind["details"].get(report.detail, report.detail))
    if report.amount is not None:
        parts.append(f"{report.amount:g} {kind['unit']} ({'measured' if report.measured else 'estimated'})")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Net control
# ---------------------------------------------------------------------------

@router.get("/sessions/{session_id}/storm-reports", response_model=list[StormReportOut])
async def list_storm_reports(session_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _get_session_for_user(session_id, current_user, db)
    return await session_storm_reports(session_id, db)


@router.post("/sessions/{session_id}/storm-reports", response_model=StormReportOut, status_code=201)
async def create_storm_report(session_id: int, data: StormReportCreate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    session = await _get_session_for_user(session_id, current_user, db)
    net = (await db.execute(select(Net).filter(Net.id == session.net_id))).scalar_one()
    if not net.storm_watch:
        raise HTTPException(400, "Storm Watch isn't turned on for this net")
    already = select(StormReport).filter(StormReport.session_id == session_id, StormReport.client_ref == data.client_ref)
    if data.client_ref and (sent_before := (await db.execute(already)).scalar_one_or_none()):
        return sent_before
    if session.is_offline_locked if session.is_offline else session.ended_at is not None:
        raise HTTPException(400, "Session has ended")
    values = data.model_dump(exclude={"publish"})
    # A net logged afterwards happened when it says it did, not now.
    values["observed_at"] = _seen_at(data.observed_at or (session.started_at if session.is_offline else None))
    report = StormReport(session_id=session_id, **values)
    if data.publish or net.storm_auto_publish:
        report.published_at = utcnow()
    db.add(report)
    try:
        await db.commit()
    except IntegrityError:   # the same one, sent twice at once
        await db.rollback()
        return (await db.execute(already)).scalar_one()
    await db.refresh(report)
    return report


@router.put("/storm-reports/{report_id}", response_model=StormReportOut)
async def correct_storm_report(report_id: int, data: StormReportIn, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """A published report stays published, so the public page shows the correction."""
    report = await _get_report(report_id, current_user, db)
    values = data.model_dump()
    values["observed_at"] = _seen_at(data.observed_at) if data.observed_at else report.observed_at
    for field, value in values.items():
        setattr(report, field, value)
    report.updated_at = utcnow()
    await db.commit()
    await db.refresh(report)
    return report


@router.patch("/storm-reports/{report_id}/status", response_model=StormReportOut)
async def set_storm_report_status(report_id: int, data: StormReportStatus, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Publish or take down, withdraw or bring back, passed to the Weather
    Service or not. Withdrawing also takes it down, and bringing it back
    doesn't publish it again. Cleared means it's over: it stays public, marked
    as cleared. Works after the session has ended too."""
    report = await _get_report(report_id, current_user, db)
    now = utcnow()
    if data.withdrawn is not None:
        report.withdrawn_at = (report.withdrawn_at or now) if data.withdrawn else None
        if data.withdrawn:
            report.published_at = None
    if data.published is not None:
        if data.published and report.withdrawn_at:
            raise HTTPException(400, "This report was withdrawn; bring it back first")
        report.published_at = (report.published_at or now) if data.published else None
    if data.cleared is not None:
        if data.cleared and report.withdrawn_at:
            raise HTTPException(400, "This report was withdrawn; bring it back first")
        report.cleared_at = (report.cleared_at or now) if data.cleared else None
        report.cleared_by = ((data.cleared_by or "").strip().upper() or None) if data.cleared else None
        report.cleared_note = ((data.cleared_note or "").strip() or None) if data.cleared else None
    if data.passed_to_nws is not None:
        # Passing on a correction, or that it's over, counts as passing it again.
        report.nws_at = (now if not report.nws_at or _changed_since_nws(report) else report.nws_at) if data.passed_to_nws else None
    await db.commit()
    await db.refresh(report)
    return report


class PlaceToFind(BaseModel):
    text: str = Field(max_length=300)
    lat: Optional[float] = Field(None, ge=-90, le=90)      # the middle of the map, if it shows an area worth searching
    lon: Optional[float] = Field(None, ge=-180, le=180)
    coordinates_only: bool = False   # read it if it's coordinates or a grid square, and send it nowhere


class FoundPlace(BaseModel):
    lat: float
    lon: float
    label: str
    rough: bool   # the middle of a town or somewhere along a road, not the spot


class FoundPlaces(BaseModel):
    places: list[FoundPlace]
    anywhere: bool = False      # nothing says which part of the country to look in, so these are guesses
    unavailable: bool = False   # the search didn't answer, which isn't the same as finding nothing


class MapArea(BaseModel):
    west: float
    south: float
    east: float
    north: float


async def _net_area(net: Net) -> Optional[dict]:
    try:
        return await storm_places.area_of(net.region, net.state)
    except storm_places.Unreachable:
        return None


@router.get("/nets/{net_id}/storm-area", response_model=Optional[MapArea])
async def storm_area(net_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The net's own county or region, for a map that has nowhere to start."""
    area = await _net_area(await _get_net_for_user(net_id, current_user, db))
    return dict(zip(("west", "south", "east", "north"), area["box"])) if area else None


# POST, so that what was typed doesn't end up in the web server's log.
@router.post("/nets/{net_id}/storm-places", response_model=FoundPlaces)
@limiter.limit("60/minute")
async def find_storm_place(request: Request, net_id: int, data: PlaceToFind, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Where on the map what a station said is likely to be."""
    net = await _get_net_for_user(net_id, current_user, db)
    if not net.storm_watch:
        raise HTTPException(400, "Storm Watch isn't turned on for this net")
    if data.coordinates_only:
        point = storm_places.read_coordinates(data.text)
        return FoundPlaces(places=[point] if point else [])
    area = await _net_area(net)
    if data.lat is not None and data.lon is not None:
        here = {"lat": round(data.lat, 1), "lon": round(data.lon, 1)}   # rounded, so a nudged map doesn't search again
        if not area:
            area = {**here, "box": storm_places.box_around(here, 70)}
        elif storm_places.inside(here, area["box"]):
            area = {**area, **here}
    try:
        return FoundPlaces(places=await storm_places.locate(data.text, area), anywhere=not area)
    except storm_places.Unreachable:
        return FoundPlaces(places=[], unavailable=True)


# The form the Weather Service's own office pages link to.
NWS_FORM = "https://public-partnerservices.nws.noaa.gov/ui/sasr/"


class WeatherServiceText(BaseModel):
    text: str
    url: str


@router.get("/storm-reports/{report_id}/weather-service", response_model=WeatherServiceText)
async def weather_service_text(report_id: int, tz: str = "UTC", current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The report written out to paste into the Weather Service's form or an
    email. In English whatever language the page is in. Net control's own
    notes stay out of it."""
    report = await _get_report(report_id, current_user, db)
    net = (await db.execute(select(Net).join(NetSession, NetSession.net_id == Net.id).filter(NetSession.id == report.session_id))).scalar_one()
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = timezone.utc
    when = lambda d: f"{d.astimezone(zone).strftime('%b %-d, %Y, %-I:%M %p %Z')} ({d.astimezone(timezone.utc).strftime('%H:%M')} UTC)"  # noqa: E731
    if report.withdrawn_at:
        title = "WITHDRAWN: PLEASE DISREGARD THIS REPORT"
    elif report.cleared_at:
        title = "CLEARED: this report is over"
    elif _changed_since_nws(report):
        title = "UPDATE to a report sent earlier"
    else:
        title = "NEW STORM REPORT"
    lines = [title + (" (URGENT)" if report.urgent and not report.cleared_at and not report.withdrawn_at else ""), "", f"What: {describe(report)}"]
    if report.description:
        lines.append(f"Details: {report.description}")
    lines += [f"Seen: {when(report.observed_at)}", f"Where: {report.place}"]
    if report.exact_location:
        lines.append(f"Exact location: {report.exact_location}")
    if report.lat is not None:
        lines.append(f"Map point: about {report.lat:.2f}, {report.lon:.2f} (approximate)" if report.point_rough else f"Map point: {report.lat:.4f}, {report.lon:.4f}")
    if report.cleared_at:
        lines.append(f"Cleared: {when(report.cleared_at)}" + (f". {report.cleared_note}" if report.cleared_note else ""))
    lines.append(f"Reported by: {report.callsign} ({'trained spotter' if report.trained else 'radio operator'}), by radio to {net.name}" + (f" on {net.frequency}" if net.frequency else ""))
    return WeatherServiceText(text="\n".join(lines), url=net.storm_report_url or NWS_FORM)


def _csv_safe(value) -> str:
    """Spreadsheets run a cell that starts like a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not isinstance(value, (int, float)) else text


@router.get("/sessions/{session_id}/storm-reports/export")
async def export_storm_reports(session_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _get_session_for_user(session_id, current_user, db)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Seen At", "Report", "Urgent", "Description", "Place", "Exact Location", "Latitude", "Longitude", "Callsign", "Name",
                     "Trained Spotter", "Notes", "Received At", "Passed To Weather Service At", "Published At", "Withdrawn At",
                     "Cleared At", "Cleared By", "Cleared Note", "Point Is Approximate"])
    when = lambda d: d.isoformat() if d else ""  # noqa: E731
    for r in reversed(await session_storm_reports(session_id, db)):
        writer.writerow([_csv_safe(v) for v in (
            when(r.observed_at), describe(r), "Yes" if r.urgent else "", r.description, r.place, r.exact_location, r.lat, r.lon, r.callsign, r.name,
            "Yes" if r.trained else "", r.notes, when(r.created_at), when(r.nws_at), when(r.published_at), when(r.withdrawn_at),
            when(r.cleared_at), r.cleared_by, r.cleared_note, "Yes" if r.point_rough else "")])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="storm_reports_{session_id}.csv"'})


# ---------------------------------------------------------------------------
# Public page
# ---------------------------------------------------------------------------

def _to_public(report: StormReport, net: Net) -> dict:
    exact = net.storm_exact_location
    blur = lambda v: round((v // PUBLIC_GRID + 0.5) * PUBLIC_GRID, 4)  # noqa: E731
    lat, lon = report.lat, report.lon
    if lat is not None and not exact:
        lat, lon = blur(lat), blur(lon)
    return {
        "id": report.id,
        "net_name": net.name,
        "kind": report.kind,
        "detail": report.detail,
        "amount": report.amount,
        "measured": report.measured,
        "description": report.description,
        "place": report.place,
        "exact_location": report.exact_location if exact else None,
        "lat": lat,
        "lon": lon,
        "approximate": not exact or report.point_rough,
        "callsign": report.callsign if net.storm_show_callsign else None,
        "trained": report.trained,
        "urgent": report.urgent,
        "observed_at": report.observed_at.isoformat(),
        "cleared_at": report.cleared_at.isoformat() if report.cleared_at else None,
        "cleared_note": report.cleared_note,
        "corrected": bool(report.updated_at and report.published_at and report.updated_at > report.published_at),
    }


@router.get("/public/storm-reports")
async def public_storm_reports(org: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """One organization's published reports, no sign-in needed. Like
    /public/active, not limited to nets in the public directory: publishing a
    report is what makes it public."""
    org_row = (await db.execute(select(Organization).filter(Organization.slug == (org or "default")))).scalar_one_or_none()
    if not org_row:
        raise HTTPException(404, "Organization not found")
    storm_nets = (await db.execute(select(Net).filter(Net.org_id == org_row.id, Net.storm_watch == True))).scalars().all()  # noqa: E712
    now = utcnow()
    live, reports = [], []
    for net in storm_nets:
        sessions = (await db.execute(select(NetSession.id, NetSession.ended_at).filter(
            NetSession.net_id == net.id,
            or_(NetSession.ended_at == None, NetSession.ended_at > now - timedelta(hours=net.storm_public_hours)),  # noqa: E711
        ))).all()
        if any(s.ended_at is None for s in sessions):
            live.append({"net_name": net.name, "frequency": net.frequency})
        if sessions:
            reports += [_to_public(r, net) for r in (await db.execute(select(StormReport).filter(
                StormReport.session_id.in_([s.id for s in sessions]),
                StormReport.published_at != None, StormReport.withdrawn_at == None,  # noqa: E711
            ))).scalars().all()]
    reports.sort(key=lambda r: (r["observed_at"], r["id"]), reverse=True)
    return {"org_name": org_row.name, "live_nets": live, "reports": reports[:500]}


@router.get("/public/storm-organizations", response_model=list[OrganizationOut])
async def public_storm_organizations(db: AsyncSession = Depends(get_db)):
    """For the picker at bare /storm-reports: organizations with a Storm
    Watch net that is in the public directory."""
    orgs = (await db.execute(
        select(Organization).join(Net, Net.org_id == Organization.id)
        .filter(Net.public_listed == True, Net.storm_watch == True).distinct().order_by(Organization.name)  # noqa: E712
    )).scalars().all()
    return [_org_to_out(o) for o in orgs]


@router.get("/storm-reports", response_class=HTMLResponse, include_in_schema=False)
@router.get("/storm-reports/{org_slug}", response_class=HTMLResponse, include_in_schema=False)
async def public_storm_page(request: Request, org_slug: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    content = (STATIC_DIR.parent / "storm-reports.html").read_text(encoding="utf-8")
    if org_slug:
        org = (await db.execute(select(Organization).filter(Organization.slug == org_slug))).scalar_one_or_none()
        if org:
            content = _inject_seo_meta(
                content, title=f"Storm Reports — {org.name}",
                description=f"What radio operators with {org.name} are seeing in the current storm. Unconfirmed reports, not official warnings.",
                canonical_path=f"/storm-reports/{org_slug}", request=request)
    return HTMLResponse(content)
