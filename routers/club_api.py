"""
What an organization's own Odoo may ask NetControl (its club_netcontrol app):
which net dates are open, signing its members up or off, and reports of nets
that have ended. NetControl keeps the only sign-up list, so the two can't
disagree. Odoo does keep a copy of the reports, to count people's check-ins.

Called server to server with the organization's connection key. Odoo names the
member by the same `subject` as in club_login.py, so it can only act for
people whose club account is connected, and only within this organization. The
member can do here exactly what they could do in NetControl itself.

Reports aren't for one member but for the club. Which nets they cover is the
organization's choice (OrganizationOdoo.report_nets) and then the net's own
(Net.odoo_reports). By default it's the ones shared with the whole
organization: nobody, not even its admins, sees the others here without being
given access.
"""

import logging
import secrets
from datetime import date, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import settings_store
from database import get_db
from models import (
    Checkin, ClubLogin, Net, NetControlSignup, NetSchedule, NetSession, NetShare, NetShareRole, Organization,
    OrganizationMembership, OrganizationOdoo, User,
)
from routers.deps import limiter
from routers.helpers import _preferred_names_for_net
from routers.schedules import SignupCreate, _add_signup, _duty_labels_for_session, _next_occurrences

router = APIRouter()
log = logging.getLogger("ham_net_tracker.club_api")

WEEKS = 8
REPORTS_AT_ONCE = 50


async def require_club(slug: str, request: Request, db: AsyncSession = Depends(get_db)) -> int:
    """The organization's id, once the key is right."""
    odoo = (await db.execute(
        select(OrganizationOdoo).join(Organization, Organization.id == OrganizationOdoo.org_id).filter(Organization.slug == slug)
    )).scalar_one_or_none()
    key = settings_store.decrypt(odoo.key) if odoo else None
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not key or not secrets.compare_digest(given.encode(), key.encode()):
        log.warning("Club request for %r with a wrong connection key", slug)
        raise HTTPException(401, "Wrong connection key")
    return odoo.org_id


async def _member(org_id: int, subject: str, db: AsyncSession) -> Optional[User]:
    """The connected account, if it may work in this organization right now."""
    return (await db.execute(
        select(User).join(ClubLogin, ClubLogin.user_id == User.id)
        .join(OrganizationMembership, (OrganizationMembership.user_id == User.id) & (OrganizationMembership.org_id == org_id))
        .filter(ClubLogin.org_id == org_id, ClubLogin.subject == subject, OrganizationMembership.approved == True,
                User.is_active == True, User.is_admin == False)
    )).scalar_one_or_none()


async def _require_member(org_id: int, subject: str, db: AsyncSession) -> User:
    user = await _member(org_id, subject, db)
    if not user:
        raise HTTPException(403, "Not connected")
    return user


async def _nets(org_id: int, user: User, db: AsyncSession) -> dict[int, tuple[Net, set[str]]]:
    """Nets here that `user` can see, and the roles they may sign up for: the
    rules of _get_editable_net and _get_net_for_role, without depending on
    which organization the person last had open in NetControl."""
    nets = (await db.execute(select(Net).filter(Net.org_id == org_id).order_by(Net.name))).scalars().all()
    rows = (await db.execute(
        select(NetShare.net_id, NetShare.can_edit, NetShareRole.role).join(Net, Net.id == NetShare.net_id)
        .outerjoin(NetShareRole, NetShareRole.net_share_id == NetShare.id)
        .filter(Net.org_id == org_id, (NetShare.user_id == user.id) | (NetShare.user_id == None))
    )).all()
    out = {}
    for net in nets:
        shares = [r for r in rows if r.net_id == net.id]
        if net.owner_id == user.id or any(r.can_edit for r in shares):
            roles = {"net_control", "broadcaster"}
        elif shares:
            roles = {"broadcaster"} if any(r.role == "broadcaster" for r in shares) else set()
        else:
            continue
        out[net.id] = (net, roles if net.has_broadcast else roles - {"broadcaster"})
    return out


class MemberRequest(BaseModel):
    subject: str


class DutyOut(BaseModel):
    role: Literal["net_control", "broadcaster"]
    label: str
    callsign: Optional[str] = None      # None: nobody yet
    name: Optional[str] = None
    signup_id: Optional[int] = None     # only for the member's own
    open: bool = False                  # the member can take it


class SlotOut(BaseModel):
    schedule_id: int
    net: str
    frequency: Optional[str] = None
    date: date
    time: str                           # "HH:MM", in `timezone`
    timezone: str
    duties: list[DutyOut]


class SlotsOut(BaseModel):
    connected: bool
    slots: list[SlotOut] = []


@router.post("/club/{slug}/slots", response_model=SlotsOut)
@limiter.limit("120/minute")
async def club_slots(request: Request, data: MemberRequest, org_id: int = Depends(require_club), db: AsyncSession = Depends(get_db)):
    """The next weeks of scheduled dates, as this member would see them."""
    user = await _member(org_id, data.subject, db)
    if not user:
        return SlotsOut(connected=False)
    nets = await _nets(org_id, user, db)
    schedules = (await db.execute(select(NetSchedule).filter(NetSchedule.net_id.in_(nets)))).scalars().all()
    dates = {s.id: _next_occurrences(s, WEEKS) for s in schedules}
    signups: dict[tuple, list[NetControlSignup]] = {}
    if schedules:
        for s in (await db.execute(select(NetControlSignup).filter(
            NetControlSignup.schedule_id.in_(dates), NetControlSignup.slot_date >= min(d[0] for d in dates.values()),
        ))).scalars().all():
            signups.setdefault((s.schedule_id, s.slot_date), []).append(s)

    slots = []
    for sched in schedules:
        net, roles = nets[sched.net_id]
        for day in dates[sched.id]:
            duties = []
            for role in ("net_control", "broadcaster") if net.has_broadcast else ("net_control",):
                taken = next((s for s in signups.get((sched.id, day), []) if s.role in (role, "both")), None)
                duties.append(DutyOut(
                    role=role, label="Net Control" if role == "net_control" else (net.broadcast_label or "Broadcaster"),
                    callsign=taken.callsign if taken else None, name=taken.name if taken else None,
                    signup_id=taken.id if taken and taken.user_id == user.id else None,
                    open=not taken and role in roles,
                ))
            slots.append(SlotOut(schedule_id=sched.id, net=net.name, frequency=net.frequency, date=day,
                                 time=sched.start_time, timezone=sched.timezone, duties=duties))
    slots.sort(key=lambda s: (s.date, s.time, s.net))
    return SlotsOut(connected=True, slots=slots)


class SignUpRequest(MemberRequest):
    schedule_id: int
    date: date
    role: Literal["net_control", "broadcaster"]


class SignedUpOut(BaseModel):
    signup_id: int


@router.post("/club/{slug}/signups", response_model=SignedUpOut, status_code=201)
@limiter.limit("60/minute")
async def club_sign_up(request: Request, data: SignUpRequest, org_id: int = Depends(require_club), db: AsyncSession = Depends(get_db)):
    user = await _require_member(org_id, data.subject, db)
    sched = (await db.execute(select(NetSchedule).filter(NetSchedule.id == data.schedule_id))).scalar_one_or_none()
    net, roles = (await _nets(org_id, user, db)).get(sched.net_id if sched else None, (None, set()))
    if not net:
        raise HTTPException(404, "Schedule not found")
    if data.role not in roles:
        raise HTTPException(403, "That role isn't open to this member on this net")
    if data.date not in _next_occurrences(sched, WEEKS):
        raise HTTPException(400, "That date isn't on the schedule")
    signup = await _add_signup(net, SignupCreate(
        schedule_id=sched.id, slot_date=data.date, role=data.role, name=user.name, email=user.email,
        callsign=(user.gmrs_callsign or user.callsign) if net.net_type == "gmrs" else user.callsign,
    ), user, db)
    return SignedUpOut(signup_id=signup.id)


class CancelRequest(MemberRequest):
    signup_id: int


@router.post("/club/{slug}/signups/cancel", status_code=204)
@limiter.limit("60/minute")
async def club_cancel(request: Request, data: CancelRequest, org_id: int = Depends(require_club), db: AsyncSession = Depends(get_db)):
    """Only the member's own. Already gone counts as done."""
    user = await _require_member(org_id, data.subject, db)
    signup = (await db.execute(
        select(NetControlSignup).join(Net, Net.id == NetControlSignup.net_id)
        .filter(NetControlSignup.id == data.signup_id, NetControlSignup.user_id == user.id, Net.org_id == org_id)
    )).scalar_one_or_none()
    if signup:
        await db.delete(signup)
        await db.commit()


def _finished_sessions(org_id: int, *what):
    """Ended, and for a net logged afterwards, closed: until then its
    check-ins are still being typed in."""
    shared = select(NetShare.net_id).filter(NetShare.user_id == None)
    by_default = (OrganizationOdoo.report_nets == "all") | ((OrganizationOdoo.report_nets == "shared") & Net.id.in_(shared))
    return (select(*what).select_from(NetSession).join(Net, Net.id == NetSession.net_id)
            .join(OrganizationOdoo, OrganizationOdoo.org_id == Net.org_id)
            .filter(Net.org_id == org_id, (Net.odoo_reports == "always") | ((Net.odoo_reports == "default") & by_default),
                    NetSession.ended_at.isnot(None),
                    (NetSession.is_offline == False) | (NetSession.is_offline_locked == True))
            .order_by(NetSession.id))


class FinishedOut(BaseModel):
    id: int
    started_at: datetime


@router.post("/club/{slug}/reports", response_model=list[FinishedOut])
@limiter.limit("60/minute")
async def club_reports(request: Request, org_id: int = Depends(require_club), db: AsyncSession = Depends(get_db)):
    """Every finished session there's a report for. Odoo compares this with
    what it has, then asks for the ones it needs."""
    rows = (await db.execute(_finished_sessions(org_id, NetSession.id, NetSession.started_at))).all()
    return [FinishedOut(id=r.id, started_at=r.started_at) for r in rows]


class ReportCheckinOut(BaseModel):
    id: int
    callsign: str
    name: Optional[str] = None
    checked_in_at: datetime
    signal_report: Optional[str] = None
    comments: Optional[str] = None
    has_traffic: bool
    is_first: bool


class ReportOut(BaseModel):
    id: int
    net_id: int
    net: str
    net_type: str
    frequency: Optional[str] = None
    title: Optional[str] = None
    notes: Optional[str] = None
    timezone: Optional[str] = None          # where the net is, going by its schedule
    started_at: datetime
    ended_at: Optional[datetime] = None     # None: logged afterwards, so not known
    is_activation: bool
    ncs_callsign: Optional[str] = None
    ncs_name: Optional[str] = None
    broadcaster_callsign: Optional[str] = None
    broadcaster_name: Optional[str] = None
    broadcast_label: Optional[str] = None
    checkins: list[ReportCheckinOut]


class ReportsRequest(BaseModel):
    ids: list[int] = Field(max_length=REPORTS_AT_ONCE)


@router.post("/club/{slug}/reports/details", response_model=list[ReportOut])
@limiter.limit("120/minute")
async def club_report_details(request: Request, data: ReportsRequest, org_id: int = Depends(require_club), db: AsyncSession = Depends(get_db)):
    """The reports themselves. An activation's comments and notes stay here,
    with its zones, positions and traffic: they can be about people in trouble."""
    rows = (await db.execute(_finished_sessions(org_id, NetSession, Net).filter(NetSession.id.in_(data.ids)))).all()
    checkins: dict[int, list[Checkin]] = {}
    for c in (await db.execute(
        select(Checkin).filter(Checkin.session_id.in_([s.id for s, _ in rows])).order_by(Checkin.checked_in_at, Checkin.id)
    )).scalars().all():
        checkins.setdefault(c.session_id, []).append(c)
    zones = dict((await db.execute(
        select(NetSchedule.net_id, NetSchedule.timezone).filter(NetSchedule.net_id.in_({net.id for _, net in rows})).order_by(NetSchedule.id.desc())
    )).all())
    names = {net_id: await _preferred_names_for_net(net_id, db) for net_id in {net.id for _, net in rows}}
    out = []
    for session, net in rows:
        duty = await _duty_labels_for_session(net, session, db)
        private = session.is_activation
        out.append(ReportOut(
            id=session.id, net_id=net.id, net=net.name, net_type=net.net_type, frequency=net.frequency,
            timezone=zones.get(net.id), title=session.name, notes=None if private else session.notes,
            started_at=session.started_at, ended_at=None if session.is_offline else session.ended_at, is_activation=session.is_activation,
            **{k: duty[k] for k in ("ncs_callsign", "ncs_name", "broadcaster_callsign", "broadcaster_name", "broadcast_label")},
            checkins=[ReportCheckinOut(
                id=c.id, callsign=c.callsign, name=names[net.id].get(c.callsign, c.name), checked_in_at=c.checked_in_at,
                signal_report=c.signal_report, comments=None if private else c.comments,
                has_traffic=c.has_traffic, is_first=c.is_first_checkin,
            ) for c in checkins.get(session.id, [])],
        ))
    return out
