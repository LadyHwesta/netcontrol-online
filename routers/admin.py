"""
Admin routes + Net Repository self-service API key requests.
"""

import html
import os
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import net_repository
from database import engine, get_db
from models import EnabledLanguage, Net, Organization, OrganizationMembership, OrganizationMembershipRole, OrgEnabledLanguage, User
from routers import helpers
from routers.accounts import change_account
from routers.deps import get_current_user
from routers.helpers import _create_invited_user, _delete_orphaned_orgs, _get_or_create_org, _grant_default_net_control_op, _settle_current_org
from routers.schemas import AdminUserOut, UserOut

router = APIRouter()

GITHUB_URL = os.getenv("GITHUB_URL", "https://github.com/LadyHwesta/netcontrol-online")
ADMIN_CONTACT_EMAIL = os.getenv("ADMIN_CONTACT_EMAIL", "")  # shown in approval/rejection emails as human contact


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


@router.get("/admin/users", response_model=list[AdminUserOut])
async def admin_list_users(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """List all users (active, pending, and inactive), with each user's
    current org name/website attached (issue #1 follow-up) — lets a super
    admin verify a pending registration, especially one founding a brand new
    org, without a separate lookup."""
    rows = (await db.execute(
        select(User, Organization)
        .outerjoin(Organization, Organization.id == User.current_org_id)
        .order_by(User.created_at.desc())
    )).all()
    return [
        AdminUserOut(
            **UserOut.model_validate(u).model_dump(),
            org_name=org.name if org else None,
            org_website_url=org.website_url if org else None,
        )
        for u, org in rows
    ]


class AdminOrgOut(BaseModel):
    """One row in the super-admin "All Organizations" control-panel tab
    (issue follow-up -- redefining the super admin role as genuine
    cross-org oversight). Unlike GET /orgs (routers/orgs.py), deliberately
    NOT filtered to orgs with an approved admin -- an orphaned org (no
    approved admin left, e.g. its founder was rejected/deleted before
    anyone else joined) is exactly what a super admin needs to see and act
    on here (via Reassign), not have hidden from them."""
    id: int
    name: str
    slug: str
    registration_open: bool
    created_at: datetime
    member_count: int = 0
    pending_count: int = 0
    net_count: int = 0
    activitypub_enabled: bool = False
    website_url: Optional[str] = None
    # True while nobody can run it: no approved admin with an active account.
    # That's a new organization waiting for the system admin's approval, or
    # one whose last admin is gone. `founder_*` is who to approve, if anyone.
    needs_admin: bool = False
    founder_id: Optional[int] = None
    founder_callsign: Optional[str] = None
    founder_name: Optional[str] = None
    founder_email: Optional[str] = None


@router.get("/admin/organizations", response_model=list[AdminOrgOut])
async def admin_list_organizations(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Every organization on the instance with summary counts -- the
    aggregate view GET /orgs/mine and GET /orgs don't provide (both are
    scoped to "orgs I have some claim to," never "every org, at a
    glance"). Same grouped-count-map pattern admin_list_languages below
    already uses for its own per-language org_count."""
    member_counts = dict((await db.execute(
        select(OrganizationMembership.org_id, func.count()).filter(OrganizationMembership.approved == True)
        .group_by(OrganizationMembership.org_id)
    )).all())
    pending_counts = dict((await db.execute(
        select(OrganizationMembership.org_id, func.count()).filter(OrganizationMembership.approved == False)
        .group_by(OrganizationMembership.org_id)
    )).all())
    net_counts = dict((await db.execute(select(Net.org_id, func.count()).group_by(Net.org_id))).all())

    admins = (await db.execute(
        select(OrganizationMembership, User).join(User, User.id == OrganizationMembership.user_id)
        .filter(OrganizationMembership.role == "admin").order_by(OrganizationMembership.id)
    )).all()
    running = {m.org_id for m, u in admins if m.approved and u.is_active}
    founders = {}
    for m, u in admins:
        if m.org_id not in running:
            founders.setdefault(m.org_id, u)

    def founder_fields(org_id):
        u = founders.get(org_id)
        return dict(founder_id=u.id, founder_callsign=u.callsign, founder_name=u.name, founder_email=u.email) if u else {}

    orgs = (await db.execute(select(Organization).order_by(Organization.name))).scalars().all()
    return [
        AdminOrgOut(
            website_url=o.website_url, needs_admin=o.id not in running, **founder_fields(o.id),
            id=o.id, name=o.name, slug=o.slug, registration_open=o.registration_open, created_at=o.created_at,
            member_count=member_counts.get(o.id, 0), pending_count=pending_counts.get(o.id, 0),
            net_count=net_counts.get(o.id, 0), activitypub_enabled=o.activitypub_enabled,
        )
        for o in orgs
    ]


async def _org_or_404(org_id: int, db: AsyncSession) -> Organization:
    org = (await db.execute(select(Organization).filter(Organization.id == org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Organization not found")
    return org


@router.patch("/admin/organizations/{org_id}/approve", status_code=204)
async def admin_approve_organization(org_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Approve a new organization by approving whoever asked for it. Covers
    both ways of founding one: at registration (account still inactive) and
    from an existing account (membership still pending). Only this
    organization's membership is touched, not requests to join others."""
    org = await _org_or_404(org_id, db)
    row = (await db.execute(
        select(OrganizationMembership, User).join(User, User.id == OrganizationMembership.user_id)
        .filter(OrganizationMembership.org_id == org.id, OrganizationMembership.role == "admin")
        .order_by(OrganizationMembership.id).limit(1)
    )).first()
    if not row:
        raise HTTPException(400, "Nobody has asked to run this organization. Add an admin to it from the People tab.")
    membership, user = row
    membership.approved = True
    if not user.is_active:
        user.is_active = True
        user.email_verified = True
        user.verification_token = None
    await db.flush()
    await _settle_current_org(user, org.id, db)
    await db.commit()
    link = helpers._app_url("/")
    helpers.send_email(
        to=[user.email],
        subject=f"[NetControl Online] {org.name} Has Been Approved",
        body_html=(
            f"<p>Hello {html.escape(user.name)} ({html.escape(user.callsign)}),</p>"
            f"<p>Your organization, <strong>{html.escape(org.name)}</strong>, has been approved and you're its admin.</p>"
            + (f'<p><a href="{link}">Log in</a></p>' if link else "")
        ),
        body_text=(
            f"Hello {user.name} ({user.callsign}),\n\n"
            f"Your organization, {org.name}, has been approved and you're its admin.\n"
            + (f"\nLog in: {link}\n" if link else "")
        ),
    )


class OrgDeleteResult(BaseModel):
    left_without_org: list[str] = []   # callsigns with no approved membership left


@router.delete("/admin/organizations/{org_id}", response_model=OrgDeleteResult)
async def admin_delete_organization(org_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Delete an organization that has no nets. Nobody's account is deleted:
    members switch to another organization they belong to, and anyone left
    without one is asked to join or create one when they next sign in.
    Refuses while there are nets, so check-in history can't go with it by
    accident; move or delete those first."""
    org = await _org_or_404(org_id, db)
    nets = (await db.execute(select(func.count(Net.id)).filter(Net.org_id == org.id))).scalar()
    if nets:
        raise HTTPException(409, f"This organization still has {nets} net{'s' if nets != 1 else ''}. Move or delete {'them' if nets != 1 else 'it'} first.")

    memberships = (await db.execute(select(OrganizationMembership).filter(OrganizationMembership.org_id == org.id))).scalars().all()
    member_ids = [m.user_id for m in memberships]
    affected = (await db.execute(
        select(User).filter(or_(User.current_org_id == org.id, User.id.in_(member_ids))).order_by(User.callsign)
    )).scalars().all()
    left = []
    for user in affected:
        others = (await db.execute(
            select(OrganizationMembership).filter(OrganizationMembership.user_id == user.id, OrganizationMembership.org_id != org.id)
            .order_by(OrganizationMembership.approved.desc(), OrganizationMembership.id)
        )).scalars().all()
        if user.current_org_id == org.id:
            user.current_org_id = others[0].org_id if others and others[0].approved else None
        if not (others and others[0].approved) and not user.is_admin:
            left.append(user.callsign)
    # Explicit, since SQLite doesn't enforce ON DELETE for these (see
    # admin_reassign_user_org below). The rest cascades in PostgreSQL.
    await db.execute(delete(OrganizationMembershipRole).where(OrganizationMembershipRole.membership_id.in_([m.id for m in memberships])))
    await db.execute(delete(OrganizationMembership).where(OrganizationMembership.org_id == org.id))
    await db.execute(delete(OrgEnabledLanguage).where(OrgEnabledLanguage.org_id == org.id))
    await db.flush()
    await _delete_orphaned_orgs({org.id}, db)   # also removes its logo file
    await db.commit()
    return OrgDeleteResult(left_without_org=left)


class AdminOrgMemberOut(BaseModel):
    user_id: int
    callsign: str
    name: str


@router.get("/admin/organizations/{org_id}/members", response_model=list[AdminOrgMemberOut])
async def admin_list_organization_members(org_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Who could take over one of this organization's nets."""
    await _org_or_404(org_id, db)
    users = (await db.execute(
        select(User).join(OrganizationMembership, OrganizationMembership.user_id == User.id)
        .filter(OrganizationMembership.org_id == org_id, OrganizationMembership.approved == True).order_by(User.callsign)
    )).scalars().all()
    return [AdminOrgMemberOut(user_id=u.id, callsign=u.callsign, name=u.name) for u in users]


class AdminNetOut(BaseModel):
    id: int
    name: str
    org_id: Optional[int] = None
    owner_callsign: Optional[str] = None


@router.get("/admin/nets", response_model=list[AdminNetOut])
async def admin_list_nets(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Every net's name, organization and owner, for moving nets around.
    Deliberately nothing from inside a net."""
    rows = (await db.execute(select(Net, User.callsign).outerjoin(User, User.id == Net.owner_id).order_by(Net.name))).all()
    return [AdminNetOut(id=n.id, name=n.name, org_id=n.org_id, owner_callsign=c) for n, c in rows]


class AdminUserCreate(BaseModel):
    """Super-admin equivalent of orgs.py's OrgUserCreate (issue follow-up)
    -- that endpoint always seeds into the calling admin's own current org;
    this one lets a super admin target ANY existing org by id, or found a
    brand new one on the spot. Exactly one of org_id / org_name is
    required, mirroring the same choice a self-registering user makes
    (routers/auth.py's UserCreate) -- join an existing org, or found a new
    one -- just with no approval step, since the super admin's own action
    IS the approval."""
    callsign: str
    name: str
    email: EmailStr
    gmrs_callsign: Optional[str] = None
    role: Literal["member", "admin"] = "member"
    org_id: Optional[int] = None          # assign to this existing org
    org_name: Optional[str] = None        # ...or found a new one with this name
    org_website_url: Optional[str] = None  # required alongside org_name (_get_or_create_org enforces it)

    @field_validator("callsign")
    @classmethod
    def callsign_upper(cls, v):
        return v.upper().strip()


@router.post("/admin/users", response_model=AdminUserOut, status_code=201)
async def admin_create_user(data: AdminUserCreate, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Manually add a user from the backend (issue follow-up) — a super
    admin can assign the new account to any existing organization, or
    create a brand new one for it in the same step. See
    _create_invited_user's docstring for the actual account-creation and
    invite-email behavior, shared with orgs.py's org-scoped equivalent."""
    role = data.role
    if data.org_id:
        org = (await db.execute(select(Organization).filter(Organization.id == data.org_id))).scalar_one_or_none()
        if not org:
            raise HTTPException(404, "Organization not found")
    elif data.org_name:
        org, org_created = await _get_or_create_org(None, data.org_name, data.org_website_url, db)
        # A brand new org must have an admin, or it's immediately orphaned --
        # no one (besides a super admin) could ever manage it, approve
        # further members, etc. Same rule self-registration already enforces
        # for a founder (routers/auth.py's register()); the role picker in
        # the UI is only meaningful when joining an org that already has one.
        if org_created:
            role = "admin"
    else:
        raise HTTPException(400, "Choose an existing organization or provide a name for a new one")

    user = await _create_invited_user(
        data.callsign, data.name, data.email,
        (data.gmrs_callsign or "").strip().upper() or None,
        org, role, db,
    )
    return AdminUserOut(
        **UserOut.model_validate(user).model_dump(),
        org_name=org.name,
        org_website_url=org.website_url,
    )


@router.patch("/admin/users/{user_id}/approve", response_model=UserOut)
async def admin_approve_user(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Activate a pending user account and notify them by email.

    Also marks the account email-verified: an admin manually approving someone
    is a stronger trust signal than the automated link-click, and it's the only
    way to unblock a user whose verification email never arrived or whose link
    can't work because APP_BASE_URL isn't configured on this instance.
    """
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    user.is_active = True
    user.email_verified = True
    user.verification_token = None
    # Super-admin approval is a global escape hatch (issue #1) — clear every
    # pending org membership too, not just the account-level gate, since a
    # super admin isn't scoped to any one org's approval queue. This path has
    # no per-role UI of its own (unlike the org-scoped approve endpoint), so
    # every non-admin membership it approves gets net_control_op by default
    # (issue follow-up) -- the normal case; an org admin can revoke it (or
    # grant Tactical Operator/Broadcaster) afterward from the Operators list.
    pending = (await db.execute(select(OrganizationMembership).filter(
        OrganizationMembership.user_id == user.id, OrganizationMembership.approved == False,
    ))).scalars().all()
    for membership in pending:
        membership.approved = True
        if membership.role != "admin":
            await _grant_default_net_control_op(membership.id, db)
    if pending:
        await db.flush()
        await _settle_current_org(user, pending[0].org_id, db)
    await db.commit()
    await db.refresh(user)

    login_link = helpers._app_url("/")
    helpers.send_email(
        to=[user.email],
        subject="[NetControl Online] Your Account Has Been Approved",
        body_html=f"""<div style="font-family:sans-serif;max-width:520px">
  <h2 style="color:#FF9900">Account Approved!</h2>
  <p>Hello <strong>{user.name}</strong> ({user.callsign}),</p>
  <p>Your NetControl Online account has been reviewed and approved. You can now log in and start using the system.</p>
  {f'<p style="margin-top:16px"><a href="{login_link}" style="background:#FF9900;color:#000;padding:10px 20px;text-decoration:none;border-radius:20px;font-weight:bold;display:inline-block">Log In Now</a></p>' if login_link else ''}
  {f'<p style="color:#888;font-size:12px">This email box is not monitored. If you have any questions please email <a href="mailto:{ADMIN_CONTACT_EMAIL}" style="color:#FF9900">{ADMIN_CONTACT_EMAIL}</a>.</p>' if ADMIN_CONTACT_EMAIL else ''}
  <p style="color:#888;font-size:12px">If you did not request this account, please disregard this message.</p>
</div>""",
        body_text=(
            f"Hello {user.name} ({user.callsign}),\n\n"
            f"Your NetControl Online account has been approved. You can now log in.\n\n"
            + (f"Log in here: {login_link}\n\n" if login_link else "")
            + (f"This email box is not monitored. If you have any questions please email {ADMIN_CONTACT_EMAIL}.\n\n" if ADMIN_CONTACT_EMAIL else "")
            + "If you did not request this account, please disregard this message."
        ),
    )

    return user


class RejectUserBody(BaseModel):
    message: Optional[str] = None   # optional custom note to include in the rejection email


@router.post("/admin/users/{user_id}/reject", status_code=204)
async def admin_reject_user(user_id: int, body: RejectUserBody = RejectUserBody(), admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Send a rejection email then permanently delete the pending account."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "Cannot reject your own account")

    custom_block_html = ""
    custom_block_text = ""
    if body.message and body.message.strip():
        msg = body.message.strip()
        custom_block_html = f'<p style="margin:12px 0"><strong>Message from the administrator:</strong><br>{msg}</p>'
        custom_block_text = f"\nMessage from the administrator:\n{msg}\n"

    github_block_html = (
        f'<p style="margin:12px 0;font-size:12px;color:#888">'
        f'NetControl Online is open source. If you\'d like to run your own instance, '
        f'the code is available at <a href="{GITHUB_URL}" style="color:#FF9900">{GITHUB_URL}</a>.</p>'
    )
    github_block_text = (
        f"\nNetControl Online is open source. If you'd like to run your own instance, "
        f"the code is available at {GITHUB_URL}.\n"
    )

    helpers.send_email(
        to=[user.email],
        subject="[NetControl Online] Registration Not Approved",
        body_html=f"""<div style="font-family:sans-serif;max-width:520px">
  <h2 style="color:#FF9900">Registration Not Approved</h2>
  <p>Hello <strong>{user.name}</strong> ({user.callsign}),</p>
  <p>Thank you for registering. Unfortunately your account request has not been approved at this time.</p>
  {custom_block_html}
  {f'<p style="color:#888;font-size:12px">If you have questions, please contact <a href="mailto:{ADMIN_CONTACT_EMAIL}" style="color:#FF9900">{ADMIN_CONTACT_EMAIL}</a>.</p>' if ADMIN_CONTACT_EMAIL else ''}
  {github_block_html}
</div>""",
        body_text=(
            f"Hello {user.name} ({user.callsign}),\n\n"
            f"Thank you for registering. Unfortunately your account request has not been approved at this time.\n"
            f"{custom_block_text}"
            + (f"\nIf you have questions, please contact {ADMIN_CONTACT_EMAIL}.\n" if ADMIN_CONTACT_EMAIL else "")
            + github_block_text
        ),
    )

    org_ids = set((await db.execute(select(OrganizationMembership.org_id).filter(OrganizationMembership.user_id == user.id))).scalars().all())
    await db.delete(user)
    await db.flush()
    await _delete_orphaned_orgs(org_ids, db)
    await db.commit()


@router.patch("/admin/users/{user_id}/deactivate", response_model=UserOut)
async def admin_deactivate_user(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Deactivate a user account (they can no longer log in)."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "Cannot deactivate your own account")
    user.is_active = False
    await db.commit()
    await db.refresh(user)
    return user


@router.patch("/admin/users/{user_id}/make-admin", response_model=UserOut)
async def admin_make_admin(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Grant admin privileges to a user."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    user.is_admin = True
    user.is_active = True   # admins must be active
    await db.commit()
    await db.refresh(user)
    return user


@router.patch("/admin/users/{user_id}/remove-admin", response_model=UserOut)
async def admin_remove_admin(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Revoke admin privileges from a user (issue follow-up to make-admin,
    which had no undo). Self-action is blocked, same as deactivate/delete
    below -- since that's the only way this endpoint could ever be called,
    it also means a super admin can never end up locking every super admin
    out: whoever calls this always keeps their own admin status, so at
    least one super admin remains after every call."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "Cannot remove your own admin access")
    user.is_admin = False
    await db.commit()
    await db.refresh(user)
    return user


class AdminUserUpdate(BaseModel):
    """Only what's being changed."""
    callsign: Optional[str] = None
    name: Optional[str] = None
    email: Optional[EmailStr] = None


@router.patch("/admin/users/{user_id}", response_model=UserOut)
async def admin_update_user(user_id: int, data: AdminUserUpdate, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Correct someone's call sign, name or email, for when they can't do it
    themselves on their Account page."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    await change_account(user, db, name=data.name, callsign=data.callsign, email=data.email, by_admin=True)
    return user


@router.delete("/admin/users/{user_id}", status_code=204)
async def admin_delete_user(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Permanently delete a user account."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(400, "Cannot delete your own account")
    org_ids = set((await db.execute(select(OrganizationMembership.org_id).filter(OrganizationMembership.user_id == user.id))).scalars().all())
    await db.delete(user)
    await db.flush()
    await _delete_orphaned_orgs(org_ids, db)
    await db.commit()


@router.patch("/admin/users/{user_id}/notify", response_model=UserOut)
async def admin_toggle_notify(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Toggle email notification opt-in for new registrations (admin accounts only)."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    if not user.is_admin:
        raise HTTPException(400, "Only admins can receive registration notifications")
    user.notify_new_registrations = not user.notify_new_registrations
    await db.commit()
    await db.refresh(user)
    return user


class OrgReassignUser(BaseModel):
    org_id: int
    role: Literal["member", "admin"] = "member"


@router.patch("/admin/users/{user_id}/org", response_model=AdminUserOut)
async def admin_reassign_user_org(user_id: int, data: OrgReassignUser, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Move a user wholesale into a different organization — removes every
    other org membership they hold and switches current_org_id to the
    target, so a deployment that started single-tenant can be split into
    per-region orgs after the fact (issue #1 follow-up). Super-admin only,
    since it crosses tenant boundaries by definition; existing nets they own
    are NOT moved along with them — reassign those separately below."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    org = (await db.execute(select(Organization).filter(Organization.id == data.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Organization not found")

    old_org_ids = set((await db.execute(select(OrganizationMembership.org_id).filter(OrganizationMembership.user_id == user.id))).scalars().all())
    # Explicit child cleanup (issue follow-up): ON DELETE CASCADE on
    # OrganizationMembershipRole isn't actually enforced by SQLite for a bulk
    # Core-level DELETE like this one (no PRAGMA foreign_keys=ON) -- relying
    # on it silently orphans role rows in dev/test and, worse, can collide
    # with a rowid a later INSERT reuses. Postgres enforces it either way, so
    # this is a no-op there; being explicit costs nothing and is correct on
    # both.
    old_membership_ids = (await db.execute(
        select(OrganizationMembership.id).filter(OrganizationMembership.user_id == user.id)
    )).scalars().all()
    if old_membership_ids:
        await db.execute(delete(OrganizationMembershipRole).where(OrganizationMembershipRole.membership_id.in_(old_membership_ids)))
    await db.execute(delete(OrganizationMembership).where(OrganizationMembership.user_id == user.id))
    new_membership = OrganizationMembership(org_id=org.id, user_id=user.id, role=data.role, approved=True)
    db.add(new_membership)
    await db.flush()
    if data.role != "admin":
        # Same default as the other immediate-approval paths (issue
        # follow-up) -- this endpoint has no per-role UI of its own, so a
        # plain moved-in member should come out with normal net access,
        # same as before this role revamp existed.
        await _grant_default_net_control_op(new_membership.id, db)
    user.current_org_id = org.id
    user.is_active = True
    await db.flush()
    await _delete_orphaned_orgs(old_org_ids - {org.id}, db)
    await db.commit()
    await db.refresh(user)

    return AdminUserOut(
        **UserOut.model_validate(user).model_dump(),
        org_name=org.name,
        org_website_url=org.website_url,
    )


class OrgAddMembership(BaseModel):
    org_id: int
    role: Literal["member", "admin"] = "member"


class AddMembershipResult(BaseModel):
    user_id: int
    org_id: int
    org_name: str
    role: str


@router.post("/admin/users/{user_id}/orgs", response_model=AddMembershipResult, status_code=201)
async def admin_add_user_to_org(user_id: int, data: OrgAddMembership, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Add a user to an ADDITIONAL organization without touching their
    existing memberships — distinct from the wholesale move above (issue #1
    follow-up). For an operator who legitimately needs to work across more
    than one org (e.g. a regional coordinator), not for splitting a
    single-tenant deployment apart. If the user already has a pending
    membership in the target org (e.g. a self-service /orgs/join request),
    this approves it in place rather than erroring."""
    user = (await db.execute(select(User).filter(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")
    org = (await db.execute(select(Organization).filter(Organization.id == data.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Organization not found")

    membership = (await db.execute(select(OrganizationMembership).filter(
        OrganizationMembership.org_id == org.id, OrganizationMembership.user_id == user.id,
    ))).scalar_one_or_none()
    # Already in: the only change is making a member an admin, which is how an
    # organization whose last admin has gone gets a new one. Never the other
    # way round, so picking the default role can't quietly demote someone.
    if membership and membership.approved and not (data.role == "admin" and membership.role != "admin"):
        raise HTTPException(400, "User is already a member of this organization")
    if membership:
        membership.role = data.role
        membership.approved = True
    else:
        membership = OrganizationMembership(org_id=org.id, user_id=user.id, role=data.role, approved=True)
        db.add(membership)
        await db.flush()
    if data.role != "admin":
        await _grant_default_net_control_op(membership.id, db)   # same default as every other approval
    await db.flush()
    await _settle_current_org(user, org.id, db)
    user.is_active = True
    await db.commit()

    return AddMembershipResult(user_id=user.id, org_id=org.id, org_name=org.name, role=data.role)


class OrgReassignNet(BaseModel):
    org_id: int


class NetReassignResult(BaseModel):
    id: int
    org_id: int
    org_name: str
    owner_not_member: bool


@router.patch("/admin/nets/{net_id}/org", response_model=NetReassignResult)
async def admin_reassign_net_org(net_id: int, data: OrgReassignNet, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Move a net into a different organization (issue #1 follow-up). Does
    not touch ownership or sharing — if the net's owner isn't a member of
    the target org, owner_not_member comes back True so the admin panel can
    flag it (the owner will need to be added to the target org, or ownership
    transferred, before they can manage it themselves again)."""
    net = (await db.execute(select(Net).filter(Net.id == net_id))).scalar_one_or_none()
    if not net:
        raise HTTPException(404, "Net not found")
    org = (await db.execute(select(Organization).filter(Organization.id == data.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(404, "Organization not found")

    net.org_id = org.id
    await db.commit()

    owner_is_member = (await db.execute(select(OrganizationMembership).filter(
        OrganizationMembership.org_id == org.id,
        OrganizationMembership.user_id == net.owner_id,
        OrganizationMembership.approved == True,
    ))).scalar_one_or_none() is not None

    return NetReassignResult(id=net.id, org_id=org.id, org_name=org.name, owner_not_member=not owner_is_member)


@router.get("/admin/email-status")
def admin_email_status(admin: User = Depends(require_admin)):
    """Return whether SMTP is configured (no credentials exposed)."""
    return {
        "configured": helpers._smtp_configured(),
        "from_address": helpers.SMTP_FROM or helpers.SMTP_USER or None,
        "host": helpers.SMTP_HOST or None,
    }


# ---------------------------------------------------------------------------
# Database stats (native, lightweight Postgres visibility for Admin)
#
# Not a pghero replacement -- pghero is a Ruby/Rack tool, which would mean
# running a second language runtime as its own service for a single-process,
# club-scale deployment (see TECH_DEBT.md). This covers the handful of stats
# people actually check day to day -- connection counts, table sizes, and
# (if the pg_stat_statements extension is installed) slow queries -- with
# zero new dependencies or services. A no-op on SQLite deployments.
# ---------------------------------------------------------------------------

class DbConnectionStats(BaseModel):
    total: int
    active: int
    idle: int


class DbTableStat(BaseModel):
    name: str
    size: str
    row_estimate: int


class DbSlowQuery(BaseModel):
    query: str
    calls: int
    mean_time_ms: float
    total_time_ms: float


class DbStatsOut(BaseModel):
    dialect: str                     # "postgresql" | "sqlite" | whatever SQLAlchemy names it
    database_size: Optional[str] = None
    connections: Optional[DbConnectionStats] = None
    tables: list[DbTableStat] = []
    pg_stat_statements_available: bool = False
    slow_queries: list[DbSlowQuery] = []
    slow_queries_note: Optional[str] = None   # e.g. extension not installed, or a version-mismatch error


@router.get("/admin/db-stats", response_model=DbStatsOut)
async def admin_db_stats(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Instance-wide DB diagnostics -- super-admin only, same as
    Branding/Email/Net Repository/Reassign, since this exposes internals
    across every org, not just the caller's own."""
    dialect = engine.dialect.name
    if dialect != "postgresql":
        return DbStatsOut(dialect=dialect)

    database_size = (await db.execute(text("SELECT pg_size_pretty(pg_database_size(current_database()))"))).scalar()

    conn_row = (await db.execute(text(
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE state = 'active') AS active, "
        "count(*) FILTER (WHERE state = 'idle') AS idle "
        "FROM pg_stat_activity WHERE datname = current_database()"
    ))).one()
    connections = DbConnectionStats(total=conn_row.total, active=conn_row.active, idle=conn_row.idle)

    table_rows = (await db.execute(text(
        "SELECT relname AS name, pg_size_pretty(pg_total_relation_size(relid)) AS size, "
        "n_live_tup AS row_estimate FROM pg_stat_user_tables "
        "ORDER BY pg_total_relation_size(relid) DESC LIMIT 15"
    ))).all()
    tables = [DbTableStat(name=r.name, size=r.size, row_estimate=r.row_estimate or 0) for r in table_rows]

    ext_available = bool((await db.execute(text(
        "SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'"
    ))).scalar())

    slow_queries: list[DbSlowQuery] = []
    slow_queries_note = None
    if ext_available:
        try:
            # mean_exec_time/total_exec_time are the PG13+ column names
            # (renamed from mean_time/total_time) -- this app's own
            # deployment target is recent enough that an older PG isn't
            # worth branching for; if the columns don't exist, the
            # exception below surfaces a clear message instead of a 500.
            slow_rows = (await db.execute(text(
                "SELECT query, calls, "
                "round(mean_exec_time::numeric, 2) AS mean_time_ms, "
                "round(total_exec_time::numeric, 2) AS total_time_ms "
                "FROM pg_stat_statements "
                "WHERE query NOT ILIKE '%pg_stat_statements%' "
                "ORDER BY mean_exec_time DESC LIMIT 15"
            ))).all()
            slow_queries = [
                DbSlowQuery(
                    query=(r.query or "")[:300],
                    calls=r.calls,
                    mean_time_ms=float(r.mean_time_ms or 0),
                    total_time_ms=float(r.total_time_ms or 0),
                )
                for r in slow_rows
            ]
            # Postgres itself redacts the query TEXT (never the numeric
            # calls/timing columns above, which stay visible regardless) to
            # this exact literal string for any row not owned by the
            # current role, unless it's a superuser or holds pg_read_all_stats
            # (issue follow-up -- every row showed this with no explanation
            # at all, since the query above succeeds and returns real rows,
            # just with unreadable text; the extension-not-installed branch
            # below already has a clear note, this didn't). Most likely
            # cause on a deployment that (correctly) runs the app as a
            # scoped-down, non-superuser role: migrate.py or initial setup
            # ran as a broader/owner role, so pg_stat_statements' recorded
            # userid for these rows doesn't match the app's own connecting
            # role. The numeric columns are still genuinely useful even
            # with the query text redacted, so the rows are kept, not
            # dropped -- this just explains what the reader is looking at.
            if any(q.query == "<insufficient privilege>" for q in slow_queries):
                slow_queries_note = (
                    "Query text is redacted (“<insufficient privilege>”) because this "
                    "database role can't view statements it didn't itself run -- grant it the "
                    "pg_read_all_stats role: `GRANT pg_read_all_stats TO <your_app_db_role>;` "
                    "(run once, as a superuser). Call counts/timings above are accurate regardless."
                )
        except Exception as exc:
            await db.rollback()  # the failed statement leaves the transaction unusable otherwise
            # SQLAlchemy's asyncpg adapter wraps the real driver error in its
            # own Error class, whose __str__ embeds "<class '...'>: message"
            # for log-friendliness -- __cause__ is the original asyncpg
            # exception underneath, whose str() is just the plain message.
            orig = getattr(exc, "orig", None)
            detail = str(getattr(orig, "__cause__", None) or orig or exc)
            slow_queries_note = f"Could not read pg_stat_statements: {detail}"
    else:
        slow_queries_note = (
            "pg_stat_statements extension is not installed -- run "
            "`CREATE EXTENSION pg_stat_statements;` as a superuser (and add it to "
            "shared_preload_libraries) to enable slow-query tracking."
        )

    return DbStatsOut(
        dialect=dialect,
        database_size=database_size,
        connections=connections,
        tables=tables,
        pg_stat_statements_available=ext_available,
        slow_queries=slow_queries,
        slow_queries_note=slow_queries_note,
    )


# ---------------------------------------------------------------------------
# Net Repository — self-service API key requests
# ---------------------------------------------------------------------------

class NetRepoKeyRequestIn(BaseModel):
    name: str = Field(..., max_length=100)
    contact_callsign: Optional[str] = Field(default=None, max_length=12)
    instance_url: Optional[str] = Field(default=None, max_length=500)
    request_notes: Optional[str] = Field(default=None, max_length=1000)


class NetRepoStatusOut(BaseModel):
    url_configured: bool
    has_key: bool
    key_source: Optional[str] = None       # "env" | "self-service" | None
    request_status: str                     # "none" | "pending" | "claimed" | "rejected"


class NetRepoActionResult(BaseModel):
    ok: bool
    status: Optional[str] = None
    message: str
    request_id: Optional[int] = None
    api_key: Optional[str] = None   # present exactly once, on the poll that claims a newly-approved key


@router.get("/admin/net-repository/status", response_model=NetRepoStatusOut)
async def admin_net_repository_status(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Current Net Repository integration status. Never exposes the raw API
    key or claim token — those are internal to net_repository.py."""
    return NetRepoStatusOut(
        url_configured=bool(net_repository.NET_REPOSITORY_URL),
        has_key=bool(await net_repository.get_api_key(db)),
        key_source=await net_repository.get_key_source(db),
        request_status=await net_repository.get_request_status(db),
    )


@router.post("/admin/net-repository/request-key", response_model=NetRepoActionResult)
async def admin_request_net_repository_key(
    data: NetRepoKeyRequestIn,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Request a Net Repository API key on this instance's behalf via its
    self-service POST /keys/request. Enters that instance's admin review
    queue; check status with admin_check_net_repository_key below."""
    result = await net_repository.request_api_key(
        data.name, data.contact_callsign, data.instance_url, data.request_notes, db,
    )
    return NetRepoActionResult(**result)


@router.post("/admin/net-repository/check-status", response_model=NetRepoActionResult)
async def admin_check_net_repository_key(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Poll Net Repository for the outcome of a pending key request. Once
    approved, this stores the issued key so pushes start working immediately
    — no restart needed."""
    result = await net_repository.check_key_request_status(db)
    return NetRepoActionResult(**result)


@router.delete("/admin/net-repository/key", status_code=204)
async def admin_clear_net_repository_key(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Forget the self-service key and any in-flight request, to start over.
    Does not affect NET_REPOSITORY_API_KEY if set via .env."""
    await net_repository.clear_stored_key(db)


# ---------------------------------------------------------------------------
# UI translation (argos-translate, opt-in TRANSLATION_ENABLED) — server-wide
# catalog visibility + hard uninstall only. Enabling/disabling a language for
# actual use is org-scoped now (routers/orgs.py's GET/POST/DELETE
# /orgs/{org_id}/languages) so any org admin can self-serve instead of
# needing a super admin every time (multi-tenancy follow-up).
# ---------------------------------------------------------------------------

class LanguageAdminOut(BaseModel):
    code: str
    display_name: str
    model_status: str
    error_message: Optional[str] = None
    org_count: int = 0  # how many orgs currently have this language opted in

    model_config = {"from_attributes": True}


@router.get("/admin/languages", response_model=list[LanguageAdminOut])
async def admin_list_languages(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """The full installed-model catalog, for operational visibility (which
    heavy ML models are actually taking up disk/RAM on this server, and how
    many orgs currently rely on each one) -- not how a language actually
    gets turned on for anyone; that's each org admin's own call now."""
    langs = (await db.execute(select(EnabledLanguage).order_by(EnabledLanguage.display_name))).scalars().all()
    counts = dict((await db.execute(
        select(OrgEnabledLanguage.code, func.count(OrgEnabledLanguage.org_id)).group_by(OrgEnabledLanguage.code)
    )).all())
    return [
        LanguageAdminOut(
            code=l.code, display_name=l.display_name, model_status=l.model_status,
            error_message=l.error_message, org_count=counts.get(l.code, 0),
        )
        for l in langs
    ]


@router.delete("/admin/languages/{code}", status_code=204)
async def admin_uninstall_language(code: str, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Hard uninstall from the server's catalog -- removes every org's
    opt-in to this language, not just one. cached translation_cache rows
    are left in place (cheap to keep, instant to reinstall later), but the
    language disappears from every org's switcher immediately. An org that
    just wants to stop offering a language to its own users, leaving other
    orgs unaffected, should use DELETE /orgs/{org_id}/languages/{code}
    instead."""
    lang = (await db.execute(select(EnabledLanguage).filter(EnabledLanguage.code == code))).scalar_one_or_none()
    if lang:
        await db.execute(delete(OrgEnabledLanguage).filter(OrgEnabledLanguage.code == code))
        await db.delete(lang)
        await db.commit()
