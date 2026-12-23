"""
Settings a system admin can change from the System page (/system) instead of
editing .env.

Each setting still has its .env variable, which works as the starting value.
Once a value is saved from the System page it's kept in system_settings (key
"setting:<NAME>") and wins over .env. Settings the app needs before it can
reach the database, or that belong to deploy.sh/systemd, stay in .env only:
DATABASE_URL, SECRET_KEY, PORT, WORKERS, REDIS_*, LOG_*, SYSTEMD_SERVICE,
GIT_BRANCH, DEMO_INSTANCE, DEPLOY_NOTICE_SECRET.

The rest of the code keeps reading plain module constants (helpers.SMTP_HOST
and so on). refresh() copies a changed value into every module listed in the
setting's `targets`. With several workers, only one handles the save, so
SettingsRefreshMiddleware has each worker re-read the table every few seconds.

Passwords and private keys are encrypted with a key derived from SECRET_KEY,
so a copy of the database alone doesn't reveal them. Changing SECRET_KEY makes
them unreadable; they then count as not set and have to be entered again.

If a setting ever locks everyone out (bot protection with the wrong site key,
for example), undo it on the server, from the app's folder:

    venv/bin/python3 settings_store.py list
    venv/bin/python3 settings_store.py unset CAPTCHA_PROVIDER

A flat top-level module, not under routers/, because send_reminders.py and
push_to_net_repository.py need it without loading the web app.
"""

import base64
import hashlib
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from sqlalchemy import select

load_dotenv()

_log = logging.getLogger("ham_net_tracker.settings")

KEY_PREFIX = "setting:"
SECRET_PREFIX = "enc1:"
REFRESH_SECONDS = 5
DEFAULT_SECRET_KEY = "change-me-in-production-use-a-long-random-string"
# The placeholders in .env.example and in the code: public, so not a secret.
PLACEHOLDER_SECRET_KEYS = {DEFAULT_SECRET_KEY, "change-me-to-a-long-random-string"}


@dataclass(frozen=True)
class Setting:
    key: str                       # also the .env variable's name
    group: str
    label: str
    kind: str = "text"             # text | password | bool | int | choice | email | url
    help: str = ""
    default: str = ""              # when .env doesn't set it
    targets: tuple = ()            # "module" (attribute = key) or "module:ATTRIBUTE"
    choices: tuple = ()
    minimum: int = 0
    maximum: int = 0
    hidden: bool = False           # managed by the app, not shown on the form

    @property
    def secret(self) -> bool:
        return self.kind == "password"


_H = "routers.helpers"
_R = "send_reminders"

SETTINGS: tuple[Setting, ...] = (
    # Site
    Setting("APP_BASE_URL", "site", "Public address of this site", "url",
            "For example https://netcontrol.example.org. Used for links in emails. The Fediverse feature needs it too: "
            "don't change it once an organization has followers there, or they'll lose the connection.",
            targets=(_H, "activitypub_delivery")),
    Setting("ADMIN_CONTACT_EMAIL", "site", "Contact email shown to users", "email",
            "Included in approval and rejection emails.", targets=("routers.admin",)),
    Setting("SUPPORT_EMAIL", "site", "Where problem reports are sent", "email",
            "Receives what people send from the Report / Request page.", targets=("routers.support",)),
    Setting("ACCESS_TOKEN_EXPIRE_MINUTES", "site", "Minutes before people have to sign in again", "int",
            "480 is 8 hours.", default="480", targets=("routers.auth",), minimum=5, maximum=525600),
    Setting("TRANSLATION_ENABLED", "site", "Allow organizations to turn on translations", "bool",
            "Uses the server's own translation software, which needs a lot of memory.",
            default="false", targets=("routers.translation",)),

    # Email
    Setting("SMTP_HOST", "email", "Mail server", help="For example smtp.gmail.com. Leave empty to send no email.",
            targets=(_H, _R)),
    Setting("SMTP_PORT", "email", "Port", "int", "Usually 587 with STARTTLS, or 465 with SSL.",
            default="587", targets=(_H, _R), minimum=1, maximum=65535),
    Setting("SMTP_USER", "email", "Username", targets=(_H, _R)),
    Setting("SMTP_PASSWORD", "email", "Password", "password",
            "Gmail and some other providers need an app password.", targets=(_H, _R)),
    Setting("SMTP_FROM", "email", "From", help="An address, or a name and address: My Site <noreply@example.org>. "
            "Uses the username if empty.", targets=(_H, _R)),
    Setting("SMTP_USE_TLS", "email", "Use STARTTLS (port 587)", "bool", default="true", targets=(_H, _R)),
    Setting("SMTP_USE_SSL", "email", "Use SSL (port 465)", "bool", default="false", targets=(_H, _R)),
    Setting("SMTP_TIMEOUT_SECONDS", "email", "Seconds to wait for the mail server", "int",
            default="10", targets=(_H,), minimum=1, maximum=60),

    # Bot protection
    Setting("CAPTCHA_PROVIDER", "captcha", "Bot protection on sign-in and registration", "choice",
            choices=(("", "Off"), ("altcha", "ALTCHA (built in, no account needed)"),
                     ("turnstile", "Cloudflare Turnstile"), ("recaptcha", "Google reCAPTCHA v2")),
            targets=(_H,)),
    Setting("TURNSTILE_SITE_KEY", "captcha", "Turnstile site key", targets=(_H,)),
    Setting("TURNSTILE_SECRET_KEY", "captcha", "Turnstile secret key", "password", targets=(_H,)),
    Setting("RECAPTCHA_SITE_KEY", "captcha", "reCAPTCHA site key", targets=(_H,)),
    Setting("RECAPTCHA_SECRET_KEY", "captcha", "reCAPTCHA secret key", "password", targets=(_H,)),
    Setting("ALTCHA_HMAC_KEY", "captcha", "ALTCHA key", "password", targets=(_H,), hidden=True),

    # Notifications
    Setting("VAPID_CONTACT_EMAIL", "push", "Contact email for push services", "email",
            "Browser makers can write here if there's a problem. Users never see it.", targets=(_H, _R)),
    Setting("VAPID_PUBLIC_KEY", "push", "Public key", targets=(_H, _R)),
    Setting("VAPID_PRIVATE_KEY", "push", "Private key", "password", targets=(_H, _R)),

    # Net Repository
    Setting("NET_REPOSITORY_URL", "netrepo", "Net Repository address", "url",
            "The public directory that listed nets are sent to. Leave empty to send nothing.",
            targets=("net_repository",)),
)
BY_KEY = {s.key: s for s in SETTINGS}


class SettingError(ValueError):
    """A value that can't be saved; the message is shown to the admin."""


# ── Encryption ────────────────────────────────────────────────────────────────

def _fernet() -> Fernet:
    secret = os.getenv("SECRET_KEY", DEFAULT_SECRET_KEY)
    digest = hashlib.sha256(b"netcontrol-settings:" + secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    return SECRET_PREFIX + _fernet().encrypt(value.encode()).decode()


def decrypt(stored: str) -> Optional[str]:
    """None if it can't be read, which happens once SECRET_KEY has changed."""
    try:
        return _fernet().decrypt(stored.removeprefix(SECRET_PREFIX).encode()).decode()
    except (InvalidToken, ValueError):
        return None


# ── Values ────────────────────────────────────────────────────────────────────

def _parse(setting: Setting, raw: str) -> Any:
    """Text from .env or the database -> what the code expects to find."""
    raw = (raw or "").strip()
    if setting.kind == "bool":
        return raw.lower() in ("true", "1", "yes", "on")
    if setting.kind == "int":
        try:
            return int(raw)
        except ValueError:
            return int(setting.default)
    if setting.kind == "url":
        return raw.rstrip("/")
    if setting.kind == "choice":
        return raw.lower()
    return raw


def env_value(setting: Setting) -> Any:
    return _parse(setting, os.getenv(setting.key) or setting.default)


def clean(setting: Setting, value: Any) -> str:
    """Checks a value from the form and returns the text to store."""
    if setting.kind == "bool":
        if not isinstance(value, bool):
            raise SettingError(f"{setting.label}: choose on or off")
        return "true" if value else "false"
    text = str("" if value is None else value).strip()
    if any(ord(c) < 32 for c in text):
        raise SettingError(f"{setting.label}: has to be on one line")
    if len(text) > 1000:
        raise SettingError(f"{setting.label}: too long")
    if setting.kind == "int":
        if not re.fullmatch(r"\d{1,9}", text) or not setting.minimum <= int(text) <= setting.maximum:
            raise SettingError(f"{setting.label}: enter a number from {setting.minimum} to {setting.maximum}")
    elif setting.kind == "url" and text:
        if not re.match(r"^https?://[^\s/]+", text, re.IGNORECASE):
            raise SettingError(f"{setting.label}: has to start with http:// or https://")
        text = text.rstrip("/")
    elif setting.kind == "email" and text:
        if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", text):
            raise SettingError(f"{setting.label}: enter an email address")
    elif setting.kind == "choice" and text not in dict(setting.choices):
        raise SettingError(f"{setting.label}: not one of the choices")
    return text


# What each module constant was last set to. Starts at the .env value, which is
# what the modules read for themselves when they're imported.
_applied: dict[str, Any] = {s.key: env_value(s) for s in SETTINGS}
_last_refresh = 0.0


def current(key: str) -> Any:
    return _applied[key]


def _module(name: str):
    if name in sys.modules:
        return sys.modules[name]
    # A script started directly is "__main__", not its own name.
    main = sys.modules.get("__main__")
    path = getattr(main, "__file__", None)
    if path and os.path.splitext(os.path.basename(path))[0] == name:
        return main
    return None


def _apply(setting: Setting, value: Any) -> None:
    if _applied[setting.key] == value:
        return
    _applied[setting.key] = value
    # helpers makes up its own ALTCHA key when there isn't one; never blank it.
    if setting.key == "ALTCHA_HMAC_KEY" and not value:
        return
    for target in setting.targets:
        module_name, _, attribute = target.partition(":")
        module = _module(module_name)
        if module is not None:
            setattr(module, attribute or setting.key, value)


async def _stored(db) -> dict[str, str]:
    from models import SystemSetting
    rows = (await db.execute(
        select(SystemSetting.key, SystemSetting.value).filter(SystemSetting.key.startswith(KEY_PREFIX))
    )).all()
    return {k.removeprefix(KEY_PREFIX): v for k, v in rows if v is not None}


async def refresh(db) -> None:
    """Reads the saved settings and puts any changed value into use."""
    global _last_refresh
    _last_refresh = time.monotonic()
    stored = await _stored(db)
    for setting in SETTINGS:
        raw = stored.get(setting.key)
        if raw is None:
            _apply(setting, env_value(setting))
            continue
        if raw.startswith(SECRET_PREFIX):
            raw = decrypt(raw)
            if raw is None:
                if _applied[setting.key]:
                    _log.warning("%s was saved with a different SECRET_KEY and can't be read. Enter it again on the System page.", setting.key)
                raw = ""
        _apply(setting, _parse(setting, raw))


async def save(db, values: dict[str, Any]) -> list[str]:
    """Stores already-named settings and puts them into use. A secret left
    empty means "keep the current one". Returns the keys that were stored."""
    from models import SystemSetting
    cleaned = {}
    for key, value in values.items():
        setting = BY_KEY.get(key)
        if setting is None:
            raise SettingError(f"Unknown setting: {key}")
        if setting.secret and not value:
            continue
        cleaned[key] = clean(setting, value)
    for key, text in cleaned.items():
        name = KEY_PREFIX + key
        row = (await db.execute(select(SystemSetting).filter(SystemSetting.key == name))).scalar_one_or_none()
        if row is None and _parse(BY_KEY[key], text) == env_value(BY_KEY[key]):
            continue   # same as .env: leave .env in charge
        stored = encrypt(text) if BY_KEY[key].secret else text
        if row is None:
            db.add(SystemSetting(key=name, value=stored))
        else:
            row.value = stored
    await db.commit()
    await refresh(db)
    return sorted(cleaned)


async def unset(db, keys: list[str]) -> None:
    """Forgets saved values, so .env (or the default) applies again."""
    from models import SystemSetting
    for key in keys:
        if key not in BY_KEY:
            raise SettingError(f"Unknown setting: {key}")
        row = (await db.execute(select(SystemSetting).filter(SystemSetting.key == KEY_PREFIX + key))).scalar_one_or_none()
        if row:
            await db.delete(row)
    await db.commit()
    await refresh(db)


async def describe(db) -> list[dict]:
    """Everything the System page needs to draw the form. Never a secret."""
    stored = await _stored(db)
    out = []
    for s in SETTINGS:
        if s.hidden:
            continue
        value = _applied[s.key]
        if s.key in stored:
            source = "saved"
        elif os.getenv(s.key):
            source = "env"
        else:
            source = "default"
        out.append({
            "key": s.key, "group": s.group, "label": s.label, "kind": s.kind, "help": s.help,
            "choices": [{"value": v, "label": label} for v, label in s.choices],
            "value": None if s.secret else value,
            "is_set": bool(value) if s.kind != "bool" else True,
            "source": source,
            "unreadable": bool(s.secret and s.key in stored and stored[s.key].startswith(SECRET_PREFIX)
                               and decrypt(stored[s.key]) is None),
        })
    return out


class SettingsRefreshMiddleware:
    """Has every worker pick up a change saved by another one."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _last_refresh
        if scope["type"] == "http" and time.monotonic() - _last_refresh > REFRESH_SECONDS:
            _last_refresh = time.monotonic()   # first, so other requests don't all do it too
            from database import SessionLocal
            try:
                async with SessionLocal() as db:
                    await refresh(db)
            except Exception as exc:
                _log.warning("Could not re-read the settings: %s", exc)
        await self.app(scope, receive, send)


# ── Command line ──────────────────────────────────────────────────────────────

async def _main(args: list[str]) -> int:
    from database import SessionLocal
    async with SessionLocal() as db:
        if args[:1] == ["list"]:
            await refresh(db)
            for row in await describe(db):
                shown = ("(set)" if row["is_set"] else "(not set)") if row["kind"] == "password" else row["value"]
                print(f"{row['key']:<30} {row['source']:<8} {shown}")
            return 0
        if args[:1] == ["unset"] and len(args) > 1:
            await unset(db, args[1:])
            print("Back to the .env value:", ", ".join(args[1:]))
            return 0
    print("Usage: settings_store.py list | unset NAME [NAME ...]", file=sys.stderr)
    return 1


if __name__ == "__main__":
    import asyncio
    try:
        sys.exit(asyncio.run(_main(sys.argv[1:])))
    except SettingError as err:
        sys.exit(str(err))
