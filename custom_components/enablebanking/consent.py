"""Consent status, and the text of the re-authorisation notices.

Pure helpers: no Home Assistant objects. The coordinator decides when to
publish them. A bank can revoke a consent long before the agreed
``valid_until``, so that date is not treated as proof that access still works.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .const import CONSENT_WARNING_DAYS, DEFAULT_SCAN_INTERVAL, DOMAIN

CONSENT_OK = "ok"
CONSENT_EXPIRING = "expiring"
CONSENT_EXPIRED = "expired"
CONSENT_REVOKED = "revoked"

# Same window the balance sensor uses for ``stale`` (2 x 8 h).
STALE_AFTER = timedelta(seconds=DEFAULT_SCAN_INTERVAL * 2)

# An unused Enable Banking auth link stopped working after about an hour.
AUTH_LINK_REFRESH = timedelta(minutes=50)

ISSUE_REVOKED = "consent_revoked"
ISSUE_EXPIRED = "consent_expired"
ISSUE_EXPIRING = "consent_expiring"
ISSUE_REJECTED = "consent_rejected"

INTEGRATION_PATH = f"/config/integrations/integration/{DOMAIN}"


def reauth_notification_id(entry_id: str) -> str:
    return f"{DOMAIN}_reauth_{entry_id}"


def expiry_notification_id(entry_id: str) -> str:
    return f"{DOMAIN}_expiry_{entry_id}"


def consent_issue_id(entry_id: str) -> str:
    return f"consent_{entry_id}"


def poll_is_stale(last_polled_at: datetime | None, now: datetime) -> bool:
    """True when this balance is older than the sensor ``stale`` threshold."""
    if last_polled_at is None:
        return True
    return now - last_polled_at > STALE_AFTER


def classify_invalid(agreed: datetime | None, now: datetime) -> str:
    """Why a rejected session is not a live consent.

    The agreed end date still being in the future means the bank revoked it.
    A missing or past date is an expiry.
    """
    if agreed is not None and agreed > now:
        return CONSENT_REVOKED
    return CONSENT_EXPIRED


def bank_login_method(country: str | None) -> str:
    """Short name of the login the re-authorisation form tells the user to use."""
    if isinstance(country, str) and country.strip().upper() == "DK":
        return "MitID"
    return "your bank's login"


def bank_login_phrase(country: str | None) -> str:
    """Clause used inside the notification's bank link."""
    if isinstance(country, str) and country.strip().upper() == "DK":
        return "log in with MitID"
    return "log in at your bank"


@dataclass(frozen=True, slots=True)
class ConsentView:
    """What the sensors should say about the consent right now."""

    status: str
    agreed_until: datetime | None
    days_remaining: int | None
    show_expires_at: bool


def build_consent_view(
    agreed: datetime | None,
    invalid: str | None,
    now: datetime,
    warning_days: int = CONSENT_WARNING_DAYS,
) -> ConsentView:
    """Build the consent view.

    ``invalid`` is set once the bank has rejected the session. Until a later
    poll succeeds, that wins over the agreed end date.
    """
    if invalid in (CONSENT_REVOKED, CONSENT_EXPIRED):
        return ConsentView(
            status=invalid,
            agreed_until=agreed,
            days_remaining=0,
            show_expires_at=False,
        )
    if agreed is None:
        return ConsentView(
            status=CONSENT_OK,
            agreed_until=None,
            days_remaining=None,
            show_expires_at=False,
        )
    days = (agreed - now).days
    if days < 0:
        return ConsentView(
            status=CONSENT_EXPIRED,
            agreed_until=agreed,
            days_remaining=0,
            show_expires_at=False,
        )
    if days <= warning_days:
        return ConsentView(
            status=CONSENT_EXPIRING,
            agreed_until=agreed,
            days_remaining=days,
            show_expires_at=True,
        )
    return ConsentView(
        status=CONSENT_OK,
        agreed_until=agreed,
        days_remaining=days,
        show_expires_at=True,
    )


def consent_state_attributes(view: ConsentView) -> dict[str, Any]:
    """Sensor attributes for one consent view.

    ``consent_expires_at`` is only included while the consent is still in
    force. After a revoke or expiry the original date is ``consent_agreed_until``
    and is not presented as the date access lasts until.
    """
    attrs: dict[str, Any] = {"consent_status": view.status}
    if view.agreed_until is not None:
        attrs["consent_agreed_until"] = view.agreed_until.isoformat()
    if view.show_expires_at and view.agreed_until is not None and view.days_remaining is not None:
        attrs["consent_expires_at"] = view.agreed_until.isoformat()
        attrs["consent_days_remaining"] = view.days_remaining
    elif view.status in (CONSENT_EXPIRED, CONSENT_REVOKED):
        attrs["consent_days_remaining"] = 0
    return attrs


def reauth_notice(
    name: str,
    *,
    country: str | None,
    auth_url: str | None,
    session_dead: bool,
) -> tuple[str, str]:
    """Return ``(title, message)`` for the persistent notification."""
    title = f"{name}: re-authorisation required"
    integration = f"[Enable Banking]({INTEGRATION_PATH})"
    phrase = bank_login_phrase(country)
    if session_dead and auth_url:
        message = (
            f"**{name}** needs a new bank login before balances can update.\n\n"
            f"1. [Open {name} and {phrase}]({auth_url})\n"
            "2. Approve access, then copy the `code` from the address bar "
            "(everything after `?code=`).\n"
            f"3. Open {integration} and continue **Re-authentication required** "
            f"for **{name}**. Paste the code there.\n\n"
            "This bank link works for about an hour. It is replaced automatically "
            "while this notification is here. If it no longer works, open the "
            "re-authentication screen and submit the code field empty to get a new one.\n\n"
            "This notification is removed when re-authorisation succeeds."
        )
        return title, message
    if session_dead:
        message = (
            f"**{name}** needs a new bank login before balances can update.\n\n"
            f"Open {integration} and continue **Re-authentication required** "
            f"for **{name}**. That screen has the bank link: open it, {phrase}, "
            "copy the `code` from the address bar, and paste it there.\n\n"
            "This notification is removed when re-authorisation succeeds."
        )
        return title, message
    message = (
        f"**{name}** needs attention before balances can update. "
        "Enable Banking rejected the connection.\n\n"
        f"Open {integration} and continue **Re-authentication required** "
        f"for **{name}**. Confirm the saved private key. If the bank consent "
        "has ended, the next screen has the link to log in.\n\n"
        "This notification is removed when re-authorisation succeeds."
    )
    return title, message
