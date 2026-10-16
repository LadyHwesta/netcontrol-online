"""
POCSAG paging via DAPNET (issue follow-up) — lets a net operator send a
short alert to members' physical pagers, for members who aren't reachable
over DMR/the net itself. Credentials are org-level (routers/orgs.py's
GET/PUT /orgs/{id}/dapnet-credentials, one DAPNET login shared by every net
in the org, same reasoning as aprs_fi_api_key); the sending UI is net-scoped
(reached from within a net session, like Expected Stations), gated at the
same _get_editable_net trust level that panel already requires.

Recipients are limited to org members who've self-reported holding their
own DAPNET account + physical pager (User.has_dapnet_pager) -- this app has
no way to verify that independently (DAPNET accounts are a separate,
manually-approved registration at hampager.de), so blindly paging every
callsign on file would mostly go nowhere.
"""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import dapnet_client
from database import get_db
from models import DapnetPageLog, Organization, OrganizationMembership, User
from routers.deps import get_current_user
from routers.helpers import _get_editable_net
from routers.orgs import require_org_admin

router = APIRouter()


class EligiblePager(BaseModel):
    callsign: str
    name: str


@router.get("/nets/{net_id}/page/eligible", response_model=list[EligiblePager])
async def list_eligible_pagers(
    net_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Org members who've opted in (has_dapnet_pager) -- the paging panel's
    roster. Same editable-net gate the Expected Stations panel already uses."""
    net = await _get_editable_net(net_id, current_user, db)
    rows = (await db.execute(
        select(User.callsign, User.name)
        .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
        .filter(
            OrganizationMembership.org_id == net.org_id,
            OrganizationMembership.approved == True,
            User.has_dapnet_pager == True,
        )
        .order_by(User.callsign)
    )).all()
    return [EligiblePager(callsign=r.callsign, name=r.name) for r in rows]


class DapnetSendIn(BaseModel):
    callsigns: list[str]
    text: str
    emergency: bool = False


class DapnetSendOut(BaseModel):
    sent_to: list[str]


@router.post("/nets/{net_id}/page", response_model=DapnetSendOut)
async def send_dapnet_page(
    net_id: int,
    data: DapnetSendIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    net = await _get_editable_net(net_id, current_user, db)
    org = (await db.execute(select(Organization).filter(Organization.id == net.org_id))).scalar_one_or_none()
    if not org or not org.dapnet_login or not org.dapnet_password:
        raise HTTPException(400, "DAPNET paging is not configured for this organization")

    callsigns = [c.strip().upper() for c in data.callsigns if c.strip()]
    if not callsigns:
        raise HTTPException(400, "At least one recipient callsign is required")
    text = data.text.strip()
    if not text:
        raise HTTPException(400, "Message text is required")
    groups = [g.strip() for g in (org.dapnet_transmitter_groups or "").split(",") if g.strip()]
    if not groups:
        raise HTTPException(400, "No DAPNET transmitter group is configured for this organization")

    log = DapnetPageLog(
        org_id=org.id,
        net_id=net.id,
        sent_by_user_id=current_user.id,
        recipient_callsigns=",".join(callsigns),
        text=text,
        emergency=data.emergency,
        success=False,
    )
    try:
        dapnet_client.send_page(org.dapnet_login, org.dapnet_password, callsigns, text, groups, data.emergency)
        log.success = True
    except HTTPException as exc:
        log.error_message = str(exc.detail)
        db.add(log)
        await db.commit()
        raise
    db.add(log)
    await db.commit()
    return DapnetSendOut(sent_to=callsigns)


class DapnetPageLogOut(BaseModel):
    id: int
    net_id: Optional[int] = None
    recipient_callsigns: str
    text: str
    emergency: bool
    success: bool
    error_message: Optional[str] = None
    sent_at: datetime

    model_config = {"from_attributes": True}


@router.get("/orgs/{org_id}/page-log", response_model=list[DapnetPageLogOut])
async def list_dapnet_page_log(
    org_id: int,
    admin: User = Depends(require_org_admin),
    db: AsyncSession = Depends(get_db),
):
    """Org-admin-only send history -- accountability for a feature that
    sends real pages over shared, volunteer-run transmitter infrastructure."""
    rows = (await db.execute(
        select(DapnetPageLog)
        .filter(DapnetPageLog.org_id == org_id)
        .order_by(DapnetPageLog.sent_at.desc())
        .limit(200)
    )).scalars().all()
    return rows
