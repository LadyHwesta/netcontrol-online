"""
Site settings on the System page (/system), system admin only. What the
settings are and how they're stored is in settings_store.py; this is the web
side: reading, saving, testing, and pointing out mistakes.
"""

import base64
import logging
import os
import secrets
import smtplib
from typing import Any, Optional

import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import settings_store
from database import get_db
from models import User
from routers import helpers
from routers.admin import require_admin

router = APIRouter()
log = logging.getLogger("ham_net_tracker.settings")


def _is_demo() -> bool:
    return os.getenv("DEMO_INSTANCE", "").strip().lower() in ("true", "1", "yes")


async def require_settings_admin(admin: User = Depends(require_admin)) -> User:
    """For everything here except reading. A demo's admin sign-in is public,
    and these settings reach outside the app (mail servers) or can lock
    everyone else out (bot protection)."""
    if _is_demo():
        raise HTTPException(403, "These settings can't be changed on a demo site.")
    return admin


class SettingOut(BaseModel):
    key: str
    group: str
    label: str
    kind: str
    help: str
    choices: list[dict]
    value: Any = None       # always null for a secret
    is_set: bool
    source: str             # "saved" (System page) | "env" | "default"
    unreadable: bool = False


class Notice(BaseModel):
    group: str
    level: str              # "warning" | "info"
    message: str


class SettingsOut(BaseModel):
    settings: list[SettingOut]
    notices: list[Notice]


def _notices(rows: list[dict]) -> list[Notice]:
    """Settings that are missing or don't add up, in plain words."""
    now = settings_store.current
    out = []

    def add(group, level, message):
        out.append(Notice(group=group, level=level, message=message))

    if _is_demo():
        return [Notice(group=g, level="info", message="This is a demo site, so these settings can't be changed.")
                for g in ("site", "email", "captcha", "push", "netrepo")]
    if os.getenv("SECRET_KEY", settings_store.DEFAULT_SECRET_KEY) in settings_store.PLACEHOLDER_SECRET_KEYS:
        add("site", "warning", "SECRET_KEY in .env is still the published example, so anyone could sign in as anyone. "
            "Set a long random value and restart.")
    if not now("APP_BASE_URL"):
        add("site", "warning", "The site's public address isn't set, so emails can't include links.")
    if not now("SUPPORT_EMAIL"):
        add("site", "info", "There's no address for problem reports, so the Report / Request page can't send any.")
    if not (now("SMTP_HOST") and now("SMTP_USER") and now("SMTP_PASSWORD")):
        add("email", "warning", "Email isn't fully set up (it needs a server, a username and a password), so no email is sent: "
            "no address checks, approvals, invitations or password resets.")
    elif now("SMTP_USE_TLS") and now("SMTP_USE_SSL"):
        add("email", "warning", "Both STARTTLS and SSL are on. Only SSL is used; turn off the one your mail server doesn't use.")
    elif not now("SMTP_USE_TLS") and not now("SMTP_USE_SSL"):
        add("email", "warning", "Both STARTTLS and SSL are off, so the mail password is sent unprotected.")

    provider = now("CAPTCHA_PROVIDER")
    turnstile = bool(now("TURNSTILE_SITE_KEY") and now("TURNSTILE_SECRET_KEY"))
    recaptcha = bool(now("RECAPTCHA_SITE_KEY") and now("RECAPTCHA_SECRET_KEY"))
    if not provider:
        if turnstile or recaptcha:
            name = "Turnstile" if turnstile else "reCAPTCHA"
            add("captcha", "warning", f"{name} keys are filled in, but bot protection is off. Choose {name} to turn it on.")
        else:
            add("captcha", "info", "Bot protection is off, so automated sign-ups aren't stopped.")
    elif (provider == "turnstile" and not turnstile) or (provider == "recaptcha" and not recaptcha):
        add("captcha", "warning", "Bot protection is chosen but its keys are missing, so it isn't working.")

    push = [bool(now(k)) for k in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_CONTACT_EMAIL")]
    if any(push) and not all(push):
        add("push", "warning", "Notifications need both keys and a contact email, so they're off.")

    for row in rows:
        if row["unreadable"]:
            add(row["group"], "warning", f"{row['label']} can't be read because SECRET_KEY has changed. Enter it again.")
    return out


async def _settings_out(db: AsyncSession) -> SettingsOut:
    rows = await settings_store.describe(db)
    return SettingsOut(settings=[SettingOut(**r) for r in rows], notices=_notices(rows))


@router.get("/admin/settings", response_model=SettingsOut)
async def get_settings(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    await settings_store.refresh(db)
    return await _settings_out(db)


class SettingsUpdate(BaseModel):
    values: dict[str, Any]


def _check_captcha_secret(url: str, secret: str, name: str) -> None:
    """Asks the provider whether the secret key is real, by sending it a made-up
    answer. Turning protection on with a wrong key would keep everyone from
    signing in, including the person who could turn it off."""
    try:
        resp = httpx.post(url, data={"secret": secret, "response": "settings-check"}, timeout=10)
        resp.raise_for_status()
        errors = resp.json().get("error-codes") or []
    except Exception as exc:
        log.warning("Could not check the %s key: %s", name, exc)
        raise HTTPException(502, f"Couldn't reach {name} to check the key, so nothing was saved. Try again.")
    if "invalid-input-secret" in errors or "missing-input-secret" in errors:
        raise HTTPException(400, f"{name} doesn't recognize the secret key, so nothing was saved.")


@router.put("/admin/settings", response_model=SettingsOut)
async def update_settings(data: SettingsUpdate, admin: User = Depends(require_settings_admin), db: AsyncSession = Depends(get_db)):
    """Save any number of settings. An empty secret means "keep it"."""
    values = dict(data.values)
    for key in values:
        setting = settings_store.BY_KEY.get(key)
        if setting is None or setting.hidden:
            raise HTTPException(400, f"Unknown setting: {key}")

    if any(k.startswith(("CAPTCHA_", "TURNSTILE_", "RECAPTCHA_")) for k in values):
        def after(key):
            value = values.get(key)
            if value is None or (settings_store.BY_KEY[key].secret and not value):
                return settings_store.current(key)
            return str(value).strip()

        provider = after("CAPTCHA_PROVIDER")
        if provider in ("turnstile", "recaptcha"):
            name = "Turnstile" if provider == "turnstile" else "reCAPTCHA"
            prefix = provider.upper()
            if not (after(f"{prefix}_SITE_KEY") and after(f"{prefix}_SECRET_KEY")):
                raise HTTPException(400, f"{name} needs both its site key and its secret key")
            url = helpers.TURNSTILE_VERIFY_URL if provider == "turnstile" else helpers.RECAPTCHA_VERIFY_URL
            _check_captcha_secret(url, after(f"{prefix}_SECRET_KEY"), name)
        elif provider == "altcha" and not settings_store.current("ALTCHA_HMAC_KEY"):
            # Saved rather than made up at startup, so every worker has the same one.
            values["ALTCHA_HMAC_KEY"] = secrets.token_hex(32)

    try:
        saved = await settings_store.save(db, values)
    except settings_store.SettingError as exc:
        raise HTTPException(400, str(exc))
    log.info("Settings changed by %s: %s", admin.callsign, ", ".join(saved) or "none")
    return await _settings_out(db)


class SecretClear(BaseModel):
    key: str


@router.post("/admin/settings/clear-secret", response_model=SettingsOut)
async def clear_secret(data: SecretClear, admin: User = Depends(require_settings_admin), db: AsyncSession = Depends(get_db)):
    """Forget a password or key saved here. If .env has one, that one is used again."""
    setting = settings_store.BY_KEY.get(data.key)
    if setting is None or setting.hidden or not setting.secret:
        raise HTTPException(400, "Not a saved password or key")
    provider = settings_store.current("CAPTCHA_PROVIDER")
    if provider and data.key == f"{provider.upper()}_SECRET_KEY":
        raise HTTPException(400, "Turn bot protection off first, or nobody could sign in")
    await settings_store.unset(db, [data.key])
    log.info("Setting forgotten by %s: %s", admin.callsign, data.key)
    return await _settings_out(db)


class TestEmailResult(BaseModel):
    ok: bool
    message: str


@router.post("/admin/settings/test-email", response_model=TestEmailResult)
def send_test_email(admin: User = Depends(require_settings_admin)):
    """Sends one email to the caller and says exactly what the mail server
    answered if it fails, which send_email() only writes to the log."""
    if not helpers._smtp_configured():
        return TestEmailResult(ok=False, message="Email needs a server, a username and a password first.")
    if admin.email.endswith("@localhost"):
        return TestEmailResult(ok=False, message="Your account still has the placeholder email address. Change it under Account first.")
    try:
        smtp = smtplib.SMTP_SSL if helpers.SMTP_USE_SSL else smtplib.SMTP
        with smtp(helpers.SMTP_HOST, helpers.SMTP_PORT, timeout=helpers.SMTP_TIMEOUT_SECONDS) as srv:
            if helpers.SMTP_USE_TLS and not helpers.SMTP_USE_SSL:
                srv.starttls()
            srv.login(helpers.SMTP_USER, helpers.SMTP_PASSWORD)
    except smtplib.SMTPAuthenticationError:
        return TestEmailResult(ok=False, message="The mail server didn't accept the username or password.")
    except Exception as exc:
        return TestEmailResult(ok=False, message=f"Couldn't connect to the mail server: {str(exc)[:200] or type(exc).__name__}")
    sent = helpers.send_email(
        to=[admin.email], subject="[NetControl Online] Test Email",
        body_html="<p>Email is working on your NetControl Online site.</p>",
        body_text="Email is working on your NetControl Online site.",
    )
    if not sent:
        return TestEmailResult(ok=False, message="Signing in worked, but the server refused the message. Check the From address.")
    return TestEmailResult(ok=True, message=f"Sent to {admin.email}. Check that it arrives, and that it isn't in spam.")


class PushKeysRequest(BaseModel):
    replace: bool = False


@router.post("/admin/settings/push-keys", response_model=SettingsOut)
async def create_push_keys(data: Optional[PushKeysRequest] = None, admin: User = Depends(require_settings_admin), db: AsyncSession = Depends(get_db)):
    """Makes the key pair browsers need for notifications."""
    if settings_store.current("VAPID_PRIVATE_KEY") and not (data and data.replace):
        raise HTTPException(409, "There are already keys. Replacing them stops notifications for everyone until they turn them on again.")
    key = ec.generate_private_key(ec.SECP256R1())

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    values = {
        "VAPID_PUBLIC_KEY": b64(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
        "VAPID_PRIVATE_KEY": b64(key.private_numbers().private_value.to_bytes(32, "big")),
    }
    if not settings_store.current("VAPID_CONTACT_EMAIL") and not admin.email.endswith("@localhost"):
        values["VAPID_CONTACT_EMAIL"] = admin.email
    await settings_store.save(db, values)
    log.info("Push notification keys made by %s", admin.callsign)
    return await _settings_out(db)
