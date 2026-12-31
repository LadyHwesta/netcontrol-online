"""
Running a net on paper: what a printed net script and roster need, and reading
a scan of the roster back into check-ins. The sheet itself is in paper_sheet.py;
the script is put together in the browser (static/js/paper.js), like the live one.
"""

import logging
import secrets
from datetime import datetime, time, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

import handwriting
import paper_sheet
from database import get_db
from models import (
    ActivationSchedule, Checkin, Net, NetControlShift, NetSchedule, NetSession, PaperRoster, StationRemark, StormShift,
    TacticalPosition, User, utcnow,
)
from net_dates import schedule_zone
from routers.checkins import CheckinCreate, CheckinImportError, CheckinImportResult, _create_checkin
from routers.deps import get_current_user, limiter
from routers.expected_stations import _suffix, qualifying_stations
from routers.helpers import _get_editable_net, _get_net_for_user, _get_session_for_user, _preferred_names_for_net
from routers.schedules import _duty_labels_for_session, _next_occurrences
from routers.tactical import _position_to_out

router = APIRouter()

KEEP_DAYS = 365                # how long a printed roster can still be scanned
MAX_FILE = 25 * 1024 * 1024
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # none that look alike


class PaperDate(BaseModel):
    starts_at: Optional[datetime]   # None for a net with no schedule
    timezone: Optional[str]
    duty: dict


@router.get("/nets/{net_id}/paper-dates", response_model=list[PaperDate])
async def paper_dates(net_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The net's next dates with who signed up for each, to fill in the script."""
    net = await _get_net_for_user(net_id, current_user, db)
    schedules = (await db.execute(select(NetSchedule).filter(NetSchedule.net_id == net_id))).scalars().all()
    slots = []
    for schedule in schedules:
        zone = schedule_zone(schedule)
        for day in _next_occurrences(schedule, 5):
            slots.append((datetime.combine(day, time.fromisoformat(schedule.start_time), tzinfo=zone), str(zone)))
    slots.sort(key=lambda slot: slot[0])
    moments = slots[:8] or [(None, None)]
    return [
        PaperDate(starts_at=starts_at, timezone=zone, duty=await _duty_labels_for_session(
            net, NetSession(net_id=net_id, started_at=starts_at or datetime.now(timezone.utc)), db))
        for starts_at, zone in moments
    ]


class PlannedShift(BaseModel):
    position: Optional[str]         # None for net control
    location: Optional[str] = None
    callsign: Optional[str] = None  # None: nobody has it yet
    name: Optional[str] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    on_now: bool = False
    up_next: bool = False


class ShiftPlan(BaseModel):
    schedule_id: Optional[int]      # a saved activation schedule; None for the session's or the net's own shifts
    name: Optional[str] = None
    shifts: list[PlannedShift]


def _same(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a and b) and a.upper() == b.upper()


async def _planned_shifts(net: Net, db: AsyncSession, session: Optional[NetSession] = None, schedule_id: Optional[int] = None) -> list[PlannedShift]:
    """Who has net control and each position, now and later: net control first,
    then the positions by name."""
    def mine(model):
        return model.activation_schedule_id == schedule_id if schedule_id else model.session_id == (session.id if session else -1)

    now = utcnow()
    names = await _preferred_names_for_net(net.id, db)
    positions = [await _position_to_out(p, db) for p in (await db.execute(select(TacticalPosition).filter(mine(TacticalPosition)))).scalars()]
    control = []
    if net.storm_watch and not schedule_id:
        for s in (await db.execute(select(StormShift).filter(StormShift.net_id == net.id, StormShift.ends_at > now).order_by(StormShift.starts_at))).scalars():
            control.append(PlannedShift(position=None, callsign=s.callsign, name=s.name, starts_at=s.starts_at, ends_at=s.ends_at))
    if not control:
        for s in (await db.execute(select(NetControlShift).filter(mine(NetControlShift)).order_by(NetControlShift.scheduled_start))).scalars():
            if control:
                control[-1].ends_at = s.scheduled_start
            control.append(PlannedShift(position=None, callsign=s.callsign, name=s.name, starts_at=s.scheduled_start))
    holder = next((p for p in positions if p.is_net_control and p.current_callsign), None)
    if holder:
        shift = next((s for s in control if _same(s.callsign, holder.current_callsign) and s.starts_at <= now), None)
        if shift:
            shift.on_now = True
        else:
            control.insert(0, PlannedShift(position=None, callsign=holder.current_callsign, name=holder.current_name, starts_at=holder.signed_on_at,
                                           ends_at=next((s.starts_at for s in control if s.starts_at > now), None), on_now=True))
    following = next((s for s in control if not s.on_now and (s.ends_at is None or s.ends_at > now)), None)
    if following:
        following.up_next = True

    posts = []
    for p in sorted((p for p in positions if not p.is_net_control), key=lambda p: p.tactical_callsign):
        place = {"position": p.tactical_callsign, "location": p.location}
        change = p.assigned_callsign and not _same(p.assigned_callsign, p.current_callsign)
        if p.current_callsign:
            posts.append(PlannedShift(**place, callsign=p.current_callsign, name=p.current_name, starts_at=p.signed_on_at,
                                      ends_at=p.scheduled_start if change else None, on_now=True))
        if change or not p.current_callsign:
            posts.append(PlannedShift(**place, callsign=p.assigned_callsign, name=p.assigned_name, starts_at=p.scheduled_start, up_next=True))
    for s in control + posts:
        if net.net_type != "gmrs":      # there a license is a whole family's
            s.name = names.get(s.callsign) or s.name
    return control + posts


@router.get("/nets/{net_id}/paper-plans", response_model=list[ShiftPlan])
async def paper_plans(net_id: int, session_id: Optional[int] = None, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The shifts there are to print: a session's own, or before a net, what is
    planned for it. Empty when nothing is."""
    net = await _get_net_for_user(net_id, current_user, db)
    if session_id:
        session = await _session_of(net, session_id, current_user, db)
        plans = [ShiftPlan(schedule_id=None, shifts=await _planned_shifts(net, db, session))]
    else:
        plans = [ShiftPlan(schedule_id=None, shifts=await _planned_shifts(net, db))]
        if net.is_ares:
            saved = (await db.execute(select(ActivationSchedule).filter(ActivationSchedule.net_id == net_id).order_by(ActivationSchedule.name))).scalars().all()
            plans += [ShiftPlan(schedule_id=s.id, name=s.name, shifts=await _planned_shifts(net, db, schedule_id=s.id)) for s in saved]
    return [p for p in plans if p.shifts]


async def _session_of(net: Net, session_id: int, user: User, db: AsyncSession) -> NetSession:
    session = await _get_session_for_user(session_id, user, db)
    if session.net_id != net.id:
        raise HTTPException(400, "That session belongs to a different net")
    return session


def _shift_stations(shifts: list[PlannedShift], gmrs: bool) -> list[dict]:
    """Each operator once, with what they are signed up for."""
    stations: dict[tuple, dict] = {}
    for s in shifts:
        if not s.callsign:
            continue
        call = s.callsign.upper()
        station = stations.setdefault((call, s.name) if gmrs else (call,), {"callsign": call, "name": s.name, "post": []})
        station["name"] = station["name"] or s.name
        post = s.position or "NET CONTROL"
        if post not in station["post"]:
            station["post"].append(post)
    return sorted(({**s, "post": ", ".join(s["post"])} for s in stations.values()), key=lambda s: _suffix(s["callsign"]))


class PaperRosterCreate(BaseModel):
    # Who is on it: the usual stations, those on shift now and next, everyone on
    # the shift schedule, or nobody.
    listing: Literal["regulars", "on_shift", "schedule", "blank"] = "regulars"
    schedule_id: Optional[int] = None           # a saved activation schedule, for "schedule"
    weeks: int = Field(4, ge=1, le=52)
    min_checkins: int = Field(2, ge=1)
    blank_rows: int = Field(12, ge=0, le=100)
    when: str = Field("", max_length=100)       # printed as given: the reader's own date format
    net_control: str = Field("", max_length=130)
    session_id: Optional[int] = None            # a net in progress
    checked_in: bool = True                     # who's already in is on it as well, ticked
    printed_at: str = Field("", max_length=40)  # the time now, as the reader writes it


class PaperRosterOut(BaseModel):
    code: str
    station_count: int
    checked_in: int = 0
    pages: list[str]    # one SVG each


async def _with_checkins(session: NetSession, net: Net, others: list[dict], db: AsyncSession) -> list[dict]:
    """The others and everyone checked in to the session, in one list."""
    names = await _preferred_names_for_net(net.id, db)
    here: dict[tuple, dict] = {}
    for c in (await db.execute(select(Checkin).filter(Checkin.session_id == session.id).order_by(Checkin.id))).scalars():
        name = names.get(c.callsign) or c.name
        # A GMRS license is shared by a family, so there each name is a station.
        # Otherwise somebody who also took a position is still one station.
        station = here.setdefault((c.callsign, name) if net.net_type == "gmrs" else (c.callsign,), {"callsign": c.callsign, "name": name, "in": True})
        station["name"] = station["name"] or name
        if c.has_traffic:
            station["traffic"] = True
    calls = {s["callsign"] for s in here.values()}
    missing = []
    for other in others:
        # Of a GMRS family, the one on the schedule may not be the one checked in.
        family = net.net_type == "gmrs" and "post" in other
        station = here.get((other["callsign"], other["name"]) if net.net_type == "gmrs" else (other["callsign"],))
        if station and "post" in other:
            station["post"] = other["post"]
        elif not station and (family or other["callsign"] not in calls):
            missing.append(other)
    return sorted([*here.values(), *missing], key=lambda s: _suffix(s["callsign"]))


@router.post("/nets/{net_id}/paper-rosters", response_model=PaperRosterOut, status_code=201)
async def create_paper_roster(net_id: int, data: PaperRosterCreate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    net = await _get_editable_net(net_id, current_user, db)   # same as Expected Stations
    session = await _session_of(net, data.session_id, current_user, db) if data.session_id else None
    stations = []
    if data.listing == "regulars":
        stations = [
            {"callsign": s.callsign, "name": s.name}
            for s in await qualifying_stations(net_id, data.weeks, data.min_checkins, db)
        ]
    elif data.listing != "blank":
        if data.schedule_id and not (await db.execute(select(ActivationSchedule.id).filter(
                ActivationSchedule.id == data.schedule_id, ActivationSchedule.net_id == net_id))).scalar():
            raise HTTPException(404, "Activation schedule not found")
        shifts = await _planned_shifts(net, db, session, data.schedule_id)
        stations = _shift_stations([s for s in shifts if data.listing == "schedule" or s.on_now or s.up_next], net.net_type == "gmrs")
    if session and data.checked_in:
        stations = await _with_checkins(session, net, stations, db)
    checked_in = sum(bool(s.get("in")) for s in stations)
    code = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
    await db.execute(delete(PaperRoster).where(
        PaperRoster.net_id == net_id, PaperRoster.created_at < datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)))
    db.add(PaperRoster(net_id=net_id, code=code, stations=stations, blank_rows=data.blank_rows))
    details = " · ".join(filter(None, [net.frequency, f"Net Control: {data.net_control}" if data.net_control else None]))
    pages = paper_sheet.draw(code, stations, data.blank_rows, net.name, data.when, details,
                             f"Printed ticks: checked in before {data.printed_at or 'this was printed'}." if checked_in else "")
    await db.commit()
    return PaperRosterOut(code=code, station_count=len(stations), checked_in=checked_in, pages=pages)


class ScannedLine(BaseModel):
    kind: str                         # "station" | "written"
    callsign: Optional[str] = None    # known for a station; a guess for a written line
    name: Optional[str] = None
    callsign_sure: bool = True        # for a guess: well ahead of any other
    name_on_file: bool = False        # from earlier check-ins, not from the paper
    notes: Optional[str] = None       # a guess
    checked_in: bool
    has_traffic: bool
    unsure: bool = False              # a faint mark: worth a look
    already_in: bool = False
    printed_in: bool = False          # the tick was printed, not made by hand
    printed_traffic: bool = False
    picture: Optional[str] = None     # the line as it was written
    notes_picture: Optional[str] = None


class ScanProblem(BaseModel):
    file: str
    reason: str


class ScanResult(BaseModel):
    lines: list[ScannedLine]
    pages_read: int
    missing_pages: list[int]
    problems: list[ScanProblem]


def _assert_takes_checkins(session: NetSession):
    if session.is_offline_locked if session.is_offline else session.ended_at is not None:
        raise HTTPException(400, "This session is closed, so check-ins can't be added. To add a net run on paper, use Log Past Net and scan the roster there.")


def _tidy(text: str) -> Optional[str]:
    """Names come in block capitals."""
    return (text.title() if len(text) > 2 and text.isupper() else text)[:100] or None


def _read_lines(pages, stations, layout, already_in, names: dict, gmrs: bool) -> list[ScannedLine]:
    """Every station on the pages read, and each blank line somebody wrote on.
    With two pictures of one page, a mark in either counts. names: the stations
    this net has had before."""
    lines: dict[tuple, ScannedLine] = {}
    try:
        reader = handwriting.Reader()
    except Exception:            # the pictures can still be typed in
        logging.getLogger("paper").exception("Handwriting can't be read")
        reader = None

    def written(page, number, edges):
        return page.writing(number, *edges) if reader else None

    for page in pages:
        for number, (kind, n) in enumerate(layout[page.number - 1]):
            if kind not in ("station", "blank"):
                continue
            seen = page.row(number)
            if kind == "blank" and not (seen["call_ink"] or seen["name_ink"] or seen["checked_in"]):
                continue
            line = ScannedLine(
                kind="station" if kind == "station" else "written",
                checked_in=seen["checked_in"] or kind == "blank",
                has_traffic=seen["traffic"], unsure=seen.get("unsure", False),
            )
            if kind == "station":
                line.callsign, line.name = stations[n]["callsign"], stations[n]["name"]
                line.already_in = line.callsign in already_in
                if stations[n].get("in"):
                    line.printed_in, line.checked_in = True, False
                if stations[n].get("traffic"):
                    line.printed_traffic, line.has_traffic = True, False
                if line.unsure:
                    line.picture = page.picture(number, 0, paper_sheet.CALL[1])
            else:
                line.picture = page.picture(number, 0, paper_sheet.NAME[1])
                call, name = written(page, number, paper_sheet.CALL), written(page, number, paper_sheet.NAME)
                if call is not None:
                    guess, line.callsign_sure = reader.callsign(call, names, gmrs)
                    line.callsign = guess or None
                    line.already_in = line.callsign_sure and guess in already_in
                if names.get(line.callsign):
                    line.name, line.name_on_file = names[line.callsign], True
                elif name is not None:
                    line.name = _tidy(reader.text(name))
            if seen["notes_ink"]:
                line.notes_picture = page.picture(number, *paper_sheet.NOTES)
                notes = written(page, number, paper_sheet.NOTES)
                line.notes = None if notes is None else reader.text(notes) or None
            earlier = lines.get((kind, n))
            if earlier:
                line.checked_in |= earlier.checked_in
                line.has_traffic |= earlier.has_traffic
                if not line.notes_picture:
                    line.notes_picture, line.notes = earlier.notes_picture, earlier.notes
                if earlier.callsign_sure and earlier.callsign and not line.callsign_sure:
                    line.callsign, line.callsign_sure, line.already_in = earlier.callsign, True, earlier.already_in
                    line.name, line.name_on_file, line.picture = earlier.name, earlier.name_on_file, earlier.picture
            lines[(kind, n)] = line
    return [lines[key] for key in sorted(lines, key=lambda k: (k[0] == "blank", k[1]))]


def _read_lines_in_turn(*args):
    with paper_sheet.one_at_a_time:
        return _read_lines(*args)


@router.post("/sessions/{session_id}/paper-scan", response_model=ScanResult)
@limiter.limit("20/minute")
async def scan_paper_roster(
    request: Request, session_id: int, files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Reads pictures of a printed roster. Saves nothing: the operator checks
    the result first, then it comes back through paper-checkins below."""
    session = await _get_session_for_user(session_id, current_user, db)
    _assert_takes_checkins(session)
    if len(files) > paper_sheet.MAX_PAGES:
        raise HTTPException(400, f"Choose up to {paper_sheet.MAX_PAGES} files at a time")
    contents = []
    for f in files:
        data = await f.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise HTTPException(400, f"{f.filename} is larger than 25 MB")
        contents.append((f.filename or "Picture", data))
    pages, problems = await run_in_threadpool(paper_sheet.read_files, contents)
    if not pages:
        raise HTTPException(400, " ".join(f"{p['file']} {p['reason']}." for p in problems))
    codes = {p.code for p in pages}
    if len(codes) > 1:
        raise HTTPException(400, "These pages are from different printed rosters. Scan one roster at a time.")
    roster = (await db.execute(select(PaperRoster).filter(
        PaperRoster.code == codes.pop(), PaperRoster.net_id == session.net_id))).scalar_one_or_none()
    if not roster:
        raise HTTPException(400, "This roster was printed for a different net, or more than a year ago.")
    layout = paper_sheet.layout(len(roster.stations), roster.blank_rows)
    pages = [p for p in pages if 1 <= p.number <= len(layout)]
    already_in = set((await db.execute(select(Checkin.callsign).filter(Checkin.session_id == session_id))).scalars())
    net = await db.get(Net, session.net_id)
    names = {}
    for callsign, name in (await db.execute(
            select(Checkin.callsign, Checkin.name).join(NetSession, Checkin.session_id == NetSession.id)
            .filter(NetSession.net_id == session.net_id).order_by(Checkin.id))).all():
        names[callsign] = name or names.get(callsign)
    names.update({r.callsign: r.preferred_name for r in (await db.execute(
        select(StationRemark).filter(StationRemark.net_id == session.net_id))).scalars() if r.preferred_name})
    lines = await run_in_threadpool(_read_lines_in_turn, pages, roster.stations, layout, already_in, names, net.net_type == "gmrs")
    read = {p.number for p in pages}
    return ScanResult(lines=lines, pages_read=len(read), problems=problems,
                      missing_pages=[n for n in range(1, len(layout) + 1) if n not in read])


class PaperUpdate(BaseModel):
    """What was written next to a station that's already checked in."""
    callsign: str = Field(max_length=12)
    name: Optional[str] = Field(None, max_length=100)     # which one, on a shared GMRS license
    has_traffic: bool = False
    comments: Optional[str] = Field(None, max_length=2000)


class PaperCheckins(BaseModel):
    checkins: list[CheckinCreate] = Field(max_length=500)
    updates: list[PaperUpdate] = Field([], max_length=500)


class PaperCheckinResult(CheckinImportResult):
    updated: int = 0


async def _add_to_checkin(session_id: int, data: PaperUpdate, db: AsyncSession) -> bool:
    found = (await db.execute(select(Checkin).filter(
        Checkin.session_id == session_id, func.upper(Checkin.callsign) == data.callsign.upper()).order_by(Checkin.id))).scalars().all()
    if not found:
        return False
    checkin = next((c for c in found if data.name and c.name == data.name), found[0])
    checkin.has_traffic = checkin.has_traffic or data.has_traffic
    note = (data.comments or "").strip()
    # Scanning the same page twice doesn't add it twice.
    if note and note not in (checkin.comments or ""):
        checkin.comments = f"{checkin.comments}; {note}" if checkin.comments else note
    await db.commit()
    return True


@router.post("/sessions/{session_id}/paper-checkins", response_model=PaperCheckinResult)
async def add_paper_checkins(session_id: int, data: PaperCheckins, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Adds the check-ins the operator confirmed. Like the CSV import, one that
    can't be added is reported and doesn't stop the others."""
    session = await _get_session_for_user(session_id, current_user, db)
    _assert_takes_checkins(session)
    net = (await db.execute(select(Net).filter(Net.id == session.net_id))).scalar_one()
    imported, errors = 0, []
    for number, checkin in enumerate(data.checkins, 1):
        if not checkin.callsign or len(checkin.callsign) > 12:
            errors.append(CheckinImportError(row=number, callsign=checkin.callsign, reason="Not a call sign"))
            continue
        checkin.name = (checkin.name or "").strip()[:100] or None
        try:
            await _create_checkin(session, net, checkin, db)
            imported += 1
        except HTTPException as e:
            errors.append(CheckinImportError(row=number, callsign=checkin.callsign, reason=str(e.detail)))
    updated = 0
    for number, change in enumerate(data.updates, len(data.checkins) + 1):
        if await _add_to_checkin(session_id, change, db):
            updated += 1
        else:
            errors.append(CheckinImportError(row=number, callsign=change.callsign, reason=f"{change.callsign} isn't checked in any more"))
    return PaperCheckinResult(imported=imported, updated=updated, skipped=len(errors), errors=errors)
