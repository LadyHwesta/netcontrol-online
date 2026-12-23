"""
"Sign in with your club account": an organization's own Odoo says who someone
is (its club_netcontrol app; portal accounts are enough), so members don't
need a second password.

    1. POST /auth/odoo/start    gives the browser that Odoo's address, and a
                                signed cookie only this browser holds
    2. the person signs in there, and Odoo sends them back with a one-time code
    3. GET /auth/odoo/callback  trades the code, server to server, for who
                                they are, then sends them to the main page
    4. POST /auth/odoo/finish   the page collects its sign-in

An organization's Odoo only ever vouches for accounts tied to it (ClubLogin).
Tying one to an account that already exists takes that account's password, or
being signed in to it, so running a club's Odoo isn't a way into other
people's accounts. System admins can't use it at all.
"""

import base64
import hashlib
import html
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from urllib.parse import urlencode, urlsplit

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

import club_link
import settings_store
from database import get_db
from models import ClubLogin, Organization, OrganizationMembership, OrganizationOdoo, User
from routers import auth, helpers
from routers.deps import ALGORITHM, SECRET_KEY, get_current_user, get_current_user_optional, limiter
from routers.helpers import _grant_default_net_control_op, _public_base_url, _settle_current_org
from routers.orgs import require_org_admin

router = APIRouter()
log = logging.getLogger("ham_net_tracker.club_login")

COOKIE = "nc_club_login"
STEP_MINUTES = 10


# ---------------------------------------------------------------------------
# The cookie carries one step to the next. It's signed, says which step it's
# for, and expires, so nothing has to be stored for people who never finish.
# ---------------------------------------------------------------------------

def _set_step(response: Response, request: Request, step: str, minutes: int = STEP_MINUTES, **data) -> None:
    exp = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    value = jwt.encode({**data, "aud": f"club-{step}", "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)
    response.set_cookie(COOKIE, value, max_age=minutes * 60, path="/auth/odoo", httponly=True, samesite="lax",
                        secure=_public_base_url(request).startswith("https"))


def _get_step(request: Request, step: str) -> Optional[dict]:
    try:
        return jwt.decode(request.cookies.get(COOKIE, ""), SECRET_KEY, algorithms=[ALGORITHM], audience=f"club-{step}")
    except jwt.PyJWTError:
        return None


def _same_site_only(request: Request) -> None:
    """The cookie does the authorizing in finish/link, so another page
    (a neighbouring subdomain gets past SameSite) mustn't be able to call them."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Not allowed from another site")


async def _odoo(db: AsyncSession, org_id: int) -> Optional[OrganizationOdoo]:
    return (await db.execute(select(OrganizationOdoo).filter(OrganizationOdoo.org_id == org_id))).scalar_one_or_none()


async def _call(odoo: OrganizationOdoo, path: str, payload: Optional[dict] = None) -> dict:
    key = settings_store.decrypt(odoo.key)
    if key is None:
        raise club_link.ClubLinkError("The connection key can't be read any more. An organization admin has to enter it again.")
    return await run_in_threadpool(club_link.call, odoo.url, key, path, payload)


# ---------------------------------------------------------------------------
# Signing in
# ---------------------------------------------------------------------------

class ClubOut(BaseModel):
    slug: str
    name: str


@router.get("/auth/odoo/clubs", response_model=list[ClubOut])
async def list_clubs(db: AsyncSession = Depends(get_db)):
    """Organizations whose members can sign in this way. Public: it's what
    the sign-in page offers."""
    return (await db.execute(
        select(Organization).join(OrganizationOdoo, OrganizationOdoo.org_id == Organization.id).order_by(Organization.name)
    )).scalars().all()


class StartRequest(BaseModel):
    org_slug: str


class StartOut(BaseModel):
    url: str


@router.post("/auth/odoo/start", response_model=StartOut)
@limiter.limit("20/minute")
async def start(request: Request, response: Response, data: StartRequest,
                user: Optional[User] = Depends(get_current_user_optional), db: AsyncSession = Depends(get_db)):
    """Signed in already: ties the club account to that account instead."""
    row = (await db.execute(
        select(OrganizationOdoo).join(Organization, Organization.id == OrganizationOdoo.org_id).filter(Organization.slug == data.org_slug)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(404, "That organization doesn't offer this")
    if user and user.is_admin:
        raise HTTPException(403, "System admins sign in with their own password")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _set_step(response, request, "start", org=row.org_id, state=state, verifier=verifier, user=user.id if user else None)
    return StartOut(url=f"{row.url}/netcontrol/login?" + urlencode({"state": state, "challenge": challenge}))


class _Refused(Exception):
    """Message is shown on the sign-in page."""


def _back(result: str, **extra) -> RedirectResponse:
    response = RedirectResponse("/?" + urlencode({"club": result, **extra}), status_code=303)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(COOKIE, path="/auth/odoo")
    return response


def _problem(request: Request, why: str) -> RedirectResponse:
    """The reason goes in the cookie, not the address, or a link could make
    the sign-in page say anything."""
    response = _back("error")
    _set_step(response, request, "problem", why=why)
    return response


@router.get("/auth/odoo/problem")
async def problem(request: Request):
    step = _get_step(request, "problem")
    return {"why": step["why"] if step else "That sign-in didn't work. Please try again."}


@router.get("/auth/odoo/callback", include_in_schema=False)
@limiter.limit("20/minute")
async def callback(request: Request, code: str = "", state: str = "", db: AsyncSession = Depends(get_db)):
    step = _get_step(request, "start")
    if not step or not code or not secrets.compare_digest(step["state"], state):
        return _problem(request, "That sign-in took too long or was started in another browser. Please try again.")
    odoo = await _odoo(db, step["org"])
    if not odoo:
        return _problem(request, "That organization doesn't offer this any more.")
    try:
        person = await _call(odoo, "/netcontrol/api/login", {"code": code, "verifier": step["verifier"]})
        return await _signed_in_there(request, odoo, person, step.get("user"), db)
    except (club_link.ClubLinkError, _Refused) as exc:
        return _problem(request, str(exc))


async def _signed_in_there(request: Request, odoo: OrganizationOdoo, person: dict, user_id: Optional[int], db: AsyncSession) -> RedirectResponse:
    subject = str(person.get("subject") or "")[:120]
    callsign = str(person.get("callsign") or "").upper().strip()
    email = str(person.get("email") or "").lower().strip()
    name = str(person.get("name") or "").strip()[:100]
    current = person.get("current_member") is True
    if not subject:
        raise _Refused("The club's Odoo didn't say who you are.")

    login = (await db.execute(select(ClubLogin).filter(ClubLogin.org_id == odoo.org_id, ClubLogin.subject == subject))).scalar_one_or_none()
    if login:
        if user_id and login.user_id != user_id:
            raise _Refused("That club account is already connected to a different account here.")
        user = await db.get(User, login.user_id)
        return _finish_or_wait(request, user, connected=bool(user_id))

    if user_id:
        user = await db.get(User, user_id)
        if not user or user.is_admin:
            raise _Refused("System admins sign in with their own password.")
        await _connect(user, odoo, subject, current, db)
        return _back("connected")

    if not re.fullmatch(r"[A-Z0-9]{3,12}", callsign):
        raise _Refused("Your club record has no call sign, and NetControl needs one. Ask the club to add it.")
    matches = (await db.execute(select(User).filter((User.callsign == callsign) | (func.lower(User.email) == email)))).scalars().all()
    if len(matches) > 1:
        raise _Refused("Your call sign and your email belong to two different accounts here. "
                       "Sign in with your NetControl password, then connect your club account under Account.")
    if matches:
        user = matches[0]
        if user.is_admin:
            raise _Refused("System admins sign in with their own password.")
        response = _back("link", callsign=user.callsign)
        _set_step(response, request, "link", org=odoo.org_id, subject=subject, current=current, user=user.id)
        return response

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 255:
        raise _Refused("Your club record has no email address, and NetControl needs one. Ask the club to add it.")
    user = User(
        callsign=callsign, name=name or callsign, email=email,
        # No password anyone knows. "Forgot password?" can set one later.
        hashed_password=auth.hash_password(secrets.token_urlsafe(32)),
        is_active=False, email_verified=True, current_org_id=None,
    )
    db.add(user)
    await db.flush()
    await _connect(user, odoo, subject, current, db, new=True)
    return _finish_or_wait(request, user)


def _finish_or_wait(request: Request, user: User, connected: bool = False) -> RedirectResponse:
    if user.is_admin:
        raise _Refused("System admins sign in with their own password.")
    if connected:
        return _back("connected")
    if not user.is_active:
        return _back("waiting")
    response = _back("ok")
    _set_step(response, request, "finish", minutes=1, user=user.id)
    return response


async def _connect(user: User, odoo: OrganizationOdoo, subject: str, current: bool, db: AsyncSession, new: bool = False) -> None:
    """Tie the club account to `user`, and make sure they've at least asked
    to join. Current members go straight in if the organization allows it."""
    db.add(ClubLogin(org_id=odoo.org_id, user_id=user.id, subject=subject))
    membership = (await db.execute(select(OrganizationMembership).filter(
        OrganizationMembership.org_id == odoo.org_id, OrganizationMembership.user_id == user.id,
    ))).scalar_one_or_none()
    asked_now = membership is None
    if asked_now:
        membership = OrganizationMembership(org_id=odoo.org_id, user_id=user.id, role="member", approved=False)
        db.add(membership)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise _Refused("That account is already connected to a different club account.")
    # An admin role still waiting is someone founding the organization, which
    # only a system admin approves.
    # An older account that's inactive may have been switched off on purpose,
    # so a person decides about that one.
    if odoo.auto_approve and current and (new or user.is_active) and not membership.approved and membership.role == "member":
        membership.approved = True
        user.is_active = True
        await _grant_default_net_control_op(membership.id, db)
        await _settle_current_org(user, odoo.org_id, db)
    waiting = asked_now and not membership.approved
    await db.commit()
    if waiting:
        await _tell_admins(user, odoo.org_id, current, db)


async def _tell_admins(user: User, org_id: int, current: bool, db: AsyncSession) -> None:
    admins = (await db.execute(
        select(User).join(OrganizationMembership, OrganizationMembership.user_id == User.id).filter(
            OrganizationMembership.org_id == org_id, OrganizationMembership.role == "admin", OrganizationMembership.approved == True,
            User.notify_new_registrations == True, User.is_active == True,
        )
    )).scalars().all()
    if not admins:
        return
    org = await db.get(Organization, org_id)
    what = (f"{user.name} ({user.callsign}) signed in with their club account and has asked to join {org.name}. "
            f"The club's records show them as {'a current member' if current else 'not a current member'}.")
    where = "Log in and open the Admin page to approve or reject it."
    helpers.send_email(
        to=[a.email for a in admins], subject=f"[NetControl Online] Request to Join: {org.name}",
        body_html=f"<p>{html.escape(what)}</p><p>{where}</p>", body_text=f"{what}\n\n{where}",
    )


def _token(user: User) -> dict:
    token = auth.create_access_token({"sub": str(user.id)}, timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES))
    return {"access_token": token, "token_type": "bearer", "user": user}


@router.post("/auth/odoo/finish", response_model=auth.Token)
async def finish(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    _same_site_only(request)
    step = _get_step(request, "finish")
    user = await db.get(User, step["user"]) if step else None
    if not user or not user.is_active or user.is_admin:
        raise HTTPException(401, "That sign-in took too long. Please try again.")
    response.delete_cookie(COOKIE, path="/auth/odoo")
    return _token(user)


class LinkRequest(BaseModel):
    password: str


@router.post("/auth/odoo/link", response_model=auth.Token)
@limiter.limit("10/minute")
async def link(request: Request, response: Response, data: LinkRequest, db: AsyncSession = Depends(get_db)):
    """The first time, for someone who already has an account here."""
    _same_site_only(request)
    step = _get_step(request, "link")
    user = await db.get(User, step["user"]) if step else None
    odoo = await _odoo(db, step["org"]) if step else None
    if not user or not odoo or user.is_admin:
        raise HTTPException(401, "That sign-in took too long. Please try again.")
    if not auth.verify_password(data.password, user.hashed_password):
        auth._log_auth_fail(request, f"bad_credentials username={user.callsign!r}")
        raise HTTPException(401, "Incorrect password")
    try:
        await _connect(user, odoo, step["subject"], step["current"], db)
    except _Refused as exc:
        raise HTTPException(409, str(exc))
    response.delete_cookie(COOKIE, path="/auth/odoo")
    await db.refresh(user)
    if not user.is_active:
        raise HTTPException(403, "Your club account is connected. One of the organization's admins still has to approve you.")
    return _token(user)


# ---------------------------------------------------------------------------
# Account page
# ---------------------------------------------------------------------------

class MyClubOut(ClubOut):
    org_id: int
    connected: bool
    report_nets: str    # for the net form


@router.get("/auth/odoo/mine", response_model=list[MyClubOut])
async def my_clubs(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The caller's organizations that offer this, and whether it's set up."""
    if user.is_admin:
        return []
    rows = (await db.execute(
        select(Organization, ClubLogin.id, OrganizationOdoo.report_nets).join(OrganizationOdoo, OrganizationOdoo.org_id == Organization.id)
        .join(OrganizationMembership, (OrganizationMembership.org_id == Organization.id) & (OrganizationMembership.user_id == user.id))
        .outerjoin(ClubLogin, (ClubLogin.org_id == Organization.id) & (ClubLogin.user_id == user.id))
        .order_by(Organization.name)
    )).all()
    return [MyClubOut(org_id=o.id, slug=o.slug, name=o.name, connected=login is not None, report_nets=reports) for o, login, reports in rows]


@router.delete("/auth/odoo/mine/{org_id}", status_code=204)
async def disconnect(org_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(ClubLogin).where(ClubLogin.org_id == org_id, ClubLogin.user_id == user.id))
    await db.commit()


# ---------------------------------------------------------------------------
# Admin page: connecting the organization
# ---------------------------------------------------------------------------

class OrgOdooOut(BaseModel):
    connected: bool
    url: Optional[str] = None
    auto_approve: bool = True
    report_nets: str = "shared"
    people: int = 0


class OrgOdooUpdate(BaseModel):
    url: str
    key: Optional[str] = None      # empty keeps the saved one
    auto_approve: bool = True
    report_nets: Optional[Literal["shared", "all", "chosen"]] = None    # None keeps it


@router.get("/orgs/{org_id}/odoo", response_model=OrgOdooOut)
async def get_org_odoo(org_id: int, admin: User = Depends(require_org_admin), db: AsyncSession = Depends(get_db)):
    odoo = await _odoo(db, org_id)
    if not odoo:
        return OrgOdooOut(connected=False)
    people = (await db.execute(select(func.count(ClubLogin.id)).filter(ClubLogin.org_id == org_id))).scalar()
    return OrgOdooOut(connected=True, url=odoo.url, auto_approve=odoo.auto_approve, report_nets=odoo.report_nets, people=people)


@router.put("/orgs/{org_id}/odoo", response_model=OrgOdooOut)
@limiter.limit("10/minute")
async def save_org_odoo(request: Request, org_id: int, data: OrgOdooUpdate, admin: User = Depends(require_org_admin), db: AsyncSession = Depends(get_db)):
    """Checked with the Odoo before it's saved. A different address is a
    different set of people, so everyone's connection starts over."""
    odoo = await _odoo(db, org_id)
    key = (data.key or "").strip()
    try:
        url = club_link.normalize_url(data.url)
        moved = odoo is not None and odoo.url != url
        if not key and (odoo is None or moved):
            raise club_link.ClubLinkError("Enter the connection key from that Odoo's settings")
        fresh = OrganizationOdoo(org_id=org_id, url=url, key=settings_store.encrypt(key) if key else odoo.key, auto_approve=data.auto_approve,
                                 report_nets=data.report_nets or (odoo.report_nets if odoo else "shared"))
        org = await db.get(Organization, org_id)
        answer = await _call(fresh, "/netcontrol/api/check", {"club": org.slug})   # so that Odoo can link straight to the sign-in
        here = _public_base_url(request).rstrip("/")
        there = str(answer.get("netcontrol_url") or "").rstrip("/")
        if there != here:
            raise club_link.ClubLinkError(f"That Odoo is set up for a different NetControl address ({there or 'none'}). Change it there to {here}")
    except club_link.ClubLinkError as exc:
        raise HTTPException(400, str(exc))
    if moved:
        await db.execute(delete(ClubLogin).where(ClubLogin.org_id == org_id))
    if odoo:
        odoo.url, odoo.key, odoo.auto_approve, odoo.report_nets = fresh.url, fresh.key, fresh.auto_approve, fresh.report_nets
    else:
        db.add(fresh)
    await db.commit()
    log.info("Club Odoo for organization %s set by %s", org_id, admin.callsign)
    return await get_org_odoo(org_id, admin, db)


@router.delete("/orgs/{org_id}/odoo", status_code=204)
async def remove_org_odoo(org_id: int, admin: User = Depends(require_org_admin), db: AsyncSession = Depends(get_db)):
    """Nobody loses their account; they sign in with their NetControl password."""
    await db.execute(delete(ClubLogin).where(ClubLogin.org_id == org_id))
    await db.execute(delete(OrganizationOdoo).where(OrganizationOdoo.org_id == org_id))
    await db.commit()
    log.info("Club Odoo for organization %s removed by %s", org_id, admin.callsign)
