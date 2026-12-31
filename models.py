"""
SQLAlchemy models for NetControl Online
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, DateTime, Date, Time, Float, ForeignKey, Text, Boolean, UniqueConstraint, TypeDecorator, JSON
)
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()


def utcnow():
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """DateTime(timezone=True) that guarantees a UTC-aware Python datetime on read,
    regardless of backend. Postgres's TIMESTAMPTZ round-trips tzinfo correctly on its
    own; SQLite has no real timestamp-with-timezone type, so a "timezone=True" column
    silently comes back naive there even though every value written was UTC (utcnow()).
    A naive datetime serializes to JSON with no offset marker, which browsers then
    parse as *local* time instead of UTC -- every timestamp in the app would render
    off by the viewer's UTC offset. Used everywhere DateTime(timezone=True) was used
    before; a no-op when the driver already returns a tz-aware value."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class User(Base):
    """Net control operators"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    callsign = Column(String(12), unique=True, nullable=False, index=True)
    gmrs_callsign = Column(String(12), nullable=True)  # separate GMRS family license, if held (issue #23)
    # Self-service opt-in (issue follow-up): this user holds their own DAPNET
    # account + physical POCSAG pager, registered independently with DAPNET
    # (this app has no way to provision or verify that). Only callsigns with
    # this set appear in a net's paging roster -- see routers/dapnet.py's
    # GET /nets/{id}/page/eligible -- so operators don't page someone who
    # can't actually receive it.
    has_dapnet_pager = Column(Boolean, default=False, nullable=False)
    name = Column(String(100), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)
    # Self-service (issue follow-up); shown in the Schedule sign-up roster
    # (net_control_signups) to whoever has edit access to that net, so a
    # missing NCS/broadcaster can be called directly. Free text, no format
    # validation -- operators span many countries/formats.
    phone = Column(String(30), nullable=True)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=False, nullable=False)  # False until admin approves
    is_admin = Column(Boolean, default=False, nullable=False)
    notify_new_registrations = Column(Boolean, default=False, nullable=False)  # email opt-in for new signups
    theme = Column(String(20), default="lcars", nullable=False)  # lcars | dark | light | high-contrast | pink | purple | blue | matrix | earth | system
    tips = Column(Boolean, nullable=True)   # explanations on the fields; null = not asked yet
    language = Column(String(10), nullable=True)  # ISO code (e.g. "es"); null = English / browser default
    email_verified = Column(Boolean, default=True, nullable=False)  # False only when SMTP is configured and a verification email was actually sent
    verification_token = Column(String(64), nullable=True)
    verification_sent_at = Column(UTCDateTime, nullable=True)
    # Set-password invite (admin-created accounts, issue #1 follow-up). Same
    # hash-only-stored pattern as verification_token above. hashed_password is
    # an unusable random placeholder until this is redeemed via /auth/set-password.
    password_set_token = Column(String(64), nullable=True)
    password_set_sent_at = Column(UTCDateTime, nullable=True)
    # Forgot-password self-service reset link (issue follow-up). Same
    # hash-only-stored pattern as verification_token/password_set_token
    # above, but deliberately its own separate token+timestamp pair rather
    # than reusing password_set_token -- this one is self-triggered by
    # anyone who knows the account's callsign/email, not vouched for by an
    # admin, so it gets a much shorter expiry (PASSWORD_RESET_TOKEN_TTL_HOURS
    # in routers/auth.py) than the admin-invite link's 14 days.
    password_reset_token = Column(String(64), nullable=True)
    password_reset_sent_at = Column(UTCDateTime, nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Multi-tenancy (issue #1). is_admin above is the *super admin* tier — unchanged,
    # still bypasses org scoping everywhere. current_org_id is which org this user is
    # "working as" right now; read fresh off this row each request (no JWT claim),
    # same as is_admin already is. Nullable only for the moment between registration
    # and the org create/join step completing; every active user ends up with one.
    current_org_id = Column(Integer, ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True)

    nets = relationship("Net", back_populates="owner", cascade="all, delete-orphan")
    sessions = relationship("NetSession", back_populates="operator")
    memberships = relationship("OrganizationMembership", back_populates="user", cascade="all, delete-orphan", foreign_keys="OrganizationMembership.user_id")

    def __repr__(self):
        return f"<User callsign={self.callsign}>"


class Organization(Base):
    """A tenant (issue #1) — e.g. one ARES section or region sharing a deployment
    with others but not each other's nets. Users join via OrganizationMembership;
    nets belong to exactly one org via Net.org_id."""
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    slug = Column(String(100), unique=True, nullable=False, index=True)  # URL-safe, used in /directory/{slug}, /live/{slug}
    # Required when creating a new org (enforced in main.py, not here) so a
    # super admin reviewing a founding registration has something to verify
    # the org against. Nullable at the DB level only so the pre-existing
    # "Default Organization" from the backward-compat migration doesn't need
    # a fabricated value.
    website_url = Column(String(300), nullable=True)
    # Org-admin-set announcement shown at the top of every authenticated page
    # to this org's members (issue follow-up — welcome messages). Distinct
    # from the instance-wide login/welcome-popup messages, which are
    # super-admin-set and stored in SystemSetting instead, since those apply
    # across every org rather than being a property of one.
    banner_message = Column(Text, nullable=True)
    # Org-admin-set per-org branding (issue follow-up) -- the per-org
    # counterpart to instance-wide Branding's tagline (routers/orgs.py's
    # BRANDING_KEYS), shown under this org's name on its own public
    # /directory/{slug} and /live/{slug} pages and in the header while
    # working within it. The logo half of per-org branding has no column
    # here -- same "glob the uploads dir" pattern as the instance logo,
    # namespaced per org (see routers/helpers.py's _org_logo_file()).
    tagline = Column(String(200), nullable=True)
    # aprs.fi API key (issue follow-up), shared by every net in this org that
    # uses aprs_fi as its APRS source -- one key per org rather than
    # re-entered per net. Org-admin-set; deliberately NOT exposed on
    # OrganizationOut (unlike the fields above) since it's a real secret, not
    # a public-facing setting -- see routers/orgs.py's dedicated
    # GET/PUT /orgs/{id}/aprs-key for the org-admin-only read/write path.
    aprs_fi_api_key = Column(String(100), nullable=True)
    # DAPNET (POCSAG paging network) credentials (issue follow-up) -- one
    # login shared by every net in this org that sends a page, same
    # one-key-per-org reasoning as aprs_fi_api_key above (and deliberately
    # NOT exposed on OrganizationOut for the same reason -- see routers/orgs.py's
    # dedicated GET/PUT /orgs/{id}/dapnet-credentials). dapnet_transmitter_groups
    # is free text (comma-separated, e.g. "dl-all") because the right group
    # name is region-specific to wherever this org's DAPNET transmitters are.
    dapnet_login = Column(String(100), nullable=True)
    dapnet_password = Column(String(200), nullable=True)
    dapnet_transmitter_groups = Column(String(200), nullable=True)
    # Fediverse participation (issue follow-up) -- this org's own ActivityPub
    # actor (@slug@host), posting to Mastodon/etc. when a net session starts
    # and ends (see activitypub_delivery.py). Off by default; enabling it via
    # PUT /orgs/{id}/activitypub generates the RSA keypair below the first
    # time only -- it's never regenerated afterward (existing followers'
    # cached publicKeyPem would silently break otherwise), so
    # disable/re-enable just flips this flag and resumes posting to the same
    # follower list. Plaintext PEM columns, matching aprs_fi_api_key's
    # existing precedent of no field-level encryption anywhere in this app.
    activitypub_enabled = Column(Boolean, default=False, nullable=False)
    activitypub_private_key = Column(Text, nullable=True)
    activitypub_public_key = Column(Text, nullable=True)
    # Org-admin-set custom hashtags (issue follow-up), applied to EVERY net's
    # Fediverse posts under this org, in addition to that net's own stock
    # (net_type/Activation-based) and per-net custom hashtags -- see
    # activitypub_delivery.py's _hashtags_for_net() for how all three are
    # combined. Free-text, space/comma-separated, '#' optional; parsed and
    # validated at post-composition time rather than here, same as
    # aprs_fi_api_key's plain-string-column precedent above.
    activitypub_hashtags = Column(String(300), nullable=True)
    # Org-admin-set (issue follow-up): False hides this org from the public
    # "join an existing organization" picker at registration (GET /orgs,
    # routers/orgs.py's list_orgs) AND blocks self-registration into it
    # outright (_get_or_create_org in routers/helpers.py rejects a matching
    # org_slug), making it effectively invite-only -- the org's own admin
    # still has a working path in via Admin's "Add Operator" (creates the
    # account directly, approved immediately), which is entirely unaffected
    # since it never goes through the public registration endpoint.
    registration_open = Column(Boolean, nullable=False, default=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    memberships = relationship("OrganizationMembership", back_populates="org", cascade="all, delete-orphan")
    nets = relationship("Net", back_populates="org")

    def __repr__(self):
        return f"<Organization {self.slug}>"


class OrganizationMembership(Base):
    """A user's membership in one organization (issue #1) — the org-admin tier,
    separate from User.is_admin (super admin, bypasses org scoping entirely).
    approved=False means pending: the org hasn't accepted this user yet, mirroring
    the existing User.is_active pending-approval flow but per-org instead of
    instance-wide. A user may hold multiple memberships (multiple orgs).

    Role revamp (issue follow-up): `role` ('admin' | 'member') is now purely
    the org-MANAGEMENT tier (still managed via the "Make Admin"/"Remove
    Admin" action) — it no longer implies net_control_op automatically the
    way it originally did. All four participant roles (Net Control Op,
    Tactical Operator, Broadcaster, and — issue follow-up — Fediverse
    Operator) live symmetrically in the separate `extra_roles` table below,
    independent of `role` and of each other, so a membership can hold any
    combination (e.g. Net Control Op AND Broadcaster) — something a single
    string column can't express. A membership's full canonical role set is
    {"admin"} (if role=="admin") | {extra_roles}. Approval defaults to
    granting net_control_op (see admin_approve_user/approve_org_member/
    _create_invited_user) so a plain "approve this person" still gets
    someone normal net access without the approver having to think about
    it — it's just no longer the only option, same as the other three.
    Fediverse Operator, like Net Control Op, is org-wide with no NetShare
    counterpart (there's one Fediverse actor per org, not per net) — unlike
    Tactical Operator/Broadcaster, which only become active once also
    shared onto a specific net."""
    __tablename__ = "organization_memberships"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False, default="member")  # 'admin' | 'member' -- org management tier only
    approved = Column(Boolean, default=False, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Comma-joined role names (e.g. "tactical_operator,broadcaster") the user asked
    # for on the registration/join form -- purely an informational hint shown to
    # the org admin during approval, never authoritative on its own; the admin's
    # actual grant is always the extra_roles rows below, set explicitly.
    requested_roles = Column(String(200), nullable=True)

    org = relationship("Organization", back_populates="memberships")
    user = relationship("User", back_populates="memberships", foreign_keys=[user_id])
    extra_roles = relationship("OrganizationMembershipRole", back_populates="membership", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", name="uq_org_membership_org_user"),
    )

    def __repr__(self):
        return f"<OrganizationMembership org={self.org_id} user={self.user_id} role={self.role}>"


class OrganizationMembershipRole(Base):
    """One participant role (issue follow-up) granted to an
    OrganizationMembership, independent of its base 'admin'/'member' role --
    'net_control_op' | 'tactical_operator' | 'broadcaster' |
    'fediverse_operator'. Org-approved here is what makes
    net_control_op/tactical_operator/broadcaster *offerable* when a net is
    later shared with this user (routers/nets.py's update_net_shares checks
    it for the latter two specifically -- net_control_op's net-level
    counterpart, NetShare.can_edit, is deliberately NOT gated by this, see
    NetShare's docstring) -- holding a role here alone grants no net access
    by itself. fediverse_operator (issue follow-up) is the one exception to
    that "grants nothing by itself" rule -- it has no NetShare counterpart
    at all (org-wide, like net_control_op), so holding it directly grants
    access to routers/fediverse.py's client endpoints for this org, gated
    via that router's own require_fediverse_access dependency."""
    __tablename__ = "organization_membership_roles"

    id = Column(Integer, primary_key=True, index=True)
    membership_id = Column(Integer, ForeignKey("organization_memberships.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False)  # 'net_control_op' | 'tactical_operator' | 'broadcaster' | 'fediverse_operator'

    membership = relationship("OrganizationMembership", back_populates="extra_roles")

    __table_args__ = (
        UniqueConstraint("membership_id", "role", name="uq_org_membership_extra_role"),
    )

    def __repr__(self):
        return f"<OrganizationMembershipRole membership={self.membership_id} role={self.role}>"


class Net(Base):
    """A repeating amateur radio net"""
    __tablename__ = "nets"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    frequency = Column(String(20), nullable=True)   # e.g. "146.520 MHz"
    description = Column(Text, nullable=True)
    net_type = Column(String(10), nullable=False, default='ham')  # 'ham' | 'gmrs'
    is_ares = Column(Boolean, default=False, nullable=False)  # Activation & Incident Response toggle — evac zone tracking, tactical positions, traffic log (issue follow-up: both net types, was ham-only)
    # Storm Watch: net control logs storm reports (StormReport) and publishes them
    # on /storm-reports/<org>. The rest say what the public sees; each starts at
    # the more private choice.
    storm_watch = Column(Boolean, default=False, server_default="false", nullable=False)
    storm_auto_publish = Column(Boolean, default=False, server_default="false", nullable=False)     # else each one waits for Publish
    storm_show_callsign = Column(Boolean, default=False, server_default="false", nullable=False)    # else "Trained spotter" / "Radio operator"
    storm_exact_location = Column(Boolean, default=False, server_default="false", nullable=False)   # else the nearest town and a rounded map point
    storm_public_hours = Column(Integer, default=24, server_default="24", nullable=False)           # kept up this long after the session ends
    storm_report_url = Column(String(300), nullable=True)   # where the group sends reports to the Weather Service; none = the national form
    # A message net control reads out every so often. The timer is on the session.
    repeat_message = Column(Text, nullable=True)       # same markup and {{variables}} as script
    repeat_minutes = Column(Integer, nullable=True)    # set whenever repeat_message is
    # A change of net control or of a position shows by the check-in form this long ahead; 0 = never.
    handoff_minutes = Column(Integer, default=10, server_default="10", nullable=False)
    dmr_talkgroup = Column(String(20), nullable=True)  # Default DMR talk group for check-ins (ham only)
    script = Column(Text, nullable=True)  # Net control script, shown alongside the check-in screen
    has_broadcast = Column(Boolean, default=False, nullable=False)  # e.g. a Newsline segment carried during the net
    broadcast_label = Column(String(100), nullable=True)  # e.g. "Amateur Radio Newsline"
    reminder_enabled = Column(Boolean, default=False, nullable=False)  # email signed-up operators before net start
    reminder_minutes_before = Column(Integer, nullable=True)  # lead time in minutes, e.g. 30
    public_listed = Column(Boolean, default=False, nullable=False)  # shown in the public /directory (no login)
    # Fediverse participation (issue follow-up) -- per-net opt-in to post a
    # start/end announcement to the org's ActivityPub actor. Same
    # "always show the toggle, silently no-op if the org-level feature isn't
    # configured" shape as reminder_enabled against SMTP-not-configured; has
    # no effect unless the parent Organization.activitypub_enabled is also on.
    activitypub_announce = Column(Boolean, default=False, nullable=False)
    # Net-owner-set custom hashtags (issue follow-up) for this net's own
    # posts specifically, layered on top of the org-wide ones above plus a
    # stock set of amateur-radio-centric tags computed from net_type/is_ares
    # (see activitypub_delivery.py's _hashtags_for_net()). Same free-text
    # shape as Organization.activitypub_hashtags.
    activitypub_hashtags = Column(String(200), nullable=True)
    aprs_map_enabled = Column(Boolean, default=False, nullable=False)  # shows an APRS station map on the public live page (issue #22)
    # Default APRS map viewport (issue follow-up) — where the station map opens
    # before any position has been reported yet, replacing the hardcoded
    # continental-US-ish fallback in static/js/aprs-map.js. Set either by typing
    # coordinates in the net edit form, or by panning/zooming the live map to the
    # desired view and clicking "Set as Default View" there. All three are set
    # together or not at all; only aprs_default_zoom is ever checked for
    # "is a default configured" since 0/0 are valid coordinates (null island)
    # but never a meaningful zoom level.
    aprs_default_lat = Column(Float, nullable=True)
    aprs_default_lon = Column(Float, nullable=True)
    aprs_default_zoom = Column(Integer, nullable=True)
    # Optional metadata, forwarded to Net Repository (net_repository.py) to
    # make the public directory listing more useful/searchable. state and
    # region are ALSO used locally now (issue #27) -- evac_zone_sources.py
    # reads state to pick an evacuation zone data source and region to scope
    # the sync to one county -- so unlike band/mode/ctcss_tone, editing
    # these two isn't gated behind Net.public_listed in the net edit form.
    band = Column(String(10), nullable=True)         # e.g. "2m", "70cm"
    mode = Column(String(20), nullable=True)          # e.g. "FM", "DMR"
    ctcss_tone = Column(String(10), nullable=True)     # e.g. "100.0"
    region = Column(String(100), nullable=True)        # e.g. "Snohomish County"
    state = Column(String(50), nullable=True)          # US state
    website = Column(String(300), nullable=True)       # falls back to org-wide branding website if unset
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # Multi-tenancy (issue #1) — every net belongs to exactly one organization, set
    # from the creating user's current_org_id at creation time and never user-editable
    # directly. nullable=True only so existing rows can be backfilled by migrate.py's
    # default-org migration before the NOT NULL constraint is added.
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    owner = relationship("User", back_populates="nets")
    org = relationship("Organization", back_populates="nets")
    storm_shifts = relationship("StormShift", back_populates="net", cascade="all, delete-orphan")
    sessions = relationship("NetSession", back_populates="net", cascade="all, delete-orphan")
    schedules = relationship("NetSchedule", back_populates="net", cascade="all, delete-orphan")
    evac_zones = relationship("EvacZone", back_populates="net", cascade="all, delete-orphan")
    evac_zone_boundaries = relationship("EvacZoneBoundary", back_populates="net", cascade="all, delete-orphan")
    incidents = relationship("Incident", back_populates="net", cascade="all, delete-orphan")
    shares = relationship("NetShare", back_populates="net", cascade="all, delete-orphan")
    dmr_config = relationship("DmrConfig", back_populates="net", uselist=False, cascade="all, delete-orphan")
    aprs_config = relationship("AprsConfig", back_populates="net", uselist=False, cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Net name={self.name}>"


class NetSession(Base):
    """A single activation / running of a net"""
    __tablename__ = "net_sessions"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    operator_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(200), nullable=True)   # optional human-readable label
    notes = Column(Text, nullable=True)
    started_at = Column(UTCDateTime, default=utcnow, nullable=False)
    ended_at = Column(UTCDateTime, nullable=True)
    # Manual broadcaster override for this session — takes precedence over the schedule
    # sign-up for the session's date. Covers the case where the broadcaster isn't known
    # until the net is about to begin (issue #17).
    broadcaster_override_callsign = Column(String(20), nullable=True)
    broadcaster_override_name = Column(String(100), nullable=True)
    # Activation Mode (issue #21) — set once at session start, immutable after.
    # A routine session on an Activation & Incident Response net (is_ares=true,
    # is_activation=false) behaves exactly as before; only an activation session
    # gets tactical positions, shift sign-on/off, and the simplified roster.
    is_activation = Column(Boolean, default=False, nullable=False)
    # Backfilled entry for a net that already happened with no access to the web
    # tool (issue #20) — created already "ended" (started_at/ended_at both set to
    # the reported date/time) so there's no live view, but still accepts checkins
    # (add_checkin()'s ended-session guard is bypassed for these specifically),
    # each stamped with started_at rather than utcnow(). ended_at can't double as
    # "no more checkins" for these (it's set from creation), so is_offline_locked
    # is the separate "finished entering data" signal — end_session() sets it
    # instead of ended_at for an offline session, and add_checkin() checks it
    # instead of ended_at.
    is_offline = Column(Boolean, default=False, nullable=False)
    is_offline_locked = Column(Boolean, default=False, nullable=False)
    # Manual Net Control override for this session — same precedence pattern as
    # broadcaster_override_* above. Mainly for offline entries, where whoever's
    # backfilling the log usually isn't who actually ran the net, but not
    # restricted to those.
    ncs_override_callsign = Column(String(20), nullable=True)
    ncs_override_name = Column(String(100), nullable=True)
    # The net's repeating message: when it was last read, and how many times. Kept
    # here so every operator's timer agrees. Never read yet = counts from started_at.
    repeat_sent_at = Column(UTCDateTime, nullable=True)
    repeat_count = Column(Integer, default=0, server_default="0", nullable=False)

    net = relationship("Net", back_populates="sessions")
    operator = relationship("User", back_populates="sessions")
    checkins = relationship("Checkin", back_populates="session", cascade="all, delete-orphan")
    traffic_messages = relationship("TrafficMessage", back_populates="session", cascade="all, delete-orphan")
    storm_reports = relationship("StormReport", back_populates="session", cascade="all, delete-orphan")
    tactical_positions = relationship("TacticalPosition", back_populates="session", cascade="all, delete-orphan")
    net_control_shifts = relationship("NetControlShift", back_populates="session", cascade="all, delete-orphan")

    @property
    def is_active(self):
        return self.ended_at is None

    def __repr__(self):
        return f"<NetSession id={self.id} net={self.net_id}>"


class ActivationSchedule(Base):
    """A named, reusable preset of tactical positions + Net Control rotation for
    a net's activations (issue follow-up) — e.g. "Full Activation",
    "Weather Watch", "Shelter Ops Only". A net can have several side by side;
    starting an activation session picks one (or none) from a dropdown.
    Applying one COPIES its TacticalPosition/NetControlShift rows into new live
    rows for that session (see start_session()) — the schedule itself is left
    untouched and stays available for the net's next activation, unlike the
    single one-time queue this replaced."""
    __tablename__ = "activation_schedules"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    # ORM-level cascade (not just the DB's ON DELETE CASCADE on the FK columns
    # below) so deleting a schedule reliably deletes its template rows on
    # every backend this app runs on, including SQLite in tests, which doesn't
    # enforce FK-level cascades by default -- same reasoning as every other
    # parent/children pair in this file (e.g. NetSession.tactical_positions).
    tactical_positions = relationship("TacticalPosition", cascade="all, delete-orphan")
    net_control_shifts = relationship("NetControlShift", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<ActivationSchedule {self.name!r} net={self.net_id}>"


class TacticalPosition(Base):
    """A tactical assignment slot for one Activation Mode session (issue #21)
    — e.g. "SHELTER 1". Who currently holds it, and its shift history, are
    derived from Checkin rows (tactical_position_id + signed_off_at), not
    stored here.

    A row is exactly one of two things, distinguished by which of session_id /
    activation_schedule_id is set (issue follow-up):
      - LIVE: session_id set, activation_schedule_id NULL — a real position on
        a running/ended activation session, same as always.
      - TEMPLATE MEMBER: session_id NULL, activation_schedule_id set — belongs
        to a named, reusable ActivationSchedule (see its docstring). Starting
        an activation session with a schedule chosen COPIES each of its
        template-member rows into new live rows (net_id/tactical_callsign/
        location/assigned_callsign/assigned_name/scheduled_start carried over,
        activation_schedule_id left NULL on the copy) — the template rows
        themselves are untouched and reusable next time.
    net_id is set on every row either way, so access control never needs to
    join through session or schedule to find the owning net.

    Auto-created (one per activation session) to track Net Control itself through the
    same sign-on/off/shift-history mechanism as any other position — NCS commonly hands
    off mid-activation, unlike the single day-level schedule sign-up routine sessions use.
    Not user-creatable and not deletable; enforced in main.py, not here. Never a template
    member (see above) -- its initial occupant already comes from the existing day-level
    Net Control Signup schedule, which is plannable pre-net-start."""
    __tablename__ = "tactical_positions"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="CASCADE"), nullable=True)
    activation_schedule_id = Column(Integer, ForeignKey("activation_schedules.id", ondelete="CASCADE"), nullable=True)
    tactical_callsign = Column(String(50), nullable=False)   # e.g. "SHELTER 1"
    location = Column(String(200), nullable=True)
    assigned_callsign = Column(String(12), nullable=True)    # planned/expected operator
    assigned_name = Column(String(100), nullable=True)
    scheduled_start = Column(UTCDateTime, nullable=True)   # planned shift sign-on time
    is_net_control = Column(Boolean, default=False, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    session = relationship("NetSession", back_populates="tactical_positions")

    def __repr__(self):
        return f"<TacticalPosition {self.tactical_callsign}>"


class NetControlShift(Base):
    """A planned future Net Control shift for one activation session (issue #21
    follow-up). Kept separate from TacticalPosition.assigned_callsign/scheduled_start
    (a single "planned next" value) because Net Control classically rotates on a
    fixed cadence throughout a long activation -- operators want a whole rotation
    queued up in advance, not just one "who's next" slot. Handing off Net Control
    (via the auto-created is_net_control TacticalPosition's sign-on) pre-fills from
    whichever shift here has the earliest scheduled_start, then removes it -- this
    table is a forward-looking queue, not a permanent log; the actual handoff, and
    its history, lives on the TacticalPosition/Checkin side as always.

    session_id / activation_schedule_id follow the exact same LIVE-vs-TEMPLATE-MEMBER
    split as TacticalPosition above -- see its docstring."""
    __tablename__ = "net_control_shifts"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="CASCADE"), nullable=True)
    activation_schedule_id = Column(Integer, ForeignKey("activation_schedules.id", ondelete="CASCADE"), nullable=True)
    callsign = Column(String(12), nullable=False)
    name = Column(String(100), nullable=True)
    scheduled_start = Column(UTCDateTime, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Push-notification tracking (issue follow-up) -- mirrors
    # NetControlSignup.reminder_sent_at exactly (set once, never cleared, so
    # a 5-minute cron is safe to re-run without double-sending). Push-only:
    # there's no email column here (never has been -- this table is always
    # free-text callsign/name, no user_id to resolve an address from) and no
    # existing email path for "your rotation shift is starting soon" to
    # extend. send_reminders.py sets this regardless of whether the
    # callsign matched a registered user, so an unmatched one isn't
    # rechecked every run forever.
    reminder_sent_at = Column(UTCDateTime, nullable=True)

    session = relationship("NetSession", back_populates="net_control_shifts")

    def __repr__(self):
        return f"<NetControlShift {self.callsign} at {self.scheduled_start}>"


class Checkin(Base):
    """An individual station checking into a net session"""
    __tablename__ = "checkins"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="CASCADE"), nullable=False)
    callsign = Column(String(12), nullable=False, index=True)
    name = Column(String(100), nullable=True)
    signal_report = Column(String(20), nullable=True)  # e.g. "59", "57"
    comments = Column(Text, nullable=True)
    has_traffic = Column(Boolean, default=False, nullable=False)
    traffic_called = Column(Boolean, default=False, nullable=False)  # operator has passed this station's traffic
    # True if this callsign had never checked into this net (any session) before
    # this row — computed once at creation time in _create_checkin(), not
    # recomputed later, so it stays historically accurate even if earlier
    # check-ins are later deleted. Lets net control welcome first-timers.
    is_first_checkin = Column(Boolean, default=False, nullable=False)
    evac_zone = Column(String(100), nullable=True)   # Activation & Incident Response evacuation zone
    dmr_talkgroup = Column(String(20), nullable=True)  # DMR talk group, e.g. "3100"
    dmr_region = Column(String(100), nullable=True)    # Region/state/area for DMR nets
    checked_in_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Tactical position shift tracking (issue #21, activation sessions only). Each
    # sign-on is its own Checkin row — checked_in_at is the shift's start, and
    # signed_off_at (once set) is its end. A position's current occupant is the
    # checkin with tactical_position_id set and signed_off_at still null; earlier
    # rows for the same position are that position's shift history, kept for free.
    tactical_position_id = Column(Integer, ForeignKey("tactical_positions.id", ondelete="SET NULL"), nullable=True)
    signed_off_at = Column(UTCDateTime, nullable=True)
    # Manually-reported GPS position (issue follow-up) -- for an operator with
    # no APRS capability but who can read off their own coordinates. Set
    # after check-in via PATCH /checkins/{id}/position, not at check-in time
    # itself (keeps the fast check-in form uncluttered); shown on the same
    # station map as APRS-derived positions, tagged as "manual" there.
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)

    session = relationship("NetSession", back_populates="checkins")

    # No DB-level unique constraint on (session_id, callsign) — GMRS nets allow the
    # same callsign multiple times (shared family licence). Uniqueness for ham nets
    # is enforced at the application layer in add_checkin(). Tactical sign-ons
    # (sign_on_tactical_position()) bypass that check entirely — the same operator
    # legitimately holding two positions, or re-signing onto one later, is expected.

    def __repr__(self):
        return f"<Checkin callsign={self.callsign} session={self.session_id}>"


class EvacZone(Base):
    """Tracks the most recent evacuation zone reported by each callsign for a given net."""
    __tablename__ = "evac_zones"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    callsign = Column(String(12), nullable=False, index=True)
    zone = Column(String(100), nullable=False)
    updated_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="evac_zones")

    __table_args__ = (
        UniqueConstraint("net_id", "callsign", name="uq_evac_zone_net_callsign"),
    )

    def __repr__(self):
        return f"<EvacZone callsign={self.callsign} zone={self.zone}>"


class EvacZoneBoundary(Base):
    """A real evacuation zone polygon synced from an external government
    GIS API (issue #27) -- the authoritative zone catalog for a net's
    area, distinct from EvacZone above (a per-callsign free-text roster
    of what an operator typed at check-in time). Synced on demand (POST
    /nets/{id}/evac-zone-sync in routers/evac_zones.py), not on a
    schedule -- the source data (e.g. California's data.ca.gov) updates
    every ~5 minutes during an active incident, so a cron-based sync
    would be stale exactly when it matters. Each sync replaces every row
    for (net_id, source) in one transaction -- see
    evac_zone_sources.sync_net_evac_zones()."""
    __tablename__ = "evac_zone_boundaries"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, index=True)
    source = Column(String(30), nullable=False)             # e.g. "data_ca_gov" -- which adapter produced this row
    external_id = Column(String(100), nullable=False)       # the source's own zone ID (e.g. ZONE_ID)
    name = Column(String(200), nullable=True)                # zone name, when the source provides one
    county = Column(String(100), nullable=True)
    status = Column(String(50), nullable=True)                # "Evacuation Order" | "Evacuation Warning" | ...
    geometry = Column(JSON, nullable=False)                    # GeoJSON Polygon/MultiPolygon geometry object
    source_updated_at = Column(UTCDateTime, nullable=True)     # the source's own last-edited timestamp, if given
    synced_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="evac_zone_boundaries")

    __table_args__ = (
        UniqueConstraint("net_id", "source", "external_id", name="uq_evac_zone_boundary_net_source_external_id"),
    )

    def __repr__(self):
        return f"<EvacZoneBoundary net_id={self.net_id} source={self.source} external_id={self.external_id}>"


class Incident(Base):
    """An incident that doesn't require a full net activation (issue #28)
    -- e.g. a localized fire or flooding, tracked without spinning up a
    NetSession at all. Its affected area is one or more of the net's own
    already-synced EvacZoneBoundary rows (issue #27), selected via
    IncidentZone below -- never a freehand-drawn shape, so the geometry
    is always real, current, government-sourced data. Belongs to a Net,
    same as EvacZoneBoundary/TacticalPosition/EvacZone, not a separate
    org-level entity -- reuses this app's existing net-scoped
    access-control (_get_editable_net) rather than a parallel system."""
    __tablename__ = "incidents"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active")   # active | resolved
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    resolved_at = Column(UTCDateTime, nullable=True)

    net = relationship("Net", back_populates="incidents")
    zones = relationship("IncidentZone", back_populates="incident", cascade="all, delete-orphan")
    stations = relationship("IncidentStation", back_populates="incident", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Incident id={self.id} title={self.title!r} status={self.status}>"


class IncidentZone(Base):
    """One evacuation zone boundary selected as part of an incident's
    affected area (issue #28) -- a join table since a real incident (a
    growing fire, say) often spans more than one zone as it develops."""
    __tablename__ = "incident_zones"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    evac_zone_boundary_id = Column(Integer, ForeignKey("evac_zone_boundaries.id", ondelete="CASCADE"), nullable=False)

    incident = relationship("Incident", back_populates="zones")
    evac_zone_boundary = relationship("EvacZoneBoundary")

    __table_args__ = (
        UniqueConstraint("incident_id", "evac_zone_boundary_id", name="uq_incident_zone_incident_boundary"),
    )

    def __repr__(self):
        return f"<IncidentZone incident_id={self.incident_id} evac_zone_boundary_id={self.evac_zone_boundary_id}>"


class IncidentStation(Base):
    """A station potentially affected by an incident (issue #28) -- the
    "mini net" roster: checked off as contacted, with notes on their
    situation. Populated by incident_matching.scan_incident() (add-only,
    never overwrites an operator's edits on re-scan) from two signals --
    match_reason records which: "zone_report" (EvacZone's free-text
    per-callsign roster matched one of the incident's zone names/ids --
    the only signal that needs no coordinates at all) or "position" (this
    callsign's most recent Checkin.lat/lon, anywhere in the org within
    the recency window, fell inside one of the zone polygons) -- or
    "manual" for a station an operator added by hand. status is a small
    enum + notes (modeled on TrafficMessage.status/.notes, not
    Checkin.traffic_called's plain boolean) since "notes about their
    situation" implies more than a single contacted/not bit."""
    __tablename__ = "incident_stations"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    callsign = Column(String(12), nullable=False)
    name = Column(String(100), nullable=True)             # best-effort, from recent Checkin history
    match_reason = Column(String(20), nullable=False)     # "zone_report" | "position" | "manual"
    status = Column(String(20), nullable=False, default="not_contacted")
    # not_contacted -> attempted -> contacted -> confirmed_safe | needs_assistance
    notes = Column(Text, nullable=True)
    last_position_lat = Column(Float, nullable=True)      # snapshot for the map, only set if matched by position
    last_position_lon = Column(Float, nullable=True)
    added_at = Column(UTCDateTime, default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    incident = relationship("Incident", back_populates="stations")

    __table_args__ = (
        UniqueConstraint("incident_id", "callsign", name="uq_incident_station_incident_callsign"),
    )

    def __repr__(self):
        return f"<IncidentStation incident_id={self.incident_id} callsign={self.callsign} status={self.status}>"


class IncidentFeedDismissal(Base):
    """Tracks what an operator has already done with one item from the
    live hazard feed (issue follow-up -- fires/earthquakes/power outages/
    weather alerts polled live from public sources, see
    incident_feed_sources.py) so it stops reappearing on the next
    refresh. Deliberately the ONLY thing this feature persists -- the
    fetched items themselves are never stored, refetched live every time
    (same reasoning as EvacZoneBoundary's own "cron would be stale"
    choice, just more so: see incident_feed_sources.py's module
    docstring). (net_id, source, external_id) identifies one feed item;
    status distinguishes "created an Incident from this" (incident_id
    set) from "not relevant, hide it" (incident_id left null)."""
    __tablename__ = "incident_feed_dismissals"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, index=True)
    source = Column(String(30), nullable=False)              # which fetch_* in incident_feed_sources.py produced this item
    external_id = Column(String(100), nullable=False)        # the source's own stable id for the item
    status = Column(String(20), nullable=False)               # "dismissed" | "created"
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net")
    incident = relationship("Incident")

    __table_args__ = (
        UniqueConstraint("net_id", "source", "external_id", name="uq_feed_dismissal_net_source_extid"),
    )

    def __repr__(self):
        return f"<IncidentFeedDismissal net_id={self.net_id} source={self.source} external_id={self.external_id} status={self.status}>"


class TrafficMessage(Base):
    """A formal or informal traffic message handled during a net session.
    subject + notes (issue follow-up) double as the Subject/Message fields
    of an ICS-213 General Message export -- see routers/traffic.py's
    export_traffic_ics213 -- ready to paste into a Winlink message body or
    attach as a .txt file."""
    __tablename__ = "traffic_messages"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="CASCADE"), nullable=False)
    msg_number = Column(String(50), nullable=True)          # e.g. "NTS-001", "ICS-214-7"
    origin_callsign = Column(String(12), nullable=False)
    dest_info = Column(String(200), nullable=True)           # destination callsign or address
    subject = Column(String(200), nullable=True)             # ICS-213 "Subject" (issue follow-up)
    msg_type = Column(String(20), nullable=False, default="formal")   # formal | informal | health_welfare
    status = Column(String(20), nullable=False, default="received")   # received | relayed | delivered | undeliverable
    notes = Column(Text, nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    session = relationship("NetSession", back_populates="traffic_messages")

    def __repr__(self):
        return f"<TrafficMessage #{self.msg_number} from={self.origin_callsign}>"


class StormReport(Base):
    """One storm report taken during a Storm Watch net (routers/storm.py).
    Only `description` and `place` are ever public as typed; `notes`,
    `exact_location`, the exact point and the reporter's name are for net
    control, apart from what the net's storm_* settings allow."""
    __tablename__ = "storm_reports"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    callsign = Column(String(20), nullable=False)
    name = Column(String(100), nullable=True)
    trained = Column(Boolean, default=False, nullable=False)   # trained spotter
    kind = Column(String(20), nullable=False)                  # a key of routers/storm.py's KINDS
    detail = Column(String(20), nullable=True)                 # e.g. "funnel_cloud", "gust", "last_24h"
    amount = Column(Float, nullable=True)                      # in the kind's own unit (inches or mph)
    measured = Column(Boolean, default=False, nullable=False)  # else estimated
    description = Column(String(500), nullable=True)
    place = Column(String(200), nullable=False)                # nearest town or crossroads
    exact_location = Column(String(300), nullable=True)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    point_rough = Column(Boolean, default=False, server_default="false", nullable=False)   # found from a town's or road's name: near it, not the spot
    notes = Column(Text, nullable=True)
    urgent = Column(Boolean, default=False, nullable=False)
    observed_at = Column(UTCDateTime, nullable=False)          # when it was seen, not when it was called in
    nws_at = Column(UTCDateTime, nullable=True)                # when net control passed it to the Weather Service
    published_at = Column(UTCDateTime, nullable=True)
    withdrawn_at = Column(UTCDateTime, nullable=True)          # taken back: wrong, or shouldn't be shown
    cleared_at = Column(UTCDateTime, nullable=True)            # it was right, and it's over; stays public
    cleared_by = Column(String(20), nullable=True)             # call sign of whoever said so
    cleared_note = Column(String(300), nullable=True)          # public, like description
    client_ref = Column(String(40), nullable=True)             # from the browser, so one sent twice is saved once
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime, nullable=True)            # last correction to what it says

    session = relationship("NetSession", back_populates="storm_reports")

    __table_args__ = (UniqueConstraint("session_id", "client_ref", name="uq_storm_report_client_ref"),)

    def __repr__(self):
        return f"<StormReport {self.kind} from={self.callsign}>"


class StormShift(Base):
    """A time a Storm Watch net needs a net control operator, open until
    someone takes it (routers/storm_shifts.py). Not NetControlShift: that one
    belongs to an activation session or a saved schedule."""
    __tablename__ = "storm_shifts"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at = Column(UTCDateTime, nullable=False)
    ends_at = Column(UTCDateTime, nullable=False)
    callsign = Column(String(20), nullable=True)               # none = open
    name = Column(String(100), nullable=True)
    signed_on_at = Column(UTCDateTime, nullable=True)          # when they took over as net control
    reminder_sent_at = Column(UTCDateTime, nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="storm_shifts")


class StationRemark(Base):
    """Persistent operator notes (and preferred name) about a callsign, scoped to a net."""
    __tablename__ = "station_remarks"

    id = Column(Integer, primary_key=True, index=True)
    callsign = Column(String(12), nullable=False, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    remark = Column(Text, nullable=True)
    # Overrides the FCC/callsign-lookup name in the Expected Stations list and net
    # reports (ICS-205, CSV exports) — not the check-in record itself.
    preferred_name = Column(String(100), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(UTCDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("callsign", "net_id", name="uq_station_remark_callsign_net"),
    )

    def __repr__(self):
        return f"<StationRemark callsign={self.callsign} net={self.net_id}>"


class NetShare(Base):
    """Grants a registered user access to a net they don't own.
    user_id=NULL means the net is shared with ALL registered users."""
    __tablename__ = "net_shares"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)  # NULL = share with all
    # Whether this share also grants edit rights (net details, schedule, DMR
    # config, evac zones, station remarks) rather than just view/check-in
    # access (issue follow-up). Deleting the net and managing sharing itself
    # stay owner/admin-only regardless. This is the "net_control_op" role in
    # the role-revamp's vocabulary (issue follow-up) -- full access already
    # implies every other role, so it stays this plain boolean rather than
    # becoming one more row in extra_roles below. Deliberately NOT gated by
    # whether the target holds net_control_op at the org level, unlike
    # tactical_operator/broadcaster -- granting edit rights on a net predates
    # the whole role system and never had an org-level prerequisite; adding
    # one now would be an unrelated behavior change for existing deployments.
    can_edit = Column(Boolean, default=False, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="shares")
    extra_roles = relationship("NetShareRole", back_populates="net_share", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("net_id", "user_id", name="uq_net_share_net_user"),
    )

    def __repr__(self):
        target = f"user={self.user_id}" if self.user_id else "ALL"
        return f"<NetShare net={self.net_id} {target}>"


class NetShareRole(Base):
    """One extra minimal-access role (issue follow-up) granted by a NetShare
    -- 'tactical_operator' | 'broadcaster' only (full "net_control_op" access
    is NetShare.can_edit itself, see its docstring). A share can carry more
    than one, e.g. someone who's both Tactical Operator and Broadcaster on
    the same net. Only ever offerable for a role the target user's
    OrganizationMembership already holds (routers/nets.py's
    update_net_shares) -- enforced server-side, not by any DB constraint
    here, since that check spans two tables."""
    __tablename__ = "net_share_roles"

    id = Column(Integer, primary_key=True, index=True)
    net_share_id = Column(Integer, ForeignKey("net_shares.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False)  # 'tactical_operator' | 'broadcaster'

    net_share = relationship("NetShare", back_populates="extra_roles")

    __table_args__ = (
        UniqueConstraint("net_share_id", "role", name="uq_net_share_extra_role"),
    )

    def __repr__(self):
        return f"<NetShareRole share={self.net_share_id} role={self.role}>"


class PaperRoster(Base):
    """A roster printed for a net (routers/paper.py): who was on which line, so
    a scan of the paper can be matched up again. Nothing scanned is kept."""
    __tablename__ = "paper_rosters"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(20), unique=True, nullable=False, index=True)   # printed on every page
    stations = Column(JSON, nullable=False)      # [{"callsign", "name"}] in printed order
    blank_rows = Column(Integer, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)


class NetSchedule(Base):
    """Weekly recurring schedule for a net (e.g. every Monday at 19:30)"""
    __tablename__ = "net_schedules"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    # 0=Monday … 6=Sunday  (matches Python datetime.weekday())
    day_of_week = Column(Integer, nullable=False)
    start_time = Column(String(5), nullable=False)   # "HH:MM" in local tz
    timezone = Column(String(60), nullable=False, default="UTC")
    notes = Column(Text, nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="schedules")
    signups = relationship("NetControlSignup", back_populates="schedule", cascade="all, delete-orphan")

    def __repr__(self):
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return f"<NetSchedule {days[self.day_of_week]} {self.start_time}>"


class SystemSetting(Base):
    """Key-value store for site-wide configuration such as branding."""
    __tablename__ = "system_settings"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    def __repr__(self):
        return f"<SystemSetting key={self.key}>"


class NetControlSignup(Base):
    """A logged-in operator claiming net control for a specific upcoming date"""
    __tablename__ = "net_control_signups"

    id = Column(Integer, primary_key=True, index=True)
    schedule_id = Column(Integer, ForeignKey("net_schedules.id", ondelete="CASCADE"), nullable=False)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False)
    slot_date = Column(Date, nullable=False)          # the specific date (YYYY-MM-DD)
    # 'net_control' | 'broadcaster' | 'both' — 'both' means this one signup covers both duties
    role = Column(String(20), nullable=False, default="net_control")
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    callsign = Column(String(12), nullable=False)
    name = Column(String(100), nullable=True)
    email = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    signed_up_at = Column(UTCDateTime, default=utcnow, nullable=False)
    reminder_sent_at = Column(UTCDateTime, nullable=True)  # set once a reminder email has gone out

    schedule = relationship("NetSchedule", back_populates="signups")

    __table_args__ = (
        # One signup per schedule date per role (net_control and broadcaster fill independently;
        # 'both' occupies the date exclusively — enforced at the application layer)
        UniqueConstraint("schedule_id", "slot_date", "role", name="uq_signup_schedule_date_role"),
    )

    def __repr__(self):
        return f"<NetControlSignup {self.callsign} on {self.slot_date}>"


class ApiToken(Base):
    """Long-lived tokens for service accounts (e.g. DMR relay scripts)."""
    __tablename__ = "api_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=False)             # human label, e.g. "DMR Relay - shack Pi"
    token_hash = Column(String(64), nullable=False, unique=True)  # SHA-256 hex of the raw token
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    last_used_at = Column(UTCDateTime, nullable=True)

    user = relationship("User")

    def __repr__(self):
        return f"<ApiToken name={self.name} user={self.user_id}>"


class GmrsLicense(Base):
    """
    Local copy of the FCC ULS GMRS (service ZA) database.
    Populated by gmrs_sync.py; updated weekly from the FCC bulk download.
    """
    __tablename__ = "gmrs_licenses"

    callsign = Column(String(16), primary_key=True)
    licensee_name = Column(String(200), nullable=True)   # full name or entity name
    state = Column(String(50), nullable=True)
    expires = Column(String(20), nullable=True)           # raw date string from FCC (MM/DD/YYYY)
    status = Column(String(4), nullable=True)             # 'A'=Active, 'E'=Expired, etc.
    synced_at = Column(UTCDateTime, nullable=False, default=utcnow)

    def __repr__(self):
        return f"<GmrsLicense {self.callsign} {self.licensee_name}>"


class CallsignCache(Base):
    """Local cache of FCC/external callsign lookups to reduce external API dependency."""
    __tablename__ = "callsign_cache"

    callsign = Column(String(12), primary_key=True)
    status = Column(String(10), nullable=False)          # "found" | "not_found"
    name = Column(String(200), nullable=True)
    license_class = Column(String(10), nullable=True)
    state = Column(String(10), nullable=True)
    grid = Column(String(10), nullable=True)
    expires = Column(String(20), nullable=True)
    source = Column(String(50), nullable=True)
    cached_at = Column(UTCDateTime, nullable=False, default=utcnow)

    def __repr__(self):
        return f"<CallsignCache {self.callsign} status={self.status}>"


class DmrConfig(Base):
    """Per-net digital voice last-heard integration configuration (hotspot
    or network API). Despite the class/table name (kept for API/migration
    stability), this covers DMR and other digital voice modes (issue #26)
    — a WPSD/Pi-Star hotspot's last-heard feed reports whichever mode(s)
    it hears, tagged per-entry; `mode` below just narrows what's shown."""
    __tablename__ = "dmr_configs"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, unique=True)
    # wpsd | pistar | brandmeister
    source_type = Column(String(20), nullable=False, default="wpsd")
    # dmr | dstar | ysf | nxdn | p25 | m17 (issue #26). BrandMeister is
    # DMR-only, enforced server-side. Existing rows default to "dmr" to
    # preserve behavior from before other modes existed.
    mode = Column(String(10), nullable=False, default="dmr")
    # WPSD/Pi-Star: full API URL, e.g. http://wpsd.local/api or http://host/api/last_heard.php
    hotspot_url = Column(Text, nullable=True)
    # BrandMeister: talk group number to monitor
    talkgroup_id = Column(Integer, nullable=True)
    # Callsign to exclude from heard list (usually NCS operator)
    filter_callsign = Column(String(12), nullable=True)
    # True = browser fetches hotspot directly (for local-network hotspots)
    # False = backend proxies the request (for public/accessible URLs)
    direct_mode = Column(Boolean, nullable=False, default=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="dmr_config")

    def __repr__(self):
        return f"<DmrConfig net={self.net_id} type={self.source_type}>"


class AprsConfig(Base):
    """Per-net APRS station-map integration configuration (issue #22).
    Mirrors DmrConfig's shape — one row per net, presence of the row is the
    on/off switch (no separate boolean)."""
    __tablename__ = "aprs_configs"

    id = Column(Integer, primary_key=True, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="CASCADE"), nullable=False, unique=True)
    # aprs_fi | relay
    source_type = Column(String(20), nullable=False, default="relay")
    # aprs.fi: the API key itself is org-level now (Organization.aprs_fi_api_key,
    # issue follow-up -- multi-tenant instances shouldn't need the same key
    # re-entered into every net in an org), not stored per-net any more.
    # Callsign to exclude from the map (usually NCS operator)
    filter_callsign = Column(String(12), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    net = relationship("Net", back_populates="aprs_config")

    def __repr__(self):
        return f"<AprsConfig net={self.net_id} type={self.source_type}>"


class TranslationCache(Base):
    """Translation memory for the argos-translate integration -- the English
    source text itself is the cache key (hashed), not an invented key name,
    same principle gettext/_() has used for decades. One row serves both UI
    chrome strings and on-demand user-content translation (net scripts,
    welcome messages, announcements) -- same operation either way."""
    __tablename__ = "translation_cache"

    id = Column(Integer, primary_key=True, index=True)
    cache_key = Column(String(64), unique=True, nullable=False, index=True)  # sha256(lang|context|source_text)
    target_lang = Column(String(10), nullable=False, index=True)
    source_text = Column(Text, nullable=False)
    translated_text = Column(Text, nullable=False)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    def __repr__(self):
        return f"<TranslationCache lang={self.target_lang} key={self.cache_key[:8]}>"


class EnabledLanguage(Base):
    """The catalog of argos-translate models actually installed on this
    server -- one row per language code, server-wide, regardless of how many
    orgs use it. Installing a model is real, shared work (a download + a
    background pretranslate job), so it only ever happens once per code no
    matter which org's admin was the one to trigger it. Which orgs' users
    actually see a 'ready' row in their switcher is a separate, per-org
    question -- see OrgEnabledLanguage below."""
    __tablename__ = "enabled_languages"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(10), unique=True, nullable=False)  # "es", "fr", ...
    display_name = Column(String(50), nullable=False)  # "Español"
    # pending (just created) | installing (model download/pretranslate running) | ready | error
    model_status = Column(String(20), nullable=False, default="pending")
    error_message = Column(Text, nullable=True)
    enabled_at = Column(UTCDateTime, default=utcnow, nullable=False)

    def __repr__(self):
        return f"<EnabledLanguage {self.code} status={self.model_status}>"


class OrgEnabledLanguage(Base):
    """One org's opt-in to a language from the EnabledLanguage catalog --
    this is what actually makes a language show up in that org's switcher
    and auto-detect list. Deliberately isolated per org (multi-tenancy,
    issue #1): Org A's admin enabling Spanish doesn't affect Org B's users
    at all. Enabling a not-yet-installed code creates the shared
    EnabledLanguage catalog row (and kicks off its install) the first time
    any org asks for it; every org after that just adds its own row here,
    no re-install. Disabling only removes this org's own opt-in -- the
    installed model and cached translations stay in place for other orgs
    still using it (see routers/orgs.py's org-scoped languages endpoints)."""
    __tablename__ = "org_enabled_languages"
    __table_args__ = (UniqueConstraint("org_id", "code", name="uq_org_enabled_language"),)

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(10), nullable=False, index=True)  # references EnabledLanguage.code
    enabled_at = Column(UTCDateTime, default=utcnow, nullable=False)

    def __repr__(self):
        return f"<OrgEnabledLanguage org_id={self.org_id} code={self.code}>"


class PushSubscription(Base):
    """One browser/device's Web Push subscription for a user (issue
    follow-up) -- powers a second, app-native channel alongside the
    existing email reminders (send_reminders.py) for "you're Net Control/
    Broadcaster soon" and, during an activation, "your rotation shift is
    starting soon". One row per browser+origin subscription, not a single
    boolean on User -- a user enabling notifications on two devices gets
    two rows, and both get pushed; unlike the single instance-wide admin
    notify-email toggle, there's no one canonical "on/off" per user, only
    per subscription. endpoint is globally unique per subscription, so
    re-subscribing the same browser (POST /push/subscribe) upserts by it
    rather than creating a duplicate row."""
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(String(500), unique=True, nullable=False)
    p256dh = Column(String(255), nullable=False)
    auth = Column(String(255), nullable=False)
    user_agent = Column(String(255), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)
    last_used_at = Column(UTCDateTime, nullable=True)  # bumped on a successful send; informational only

    def __repr__(self):
        return f"<PushSubscription user_id={self.user_id}>"


class ActivityPubFollower(Base):
    """A remote Fediverse account following one org's ActivityPub actor
    (issue follow-up). inbox_url/shared_inbox_url are cached from the
    follower's own actor document at Follow time (see
    routers/activitypub.py's inbox handler) so a later Create/Note
    broadcast doesn't need to re-fetch every follower's actor doc --
    deliveries are grouped by shared_inbox_url (falling back to
    inbox_url) so one post to a Mastodon instance with many local
    followers is a single HTTP request, not one per follower."""
    __tablename__ = "activitypub_followers"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_id = Column(String(500), nullable=False)   # the remote actor's own AP id (URI)
    inbox_url = Column(String(500), nullable=False)
    shared_inbox_url = Column(String(500), nullable=True)
    created_at = Column(UTCDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("org_id", "actor_id", name="uq_ap_follower_org_actor"),
    )

    def __repr__(self):
        return f"<ActivityPubFollower org_id={self.org_id} actor_id={self.actor_id}>"


class ActivityPubPost(Base):
    """A Create/Note this org's actor has published (issue follow-up) --
    "net starting now" / "net just ended" announcements, plus (issue
    follow-up) an outgoing reply ('reply') to something a remote actor
    left on one of our posts, or an ad-hoc operator-composed update
    ('manual'). Stores just enough (content_html, kind, published_at,
    in_reply_to*) to deterministically rebuild the same Note/Create JSON
    on a later GET /ap/objects/notes/{uuid} -- every AP object id must
    stay dereferenceable indefinitely, so no full JSON blob is persisted,
    just what's needed to regenerate it. net_id/session_id are nullable
    with ON DELETE SET NULL so a later net or session deletion never
    breaks an already-published post's permalink -- both are always NULL
    for 'reply'/'manual' posts, which aren't tied to any one net."""
    __tablename__ = "activitypub_posts"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="SET NULL"), nullable=True)
    session_id = Column(Integer, ForeignKey("net_sessions.id", ondelete="SET NULL"), nullable=True)
    uuid = Column(String(36), unique=True, nullable=False, index=True)
    kind = Column(String(10), nullable=False)   # 'start' | 'end' | 'reply' | 'manual'
    content_html = Column(Text, nullable=False)
    published_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Fediverse interaction client (issue follow-up) -- set only for
    # kind='reply': the remote Note/actor URI this replies to, so
    # build_note_object() can include AP's `inReplyTo` and address `cc`
    # correctly. Both stay NULL for every other kind, which keeps
    # build_note_object()'s existing start/end behavior byte-for-byte
    # unchanged (see its own docstring).
    in_reply_to = Column(String(500), nullable=True)
    in_reply_to_actor = Column(String(500), nullable=True)

    def __repr__(self):
        return f"<ActivityPubPost org_id={self.org_id} kind={self.kind} uuid={self.uuid}>"


class ActivityPubInteraction(Base):
    """An incoming reply or Like a remote Fediverse actor left on one of
    THIS org's own posts (issue follow-up) -- lets an org admin or a
    fediverse_operator see and act on engagement without leaving the app.
    Deliberately scoped to interactions on the org's own posts (post_id,
    NOT NULL) -- this is not a general inbox/timeline of everything the
    actor could ever see; anything the inbox handler receives that isn't
    a reply/Like on one of our own Notes is still silently ignored, same
    as before this feature existed (see routers/activitypub.py's
    post_inbox). Caches the remote actor's handle/name/inbox at receipt
    time (from the actor document already fetched for signature
    verification) rather than refetching, same precedent as
    ActivityPubFollower."""
    __tablename__ = "activitypub_interactions"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    post_id = Column(Integer, ForeignKey("activitypub_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(10), nullable=False)   # 'reply' | 'like'
    remote_actor_id = Column(String(500), nullable=False)
    remote_actor_handle = Column(String(200), nullable=True)   # e.g. "alice@mastodon.social"
    remote_actor_name = Column(String(200), nullable=True)
    # The reply Note's or Like activity's own id -- globally unique per
    # AP, so this doubles as the dedupe key below (Mastodon retries
    # deliveries on a timeout/5xx; a repeat delivery of the same activity
    # is then just a no-op instead of a duplicate row).
    remote_object_id = Column(String(500), nullable=False)
    remote_inbox_url = Column(String(500), nullable=True)   # resolved inbox to deliver a reply/Like-back to
    # Reply text; NULL for a like. Despite the name (kept for symmetry with
    # ActivityPubPost.content_html), this is PLAIN TEXT, not HTML -- the
    # remote actor's Note `content` is untrusted third-party HTML, so
    # routers/activitypub.py's post_inbox runs it through
    # activitypub_delivery.sanitize_remote_content() before storing, and
    # the frontend renders it as plain text (never raw innerHTML).
    content_html = Column(Text, nullable=True)
    received_at = Column(UTCDateTime, default=utcnow, nullable=False)
    # Set when an operator Likes this interaction back (kind='reply' only
    # in practice -- liking a Like isn't a thing) -- lets the UI show
    # "already liked" and the endpoint no-op on a repeat click.
    liked_at = Column(UTCDateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("kind", "remote_object_id", name="uq_ap_interaction_object"),
    )

    def __repr__(self):
        return f"<ActivityPubInteraction org_id={self.org_id} kind={self.kind} post_id={self.post_id}>"


class DapnetPageLog(Base):
    """One row per attempted POCSAG page sent via DAPNET (issue follow-up) --
    this sends real pages over shared, volunteer-run transmitter
    infrastructure, so who-sent-what-to-whom-when is worth recording even
    though this is a new logging pattern rather than a reused one (no
    generic audit log exists elsewhere in this app). net_id/sent_by_user_id
    are nullable with ON DELETE SET NULL, same reasoning as
    ActivityPubPost.net_id -- a later net deletion or user removal should
    never break this history. Recorded for both success and failure
    (error_message set only on failure) so a misconfigured org's failed
    attempts are visible too, not just successful sends."""
    __tablename__ = "dapnet_page_log"

    id = Column(Integer, primary_key=True, index=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    net_id = Column(Integer, ForeignKey("nets.id", ondelete="SET NULL"), nullable=True)
    sent_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recipient_callsigns = Column(Text, nullable=False)  # comma-separated
    text = Column(String(200), nullable=False)
    emergency = Column(Boolean, default=False, nullable=False)
    success = Column(Boolean, nullable=False)
    error_message = Column(Text, nullable=True)
    sent_at = Column(UTCDateTime, default=utcnow, nullable=False)

    def __repr__(self):
        return f"<DapnetPageLog org_id={self.org_id} success={self.success} sent_at={self.sent_at}>"
