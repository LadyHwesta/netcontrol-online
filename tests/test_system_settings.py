"""
Settings saved from the System page (settings_store.py, routers/system_settings.py).
"""

import httpx
import pytest

import settings_store
from database import SessionLocal
from routers import helpers, support


@pytest.fixture(autouse=True)
async def back_to_env():
    """Saved settings change module constants, which outlive the test's rows."""
    yield
    async with SessionLocal() as db:
        await settings_store.unset(db, [s.key for s in settings_store.SETTINGS])


def _get(client, headers):
    data = client.get("/admin/settings", headers=headers).json()
    return {s["key"]: s for s in data["settings"]}, [n["message"] for n in data["notices"]]


def _put(client, headers, **values):
    return client.put("/admin/settings", json={"values": values}, headers=headers)


class TestAccess:
    def test_system_admin_only(self, client, admin_headers, user_headers):
        for headers, code in ((user_headers, 403), ({}, 401)):
            assert client.get("/admin/settings", headers=headers).status_code == code
            assert _put(client, headers, SMTP_HOST="evil.example.com").status_code == code
            assert client.post("/admin/settings/test-email", headers=headers).status_code == code
            assert client.post("/admin/settings/push-keys", headers=headers).status_code == code
            assert client.post("/admin/settings/clear-secret", json={"key": "SMTP_PASSWORD"}, headers=headers).status_code == code


class TestSaving:
    def test_takes_effect_at_once(self, client, admin_headers):
        resp = _put(client, admin_headers, SMTP_HOST="mail.example.com", SMTP_USER="me", SMTP_PASSWORD="hunter22",
                    SMTP_PORT=465, SMTP_USE_SSL=True, SMTP_USE_TLS=False, SUPPORT_EMAIL="help@example.com")
        assert resp.status_code == 200, resp.text
        assert (helpers.SMTP_HOST, helpers.SMTP_PORT, helpers.SMTP_PASSWORD) == ("mail.example.com", 465, "hunter22")
        assert helpers.SMTP_USE_SSL is True and helpers.SMTP_USE_TLS is False
        assert support.SUPPORT_EMAIL == "help@example.com"
        assert client.get("/auth/config").json()["smtp_configured"] is True

    async def test_secrets_are_never_returned_or_stored_in_the_clear(self, client, admin_headers):
        from sqlalchemy import select
        from models import SystemSetting
        resp = _put(client, admin_headers, SMTP_PASSWORD="hunter22")
        assert "hunter22" not in resp.text
        settings, _ = _get(client, admin_headers)
        assert settings["SMTP_PASSWORD"]["value"] is None and settings["SMTP_PASSWORD"]["is_set"] is True
        assert "ALTCHA_HMAC_KEY" not in settings
        async with SessionLocal() as db:
            values = (await db.execute(select(SystemSetting.value))).scalars().all()
        assert values and not any("hunter22" in v for v in values)

    def test_empty_secret_keeps_the_current_one(self, client, admin_headers):
        _put(client, admin_headers, SMTP_PASSWORD="hunter22")
        _put(client, admin_headers, SMTP_PASSWORD="", SMTP_USER="me")
        assert helpers.SMTP_PASSWORD == "hunter22"
        client.post("/admin/settings/clear-secret", json={"key": "SMTP_PASSWORD"}, headers=admin_headers)
        assert helpers.SMTP_PASSWORD == ""

    def test_env_is_the_starting_value_and_can_be_overridden_with_nothing(self, client, admin_headers, monkeypatch):
        monkeypatch.setenv("SUPPORT_EMAIL", "env@example.com")
        settings, _ = _get(client, admin_headers)
        assert (settings["SUPPORT_EMAIL"]["value"], settings["SUPPORT_EMAIL"]["source"]) == ("env@example.com", "env")
        _put(client, admin_headers, SUPPORT_EMAIL="env@example.com")   # unchanged, so .env stays in charge
        assert _get(client, admin_headers)[0]["SUPPORT_EMAIL"]["source"] == "env"
        _put(client, admin_headers, SUPPORT_EMAIL="")
        settings, _ = _get(client, admin_headers)
        assert (settings["SUPPORT_EMAIL"]["value"], settings["SUPPORT_EMAIL"]["source"]) == ("", "saved")

    @pytest.mark.parametrize("values", [
        {"SMTP_PORT": 0}, {"SMTP_PORT": "abc"}, {"ACCESS_TOKEN_EXPIRE_MINUTES": 1}, {"APP_BASE_URL": "javascript:alert(1)"},
        {"SUPPORT_EMAIL": "nope"}, {"CAPTCHA_PROVIDER": "other"}, {"SMTP_FROM": "a@b.c\nBcc: x@y.z"}, {"SMTP_USE_SSL": "maybe"},
        {"SECRET_KEY": "x"}, {"DATABASE_URL": "x"}, {"ALTCHA_HMAC_KEY": "x"},
    ])
    def test_bad_values_save_nothing(self, client, admin_headers, values):
        assert _put(client, admin_headers, SMTP_HOST="mail.example.com", **values).status_code == 400
        assert helpers.SMTP_HOST == ""

    async def test_another_worker_picks_up_a_change(self, client, admin_headers, monkeypatch):
        """Another worker's save shows up here as a changed row only."""
        from models import SystemSetting
        async with SessionLocal() as db:
            db.add(SystemSetting(key="setting:SUPPORT_EMAIL", value="other@example.com"))
            await db.commit()
        monkeypatch.setattr(settings_store, "_last_refresh", -1000.0)
        client.get("/auth/config")
        assert support.SUPPORT_EMAIL == "other@example.com"

    def test_changed_secret_key_is_reported(self, client, admin_headers, monkeypatch):
        _put(client, admin_headers, SMTP_PASSWORD="hunter22")
        monkeypatch.setenv("SECRET_KEY", "a-different-key-entirely")
        settings, notices = _get(client, admin_headers)
        assert settings["SMTP_PASSWORD"]["unreadable"] is True and settings["SMTP_PASSWORD"]["is_set"] is False
        assert any("SECRET_KEY has changed" in n for n in notices)


class TestBotProtection:
    def _answer(self, monkeypatch, *errors):
        class Resp:
            def raise_for_status(self): pass
            def json(self): return {"success": False, "error-codes": list(errors)}
        monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp())

    def test_keys_without_a_provider_are_pointed_out(self, client, admin_headers):
        """What tracker.netcontrol.online had: keys filled in, protection off."""
        resp = _put(client, admin_headers, TURNSTILE_SITE_KEY="site", TURNSTILE_SECRET_KEY="secret")
        assert any("Turnstile keys are filled in, but bot protection is off" in n["message"] for n in resp.json()["notices"])

    def test_turning_it_on(self, client, admin_headers, monkeypatch):
        self._answer(monkeypatch, "invalid-input-response")
        resp = _put(client, admin_headers, CAPTCHA_PROVIDER="turnstile", TURNSTILE_SITE_KEY="site", TURNSTILE_SECRET_KEY="secret")
        assert resp.status_code == 200, resp.text
        config = client.get("/auth/config").json()
        assert (config["captcha_provider"], config["captcha_site_key"]) == ("turnstile", "site")
        # and its key can't be removed from under it
        assert client.post("/admin/settings/clear-secret", json={"key": "TURNSTILE_SECRET_KEY"}, headers=admin_headers).status_code == 400

    def test_a_wrong_or_missing_key_cannot_lock_everyone_out(self, client, admin_headers, monkeypatch):
        assert _put(client, admin_headers, CAPTCHA_PROVIDER="turnstile").status_code == 400
        self._answer(monkeypatch, "invalid-input-secret")
        keys = dict(CAPTCHA_PROVIDER="recaptcha", RECAPTCHA_SITE_KEY="site", RECAPTCHA_SECRET_KEY="wrong")
        assert _put(client, admin_headers, **keys).status_code == 400

        def unreachable(*a, **k):
            raise httpx.ConnectError("no network")
        monkeypatch.setattr(httpx, "post", unreachable)
        assert _put(client, admin_headers, **keys).status_code == 502
        assert client.get("/auth/config").json()["captcha_provider"] is None

    def test_altcha_gets_a_key_every_worker_shares(self, client, admin_headers):
        before = helpers.ALTCHA_HMAC_KEY
        assert _put(client, admin_headers, CAPTCHA_PROVIDER="altcha").status_code == 200
        assert helpers.ALTCHA_HMAC_KEY not in ("", before)
        assert settings_store.current("ALTCHA_HMAC_KEY") == helpers.ALTCHA_HMAC_KEY


class TestTools:
    def test_push_keys(self, client, admin_headers):
        assert client.post("/admin/settings/push-keys", headers=admin_headers).status_code == 200
        assert client.get("/push/vapid-public-key").status_code == 200
        first = helpers.VAPID_PUBLIC_KEY
        assert client.post("/admin/settings/push-keys", headers=admin_headers).status_code == 409
        client.post("/admin/settings/push-keys", json={"replace": True}, headers=admin_headers)
        assert helpers.VAPID_PUBLIC_KEY != first
        from py_vapid import Vapid01
        Vapid01.from_string(helpers.VAPID_PRIVATE_KEY)   # what pywebpush does with it

    def test_test_email_explains_a_failure(self, client, admin_headers, smtp_configured, monkeypatch):
        import smtplib

        class Refuses:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def starttls(self): pass
            def login(self, *a): raise smtplib.SMTPAuthenticationError(535, b"bad")
        monkeypatch.setattr(smtplib, "SMTP", Refuses)
        result = client.post("/admin/settings/test-email", headers=admin_headers).json()
        assert result["ok"] is False and "username or password" in result["message"]

    def test_script_module_gets_the_values(self, client, admin_headers):
        import send_reminders
        _put(client, admin_headers, SMTP_HOST="mail.example.com")
        assert send_reminders.SMTP_HOST == "mail.example.com"


class TestDemoSite:
    def test_public_demo_admin_can_look_but_not_change(self, client, admin_headers, monkeypatch):
        """Everyone knows a demo's admin password."""
        monkeypatch.setenv("DEMO_INSTANCE", "true")
        assert client.get("/admin/settings", headers=admin_headers).status_code == 200
        for method, path, body in [
            ("PUT", "/admin/settings", {"values": {"SMTP_HOST": "10.0.0.1"}}),
            ("POST", "/admin/settings/clear-secret", {"key": "SMTP_PASSWORD"}),
            ("POST", "/admin/settings/test-email", None),
            ("POST", "/admin/settings/push-keys", {"replace": True}),
        ]:
            assert client.request(method, path, json=body, headers=admin_headers).status_code == 403, path
