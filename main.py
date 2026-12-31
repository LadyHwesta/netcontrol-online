"""
NetControl Online — FastAPI backend (app assembly)

This file wires up the FastAPI app itself (logging, lifespan, middleware,
static mounts) and the SPA/service-worker/manifest/SEO routes that don't
belong to any one feature domain. Every domain's actual routes live in
routers/<domain>.py, included below — see TECH_DEBT.md's (resolved)
"Single-file backend" entry for the design behind this split.
"""

import html
import logging
import logging.handlers
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import settings_store
from bootstrap import ensure_default_admin
from database import SessionLocal, get_db, init_db
from models import Net, Organization

from routers.deps import limiter
from routers.helpers import STATIC_DIR, UPLOADS_DIR, _get_setting, _public_base_url

from routers import (
    activitypub, admin, aprs, assignments, auth, callsign_lookup, checkins, dapnet, digital_voice, evac_zones,
    expected_stations, fediverse, history, incident_feed, incidents, maintenance, nets, orgs, paper, public, push, schedules,
    sessions, storm, storm_shifts, support, tactical, traffic, translation, system_settings,
)

load_dotenv()

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
# Without this, only loggers with their own explicit handler (routers/auth.py's
# AUTH_LOG_FILE handler) produce visible output. Everything else falls back to
# Python's WARNING-level "handler of last resort", so INFO messages — a
# successful Net Repository push, a sent email — never appear anywhere, not
# even in the systemd journal, even though the equivalent failures (logged at
# WARNING) already do.
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
# Optional (issue follow-up) -- a plain file mirroring everything the
# systemd journal already captures from stdout/stderr, for grepping/tailing
# without journalctl access. Same WatchedFileHandler shape as
# routers/auth.py's narrower AUTH_LOG_FILE (auto-reopens if logrotate moves
# the file out from under it), just wired to the root logger so every
# logger's output goes there, not just auth failures.
LOG_FILE = os.getenv("LOG_FILE", "")   # e.g. /var/log/nettracker/app.log
_log_handlers = [logging.StreamHandler()]
if LOG_FILE:
    _log_handlers.append(logging.handlers.WatchedFileHandler(LOG_FILE))
logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    handlers=_log_handlers,
)
# It logs whole addresses, and those can have keys or a storm report's place in them.
logging.getLogger("httpx").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
LOGO_PATH = UPLOADS_DIR / "logo"


@asynccontextmanager
async def lifespan(_app):
    await init_db()
    UPLOADS_DIR.mkdir(exist_ok=True)
    # Default admin seeding (issue follow-up) -- see bootstrap.py's own
    # docstring for why this replaces "the first registrant becomes admin"
    # as the primary bootstrap path. Uses its own short-lived session
    # (get_db() is a FastAPI request dependency, not callable directly here).
    async with SessionLocal() as db:
        await settings_store.refresh(db)
        await ensure_default_admin(db)
    yield


app = FastAPI(title="NetControl Online", version="2.71.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(settings_store.SettingsRefreshMiddleware)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ---------------------------------------------------------------------------
# Domain routers
# ---------------------------------------------------------------------------
app.include_router(auth.router)
app.include_router(orgs.router)
app.include_router(nets.router)
app.include_router(sessions.router)
app.include_router(checkins.router)
app.include_router(tactical.router)
app.include_router(evac_zones.router)
app.include_router(expected_stations.router)
app.include_router(paper.router)
app.include_router(dapnet.router)
app.include_router(traffic.router)
app.include_router(storm.router)
app.include_router(storm_shifts.router)
app.include_router(history.router)
app.include_router(callsign_lookup.router)
app.include_router(schedules.router)
app.include_router(digital_voice.router)
app.include_router(aprs.router)
app.include_router(admin.router)
app.include_router(system_settings.router)
app.include_router(public.router)
app.include_router(support.router)
app.include_router(translation.router)
app.include_router(push.router)
app.include_router(activitypub.router)
app.include_router(fediverse.router)
app.include_router(incidents.router)
app.include_router(incident_feed.router)
app.include_router(assignments.router)
app.include_router(maintenance.router)


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

_HTML_FILE = Path(__file__).parent / "index.html"
_STATIC_DIR = Path(__file__).parent


def _serve_html(name: str) -> HTMLResponse:
    """Read and serve a standalone HTML page from the app directory."""
    return HTMLResponse(content=(_STATIC_DIR / name).read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def serve_frontend():
    """Serve the SPA (My Nets + Session views)."""
    return HTMLResponse(content=_HTML_FILE.read_text(encoding="utf-8"))


@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def serve_admin():
    return _serve_html("admin.html")


@app.get("/system", response_class=HTMLResponse, include_in_schema=False)
def serve_system():
    """Runs the site itself: organizations, accounts, settings. Separate from
    /admin, which is for running one organization. Every endpoint behind it
    requires User.is_admin; the page itself holds nothing private."""
    return _serve_html("system.html")


@app.get("/tokens", response_class=HTMLResponse, include_in_schema=False)
def serve_tokens():
    return _serve_html("tokens.html")


@app.get("/help", response_class=HTMLResponse, include_in_schema=False)
def serve_help():
    return _serve_html("help.html")


@app.get("/report", response_class=HTMLResponse, include_in_schema=False)
def serve_report():
    return _serve_html("report.html")


@app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def serve_privacy():
    """Standalone, unauthenticated page (unlike every other _serve_html page
    above, which all redirect to / client-side without a token) -- linked
    from the login/register screen precisely so a visitor can read it before
    creating an account. See help.html's "Privacy" tab for the same content
    shown to already-logged-in users browsing Help."""
    return _serve_html("privacy.html")


@app.get("/incidents", response_class=HTMLResponse, include_in_schema=False)
def serve_incidents():
    return _serve_html("incidents.html")


@app.get("/assignments", response_class=HTMLResponse, include_in_schema=False)
def serve_assignments():
    """Minimal self-service view for the Tactical Operator / Broadcaster
    roles (issue follow-up) — sign up for available tactical positions and/or
    broadcaster schedule slots on nets they hold those roles on. A
    Net Control Op keeps using the main My Nets page unchanged; this is
    additional, not a replacement (see assignments.html's own header comment)."""
    return _serve_html("assignments.html")


@app.get("/fediverse", response_class=HTMLResponse, include_in_schema=False)
def serve_fediverse():
    """The Fediverse interaction client (issue follow-up) -- reply to/Like
    replies received on the org's own posts, and compose ad-hoc posts.
    Available to an org admin or a fediverse_operator; the page itself
    (not this route) renders a friendly not-available state for anyone
    else, same precedent as /assignments."""
    return _serve_html("fediverse.html")


@app.get("/manifest.json", include_in_schema=False)
async def serve_manifest(db: AsyncSession = Depends(get_db)):
    """PWA web manifest (issue #9). Generated dynamically rather than a static
    file so name/short_name pick up the org's own Branding settings instead of
    a hardcoded name — icons stay fixed to the built-in mark (reliable/square)
    regardless of any uploaded club logo."""
    org_name = await _get_setting("org_name", db) or "NetControl Online"
    return {
        "name": org_name,
        "short_name": org_name if len(org_name) <= 15 else "NetControl Online",
        "description": "Track amateur radio and GMRS net check-ins",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0a0a1a",
        "theme_color": "#0a0a1a",
        "icons": [
            {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-512-maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }


@app.get("/sw.js", include_in_schema=False)
def serve_service_worker():
    """Service worker (issue #9), served from the root path (not /static/) so
    its default registration scope is "/" and it can control every page."""
    content = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    return Response(content=content, media_type="application/javascript")


@app.get("/robots.txt", include_in_schema=False)
def robots_txt(request: Request):
    """Everything here requires a login except the public /directory,
    /live and /storm-reports pages (org-scoped net info) — steer crawlers to just those, and
    point them at the sitemap for the actual per-org URLs to index."""
    lines = [
        "User-agent: *",
        "Allow: /directory",
        "Allow: /live",
        "Allow: /storm-reports",
        "Disallow: /",
        "",
        f"Sitemap: {_public_base_url(request)}/sitemap.xml",
    ]
    return Response(content="\n".join(lines) + "\n", media_type="text/plain")


@app.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml(request: Request, db: AsyncSession = Depends(get_db)):
    """Lists each organization's public directory/live pages (issue #1) — the
    same set /public/organizations already computes: orgs with at least one
    net actually opted into the public directory, so nothing thin or private
    gets listed."""
    base = _public_base_url(request)
    orgs_list = (
        (await db.execute(select(Organization).join(Net, Net.org_id == Organization.id).filter(Net.public_listed == True).distinct().order_by(Organization.name))).scalars().all()
    )
    entries = [(f"{base}/directory", "0.5", "weekly"), (f"{base}/live", "0.3", "daily")]
    for org in orgs_list:
        entries.append((f"{base}/directory/{org.slug}", "0.9", "weekly"))
        entries.append((f"{base}/live/{org.slug}", "0.4", "hourly"))
    body = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, priority, changefreq in entries:
        body.append(f"  <url><loc>{html.escape(loc)}</loc><changefreq>{changefreq}</changefreq><priority>{priority}</priority></url>")
    body.append("</urlset>")
    return Response(content="\n".join(body) + "\n", media_type="application/xml")
