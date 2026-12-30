"""
Changing an account's name, call sign and email, and taking someone out of an
organization. Shared by a person's own Account page (auth.py), the System page
(admin.py) and the organization's Admin page (orgs.py).
"""

import hashlib
import html
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models import Net, NetControlSignup, NetShare, NetShareRole, Organization, OrganizationMembership, OrganizationMembershipRole, StormShift, User
from routers import helpers


async def change_account(user: User, db: AsyncSession, *, name: Optional[str] = None, callsign: Optional[str] = None,
                         email: Optional[str] = None, by_admin: bool = False) -> None:
    """Change whichever of these are given, and commit. A new email address has
    to be confirmed before the next sign-in (when email is set up). Links
    already sent to the old address stop working."""
    if name is not None:
        name = name.strip()
        if not name:
            raise HTTPException(400, "Name is required")
        if len(name) > 100:
            raise HTTPException(400, "Name is too long")
    if callsign is not None:
        callsign = callsign.strip().upper()
        if not callsign:
            raise HTTPException(400, "Callsign is required")
        if len(callsign) > 12:
            raise HTTPException(400, "Callsign is too long")
        if (await db.execute(select(User.id).filter(User.callsign == callsign, User.id != user.id))).first():
            raise HTTPException(400, "Callsign already registered")
    if email is not None:
        email = email.strip()
        if (await db.execute(select(User.id).filter(func.lower(User.email) == email.lower(), User.id != user.id))).first():
            raise HTTPException(400, "Email already registered")

    old_callsign, old_email = user.callsign, user.email
    if name is not None:
        user.name = name
    if callsign is not None:
        user.callsign = callsign
    email_changed = email is not None and email.lower() != old_email.lower()
    if email_changed:
        user.email = email.lower()   # signing in by email looks for lower case
    await _update_upcoming(user, old_callsign, old_email, db)

    token = invited = None
    if email_changed:
        user.password_reset_token = user.password_reset_sent_at = None
        user.verification_token = user.verification_sent_at = None
        if helpers._smtp_configured():
            token = secrets.token_urlsafe(32)
            token_hash, now = hashlib.sha256(token.encode()).hexdigest(), datetime.now(timezone.utc)
            invited = user.password_set_token is not None
            if invited:   # never signed in: the invite goes to the new address instead
                user.password_set_token, user.password_set_sent_at = token_hash, now
            else:
                user.email_verified = False
                user.verification_token, user.verification_sent_at = token_hash, now
    await db.commit()
    await db.refresh(user)
    if token:
        _send_link(user, token, invited, by_admin)


async def _update_upcoming(user: User, old_callsign: str, old_email: str, db: AsyncSession) -> None:
    """Sign-ups keep a copy of who signed up, and reminders go by that copy, so
    the ones still to come follow the account. Past ones stay as they were."""
    since = datetime.now(timezone.utc).date() - timedelta(days=1)   # "today" is the net's own, not UTC's
    mine = [NetControlSignup.user_id == user.id, NetControlSignup.slot_date >= since]
    await db.execute(update(NetControlSignup).where(*mine).values(name=user.name))
    await db.execute(update(NetControlSignup).where(*mine, NetControlSignup.callsign == old_callsign).values(callsign=user.callsign))
    await db.execute(update(NetControlSignup).where(*mine, NetControlSignup.email == old_email).values(email=user.email))
    await db.execute(
        update(StormShift)
        .where(StormShift.callsign == old_callsign, StormShift.ends_at > datetime.now(timezone.utc))
        .values(callsign=user.callsign, name=user.name)
    )


def _send_link(user: User, token: str, invited: bool, by_admin: bool) -> None:
    if invited:
        link = helpers._app_url(f"/?setpw={token}")
        subject, title, button = "Set Your Password", "Set Your Password", "Set Your Password"
        what = "An administrator changed the email address on your NetControl Online account to this one. Set a password to get started."
        no_link = "Contact your administrator for a link to set your password."
    else:
        link = helpers._app_url(f"/auth/verify-email?token={token}")
        subject, title, button = "Verify Your New Email Address", "Verify Your New Email", "Verify Email"
        who = "An administrator" if by_admin else "You (or someone with access to your account)"
        what = f"{who} changed the email address on your NetControl Online account to this one. Please confirm it's really yours before you can log in again."
        no_link = "Contact your administrator to have your account verified."
    wrong = "If this account isn't yours, please disregard this message." if by_admin else "If you didn't make this change, contact your administrator right away."
    helpers.send_email(
        to=[user.email],
        subject=f"[NetControl Online] {subject}",
        body_html=f"""<div style="font-family:sans-serif;max-width:520px">
  <h2 style="color:#FF9900">{title}</h2>
  <p>Hello <strong>{html.escape(user.name)}</strong> ({html.escape(user.callsign)}),</p>
  <p>{what}</p>
  {f'<p style="margin-top:16px"><a href="{link}" style="background:#FF9900;color:#000;padding:10px 20px;text-decoration:none;border-radius:20px;font-weight:bold;display:inline-block">{button}</a></p>' if link else f'<p>{no_link}</p>'}
  <p style="color:#888;font-size:12px">{wrong}</p>
</div>""",
        body_text=f"Hello {user.name} ({user.callsign}),\n\n{what}\n\n" + (f"{button}: {link}" if link else no_link) + f"\n\n{wrong}",
    )


async def remove_from_org(user: User, org: Organization, db: AsyncSession) -> None:
    """Take an approved member out of an organization, and commit. Their account
    and everything they logged stay. Refuses while they own nets there, since
    those would be left with an owner who can't open them."""
    membership = (await db.execute(select(OrganizationMembership).filter(
        OrganizationMembership.org_id == org.id, OrganizationMembership.user_id == user.id, OrganizationMembership.approved == True,
    ))).scalar_one_or_none()
    if not membership:
        raise HTTPException(404, "Membership not found")
    nets = {n.id: n for n in (await db.execute(select(Net).filter(Net.org_id == org.id))).scalars().all()}
    owned = sorted(n.name for n in nets.values() if n.owner_id == user.id)
    if owned:
        raise HTTPException(409, f"{user.callsign} owns {', '.join(owned)}. Change the owner first, then remove them.")

    now = datetime.now(timezone.utc)
    shares = select(NetShare.id).where(NetShare.user_id == user.id, NetShare.net_id.in_(nets))
    await db.execute(delete(NetShareRole).where(NetShareRole.net_share_id.in_(shares)))
    await db.execute(delete(NetShare).where(NetShare.user_id == user.id, NetShare.net_id.in_(nets)))
    await db.execute(delete(NetControlSignup).where(
        NetControlSignup.user_id == user.id, NetControlSignup.net_id.in_(nets), NetControlSignup.slot_date >= now.date(),
    ))
    await db.execute(
        update(StormShift)
        .where(StormShift.net_id.in_(nets), StormShift.callsign.in_([c for c in (user.callsign, user.gmrs_callsign) if c]),
               StormShift.signed_on_at.is_(None), StormShift.ends_at > now)
        .values(callsign=None, name=None, reminder_sent_at=None)
    )
    # Explicit, since SQLite doesn't enforce ON DELETE for these.
    await db.execute(delete(OrganizationMembershipRole).where(OrganizationMembershipRole.membership_id == membership.id))
    await db.execute(delete(OrganizationMembership).where(OrganizationMembership.id == membership.id))
    if user.current_org_id == org.id:
        user.current_org_id = (await db.execute(
            select(OrganizationMembership.org_id)
            .filter(OrganizationMembership.user_id == user.id, OrganizationMembership.approved == True)
            .order_by(OrganizationMembership.id).limit(1)
        )).scalar_one_or_none()
    await db.commit()
