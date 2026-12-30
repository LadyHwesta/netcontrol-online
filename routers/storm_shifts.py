"""
Storm Watch nets: the times net control operators are needed, and who has
signed up for each.

The shifts belong to the net, not to a session, so people can sign up before
the storm and a second session carries on with the same list. Anyone who can
open the net may take an open shift and give their own back. Someone with edit
rights, and whoever is net control right now, may change any of them.

Who actually had net control, and when, is on the Net Control position
(routers/tactical.py) as in an activation. take_shift() keeps this list in
step with it.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models import Checkin, Net, NetSession, StormShift, TacticalPosition, User, utcnow
from routers.deps import get_current_user
from routers.helpers import _get_editable_net, _get_net_for_user

router = APIRouter()

MAX_SHIFTS = 60                       # made in one go
EARLY = timedelta(minutes=30)         # a shift can be started this long before its time


class ShiftTimes(BaseModel):
    starts_at: datetime
    ends_at: datetime

    @field_validator("starts_at", "ends_at")
    @classmethod
    def with_time_zone(cls, v):
        return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v

    @model_validator(mode="after")
    def in_order(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("The end has to be after the start")
        if self.ends_at - self.starts_at > timedelta(days=14):
            raise ValueError("That's more than 14 days")
        return self


class ShiftsCreate(ShiftTimes):
    minutes: int = Field(ge=15, le=1440)   # length of each; the last one may be shorter


class ShiftUpdate(ShiftTimes):
    callsign: Optional[str] = Field(None, max_length=20)   # none = open again
    name: Optional[str] = Field(None, max_length=100)

    @field_validator("callsign", "name", mode="before")
    @classmethod
    def trimmed(cls, v):
        return (v.strip() or None) if isinstance(v, str) else v


class ShiftOut(BaseModel):
    id: int
    starts_at: datetime
    ends_at: datetime
    callsign: Optional[str]
    name: Optional[str]
    signed_on_at: Optional[datetime]
    mine: bool = False

    model_config = {"from_attributes": True}


class ShiftList(BaseModel):
    can_manage: bool
    callsign: str      # what signing up would put down
    shifts: list[ShiftOut]


def _own_callsigns(user: User) -> set[str]:
    return {c.upper() for c in (user.callsign, user.gmrs_callsign) if c}


async def is_net_control_now(net_id: int, user: User, db: AsyncSession) -> bool:
    """Whether the user is signed on as net control of a Storm Watch net that's on the air."""
    current = (await db.execute(
        select(Checkin.callsign)
        .join(TacticalPosition, TacticalPosition.id == Checkin.tactical_position_id)
        .join(NetSession, NetSession.id == TacticalPosition.session_id)
        .join(Net, Net.id == NetSession.net_id)
        .filter(Net.id == net_id, Net.storm_watch == True, NetSession.ended_at.is_(None),  # noqa: E712
                TacticalPosition.is_net_control == True, Checkin.signed_off_at.is_(None))  # noqa: E712
    )).scalars().all()
    return bool({c.upper() for c in current} & _own_callsigns(user))


async def _can_manage(net_id: int, user: User, db: AsyncSession) -> bool:
    try:
        await _get_editable_net(net_id, user, db)
        return True
    except HTTPException:
        return await is_net_control_now(net_id, user, db)


async def _storm_net(net_id: int, user: User, db: AsyncSession, manage: bool = False) -> Net:
    net = await _get_net_for_user(net_id, user, db)
    if not net.storm_watch:
        raise HTTPException(400, "Storm Watch isn't turned on for this net")
    if manage and not await _can_manage(net_id, user, db):
        raise HTTPException(403, "Only the current net control, or someone who can edit this net, can change the shifts")
    return net


async def _shift(shift_id: int, user: User, db: AsyncSession, manage: bool = False) -> tuple[StormShift, Net]:
    shift = (await db.execute(select(StormShift).filter(StormShift.id == shift_id))).scalar_one_or_none()
    if not shift:
        raise HTTPException(404, "Shift not found")
    return shift, await _storm_net(shift.net_id, user, db, manage)


async def _no_overlap(net_id: int, times: ShiftTimes, db: AsyncSession, but: Optional[int] = None) -> None:
    query = select(StormShift.id).filter(
        StormShift.net_id == net_id, StormShift.starts_at < times.ends_at, StormShift.ends_at > times.starts_at)
    if but:
        query = query.filter(StormShift.id != but)
    if (await db.execute(query.limit(1))).scalar():
        raise HTTPException(409, "Those times overlap a shift that's already on the schedule")


def _out(shift: StormShift, user: User) -> ShiftOut:
    out = ShiftOut.model_validate(shift)
    out.mine = (shift.callsign or "").upper() in _own_callsigns(user)
    return out


@router.get("/nets/{net_id}/storm-shifts", response_model=ShiftList)
async def list_shifts(net_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The ones that aren't over yet."""
    net = await _storm_net(net_id, current_user, db)
    shifts = (await db.execute(
        select(StormShift).filter(StormShift.net_id == net_id, StormShift.ends_at > utcnow()).order_by(StormShift.starts_at)
    )).scalars().all()
    return ShiftList(can_manage=await _can_manage(net_id, current_user, db), callsign=_signs_up_as(net, current_user),
                     shifts=[_out(s, current_user) for s in shifts])


def _signs_up_as(net: Net, user: User) -> str:
    return (net.net_type == "gmrs" and user.gmrs_callsign) or user.callsign


@router.post("/nets/{net_id}/storm-shifts", response_model=list[ShiftOut], status_code=201)
async def create_shifts(net_id: int, data: ShiftsCreate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Splits the whole time into open shifts."""
    await _storm_net(net_id, current_user, db, manage=True)
    if data.ends_at <= utcnow():
        raise HTTPException(400, "That time is already over")
    length = timedelta(minutes=data.minutes)
    if (data.ends_at - data.starts_at) / length > MAX_SHIFTS:
        raise HTTPException(400, f"That's more than {MAX_SHIFTS} shifts; make them longer or add fewer days at a time")
    await _no_overlap(net_id, data, db)
    shifts, start = [], data.starts_at
    while start < data.ends_at:
        end = min(start + length, data.ends_at)
        shifts.append(StormShift(net_id=net_id, starts_at=start, ends_at=end))
        start = end
    db.add_all(shifts)
    await db.commit()
    for s in shifts:
        await db.refresh(s)
    return [_out(s, current_user) for s in shifts]


@router.put("/storm-shifts/{shift_id}", response_model=ShiftOut)
async def change_shift(shift_id: int, data: ShiftUpdate, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    shift, net = await _shift(shift_id, current_user, db, manage=True)
    await _no_overlap(net.id, data, db, but=shift.id)
    callsign = data.callsign.upper() if data.callsign else None
    if (callsign, data.starts_at) != (shift.callsign, shift.starts_at):
        shift.reminder_sent_at = None   # someone else, or another time, to remind about
    if callsign != shift.callsign:
        shift.signed_on_at = None
    shift.callsign, shift.name = callsign, data.name if callsign else None
    shift.starts_at, shift.ends_at = data.starts_at, data.ends_at
    await db.commit()
    await db.refresh(shift)
    return _out(shift, current_user)


@router.delete("/storm-shifts/{shift_id}", status_code=204)
async def delete_shift(shift_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    shift, _ = await _shift(shift_id, current_user, db, manage=True)
    await db.delete(shift)
    await db.commit()


@router.post("/storm-shifts/{shift_id}/sign-up", response_model=ShiftOut)
async def sign_up(shift_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    shift, net = await _shift(shift_id, current_user, db)
    if shift.ends_at <= utcnow():
        raise HTTPException(400, "This shift is already over")
    # In one step, so two people pressing at once can't both get it.
    taken = await db.execute(update(StormShift).where(StormShift.id == shift.id, StormShift.callsign.is_(None)).values(
        callsign=_signs_up_as(net, current_user).upper(), name=current_user.name, reminder_sent_at=None))
    await db.commit()
    await db.refresh(shift)
    if not taken.rowcount:
        raise HTTPException(409, f"{shift.callsign} already has this shift")
    return _out(shift, current_user)


@router.delete("/storm-shifts/{shift_id}/sign-up", response_model=ShiftOut)
async def give_back(shift_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    shift, _ = await _shift(shift_id, current_user, db)
    if (shift.callsign or "").upper() not in _own_callsigns(current_user):
        raise HTTPException(403, "This isn't your shift")
    if shift.signed_on_at:
        raise HTTPException(400, "You're net control on this shift; hand it off instead")
    shift.callsign = shift.name = shift.reminder_sent_at = None
    await db.commit()
    await db.refresh(shift)
    return _out(shift, current_user)


# ---------------------------------------------------------------------------
# For whoever signs someone on as net control
# ---------------------------------------------------------------------------

async def _shifts_around_now(net_id: int, db: AsyncSession) -> list[StormShift]:
    now = utcnow()
    return (await db.execute(select(StormShift).filter(
        StormShift.net_id == net_id, StormShift.ends_at > now, StormShift.starts_at <= now + EARLY,
    ).order_by(StormShift.starts_at))).scalars().all()


async def scheduled_now(net_id: int, db: AsyncSession) -> Optional[StormShift]:
    """The shift of whoever should start the net."""
    return next((s for s in await _shifts_around_now(net_id, db) if s.callsign and not s.signed_on_at), None)


async def take_shift(net_id: int, callsign: str, name: Optional[str], db: AsyncSession) -> None:
    """Someone has just become net control: put them on the shift that fits.
    Their own first, then one nobody has, then the one that's running, whose
    operator they're standing in for. The next operator's shift is never
    taken from them early. Doesn't commit."""
    callsign = callsign.upper()
    around = await _shifts_around_now(net_id, db)
    now = utcnow()
    shift = (
        next((s for s in around if (s.callsign or "").upper() == callsign), None)
        or next((s for s in around if not s.callsign), None)
        or next((s for s in reversed(around) if s.starts_at <= now), None)
    )
    if shift:
        shift.callsign, shift.name, shift.signed_on_at = callsign, name, now
