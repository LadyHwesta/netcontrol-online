"""
DAPNET (Decentralized Amateur Paging Network) client — sends a POCSAG page
via DAPNET's REST API (issue follow-up). Plain sync httpx, matching this
codebase's universal convention for outbound 3rd-party calls (net_repository.py,
activitypub_delivery.py, routers/aprs.py's _aprs_fetch_aprsfi all use sync
httpx, never AsyncClient, for this category) -- called synchronously within
the request (not backgrounded) since the operator sending a page needs
immediate success/failure feedback.
"""

import httpx
from fastapi import HTTPException

DAPNET_API_URL = "https://hampager.de/api/calls"


def send_page(login: str, password: str, callsigns: list[str], text: str, transmitter_groups: list[str], emergency: bool = False) -> None:
    """Raises HTTPException (matching _aprs_fetch_aprsfi's error-handling
    shape) on any failure -- connection/timeout, or DAPNET rejecting the
    call (anything other than 201 Created). Callers are expected to catch
    this to log a DapnetPageLog row, then re-raise unchanged."""
    try:
        r = httpx.post(
            DAPNET_API_URL,
            auth=(login, password),
            json={
                "text": text,
                "callSignNames": callsigns,
                "transmitterGroupNames": transmitter_groups,
                "emergency": emergency,
            },
            timeout=10,
        )
    except httpx.ConnectError as exc:
        raise HTTPException(502, f"Cannot reach DAPNET: {exc}")
    except httpx.TimeoutException:
        raise HTTPException(504, "DAPNET request timed out.")
    if r.status_code != 201:
        raise HTTPException(502, f"DAPNET rejected the page (HTTP {r.status_code}): {r.text[:200]}")
