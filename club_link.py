"""
Talking to a club's own Odoo (the club_netcontrol app there). Kept apart from
routers/club_login.py so later features (net sign-ups, net reports) can use
the same connection.
"""

import ipaddress
import os
import socket
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

TIMEOUT = 10.0


class ClubLinkError(Exception):
    """Message is shown to the person, so it's in plain words."""


def _allow_private() -> bool:
    # For trying this against an Odoo on your own network. Any organization's
    # admin can enter an address, so leave it off on a site others can use.
    return os.getenv("CLUB_ODOO_ALLOW_PRIVATE", "").strip().lower() in ("true", "1", "yes")


def normalize_url(url: str) -> str:
    """The Odoo's own address: scheme and host only."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ClubLinkError("That isn't a web address")
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
        raise ClubLinkError("That isn't a web address")
    if parts.scheme != "https" and not _allow_private():
        raise ClubLinkError("The address has to start with https://")
    return f"{parts.scheme}://{parts.hostname}" + (f":{port}" if port else "")


def _check_public(url: str) -> None:
    """Refuse addresses inside our own network: whoever runs an organization
    chooses this address, and our server is the one that opens it."""
    if _allow_private():
        return
    parts = urlsplit(url)
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise ClubLinkError("That address couldn't be found")
    if not found or not all(ipaddress.ip_address(f[4][0].split("%")[0]).is_global for f in found):
        raise ClubLinkError("That address isn't on the public internet")


def call(url: str, key: str, path: str, payload: Optional[dict] = None) -> dict[str, Any]:
    """POST to the club's Odoo and return its answer. Blocking, so call it
    with run_in_threadpool. Never follows redirects, which could lead inside."""
    _check_public(url)
    try:
        resp = httpx.post(url + path, json=payload or {}, headers={"Authorization": f"Bearer {key}"},
                          timeout=TIMEOUT, follow_redirects=False)
    except httpx.HTTPError:
        raise ClubLinkError("The club's Odoo didn't answer")
    if resp.status_code == 401:
        raise ClubLinkError("The club's Odoo didn't accept the connection key")
    if resp.status_code == 404:
        raise ClubLinkError("That Odoo doesn't have the NetControl app installed, or it's switched off there")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code != 200 or not isinstance(data, dict):
        raise ClubLinkError("The club's Odoo gave an answer NetControl didn't understand")
    return data
