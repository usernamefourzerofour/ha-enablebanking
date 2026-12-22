"""Re-authorisation notices, consent status, and the shared refresh poll."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.enablebanking import (
    _register_services,
    async_remove_entry,
    async_setup_entry,
)
from custom_components.enablebanking.button import EnableBankingRefreshButton
from custom_components.enablebanking.config_flow import EnableBankingConfigFlow
from custom_components.enablebanking.consent import (
    CONSENT_EXPIRED,
    CONSENT_EXPIRING,
    CONSENT_OK,
    CONSENT_REVOKED,
    bank_login_method,
    build_consent_view,
    consent_state_attributes,
    poll_is_stale,
    reauth_notice,
)
from custom_components.enablebanking.const import (
    CONF_APP_ID,
    CONF_ASPSP_COUNTRY,
    CONF_ASPSP_NAME,
    CONF_AUTH_CODE,
    CONF_CONSENT_EXPIRES_AT,
    CONF_JWT,
    CONF_PRIVATE_KEY,
    CONF_PSU_TYPE,
    CONF_SESSION_ID,
    DOMAIN,
)
from custom_components.enablebanking.coordinator import (
    EnableBankingCoordinator,
    async_poll_coordinator,
    consume_poll_on_setup,
    request_poll_on_setup,
)
from custom_components.enablebanking.errors import (
    EnableBankingAuthenticationError,
    EnableBankingSessionError,
)
from custom_components.enablebanking.models import AccountBalance, BalancesResult
from custom_components.enablebanking.repairs import ConsentRepairFlow
from custom_components.enablebanking.sensor import EnableBankingConsentSensor

ROOT = Path("custom_components/enablebanking")
AUTH_URL = "https://auth.enablebanking.com/ais/start?sessionid=abc"
AGREED = "2027-05-28T00:00:00+00:00"
NOW = datetime(2026, 12, 13, 8, tzinfo=UTC)


def _notes(hass):
    return hass.data.get("persistent_notification", {})


def _entry(hass, **data):
    payload = {
        CONF_JWT: "old.jwt.value",
        CONF_SESSION_ID: "session",
        CONF_PRIVATE_KEY: "stored-key",
        CONF_APP_ID: "app-id",
        CONF_ASPSP_NAME: "Sydbank",
        CONF_ASPSP_COUNTRY: "DK",
        CONF_PSU_TYPE: "personal",
        CONF_CONSENT_EXPIRES_AT: AGREED,
    }
    payload.update(data)
    entry = MockConfigEntry(domain=DOMAIN, title="Sydbank", data=payload)
    entry.add_to_hass(hass)
    return entry


def _reauth_flow(hass, entry):
    flow = EnableBankingConfigFlow()
    flow.hass = hass
    flow.context = {"source": SOURCE_REAUTH, "entry_id": entry.entry_id}
    return flow


def _coordinator(hass, entry):
    bank = MagicMock()
    bank._jwt = "old.jwt.value"
    coordinator = EnableBankingCoordinator(hass, entry, bank)
    entry.runtime_data = coordinator
    return coordinator


def _account(*, polled: datetime | None, limited: datetime | None = None) -> AccountBalance:
    return AccountBalance(
        account_id="uid",
        stable_id="stable",
        iban="DK00",
        name="Checking",
        product=None,
        currency="DKK",
        balance=10.0,
        balance_type="ITAV",
        reference_date=None,
        last_polled_at=polled,
        rate_limited_until=limited,
    )


@pytest.fixture
def bank_patches():
    with (
        patch(
            "custom_components.enablebanking.coordinator.mint_jwt",
            return_value="header.payload.sig",
        ),
        patch(
            "custom_components.enablebanking.config_flow.mint_jwt",
            return_value="header.payload.sig",
        ),
        patch(
            "custom_components.enablebanking.api.EnableBankingClient.async_get_aspsps",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "custom_components.enablebanking.api.EnableBankingClient.async_validate",
            new_callable=AsyncMock,
            side_effect=EnableBankingSessionError("expired"),
        ),
        patch(
            "custom_components.enablebanking.api.EnableBankingClient.async_start_auth",
            new_callable=AsyncMock,
            return_value=AUTH_URL,
        ) as start_auth,
    ):
        yield start_auth


def test_consent_revoked_hides_the_future_end_date():
    agreed = datetime.fromisoformat(AGREED)
    view = build_consent_view(agreed, CONSENT_REVOKED, NOW)
    attrs = consent_state_attributes(view)
    assert view.status == CONSENT_REVOKED
    assert attrs["consent_status"] == "revoked"
    assert attrs["consent_days_remaining"] == 0
    assert attrs["consent_agreed_until"] == agreed.isoformat()
    assert "consent_expires_at" not in attrs


def test_consent_ok_still_shows_the_end_date():
    agreed = datetime(2027, 5, 28, tzinfo=UTC)
    view = build_consent_view(agreed, None, NOW)
    attrs = consent_state_attributes(view)
    assert view.status == CONSENT_OK
    assert attrs["consent_expires_at"] == agreed.isoformat()
    assert attrs["consent_days_remaining"] > 14


def test_consent_expiring_and_expired_from_the_date_alone():
    soon = NOW + timedelta(days=10)
    assert build_consent_view(soon, None, NOW).status == CONSENT_EXPIRING
    past = NOW - timedelta(days=1)
    expired = build_consent_view(past, None, NOW)
    assert expired.status == CONSENT_EXPIRED
    assert consent_state_attributes(expired)["consent_days_remaining"] == 0
    assert "consent_expires_at" not in consent_state_attributes(expired)


def test_login_method_is_mitid_for_denmark():
    assert bank_login_method("DK") == "MitID"
    assert bank_login_method("nl") == "your bank's login"


def test_reauth_notice_names_the_bank_and_the_steps():
    title, message = reauth_notice("Sydbank", country="DK", auth_url=AUTH_URL, session_dead=True)
    assert title == "Sydbank: re-authorisation required"
    assert f"[Open Sydbank and log in with MitID]({AUTH_URL})" in message
    assert "copy the `code` from the address bar" in message
    assert "Paste the code there" in message
    assert "/config/integrations/integration/enablebanking" in message
    assert "about an hour" in message


def test_stale_threshold_matches_sixteen_hours():
    assert poll_is_stale(None, NOW) is True
    assert poll_is_stale(NOW - timedelta(hours=15), NOW) is False
    assert poll_is_stale(NOW - timedelta(hours=17), NOW) is True


def test_strings_keep_the_numbered_reauth_steps():
    strings = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
    english = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
    dutch = json.loads((ROOT / "translations" / "nl.json").read_text(encoding="utf-8"))
    assert strings == english
    description = strings["config"]["step"]["reauth_auth"]["description"]
    assert description.startswith("**Re-authorise {name}**")
    for step in ("1.", "2.", "3.", "4."):
        assert step in description
    assert "{login_method}" in description
    assert "{auth_url}" in description
    assert "MitID" not in description  # filled in for Danish banks at runtime
    dutch_step = dutch["config"]["step"]["reauth_auth"]
    assert "{name}" in dutch_step["title"]
    assert "{auth_url}" in dutch_step["description"]
    assert "{login_method}" in dutch_step["description"]
    for key, issue in strings["issues"].items():
        assert "description" not in issue
        assert "confirm" in issue["fix_flow"]["step"]
        assert dutch["issues"][key]["fix_flow"]["step"]["confirm"]["description"]


async def test_reauth_with_stored_key_opens_on_the_bank_link(hass, bank_patches):
    entry = _entry(hass)
    result = await _reauth_flow(hass, entry).async_step_reauth(dict(entry.data))
    assert result["type"] == "form"
    assert result["step_id"] == "reauth_auth"
    placeholders = result["description_placeholders"]
    assert placeholders["auth_url"] == AUTH_URL
    assert placeholders["login_method"] == "MitID"
    assert placeholders["name"] == "Sydbank"
    bank_patches.assert_awaited()


async def test_live_session_stays_on_the_key_form(hass, bank_patches):
    entry = _entry(hass)
    with patch(
        "custom_components.enablebanking.api.EnableBankingClient.async_validate",
        new_callable=AsyncMock,
        return_value=True,
    ):
        result = await _reauth_flow(hass, entry).async_step_reauth(dict(entry.data))
    assert result["type"] == "form"
    assert result["step_id"] == "reauth_jwt"
    bank_patches.assert_not_awaited()


async def test_missing_key_asks_before_the_bank_link(hass):
    entry = _entry(hass, **{CONF_PRIVATE_KEY: "", CONF_APP_ID: ""})
    result = await _reauth_flow(hass, entry).async_step_reauth(dict(entry.data))
    assert result["step_id"] == "reauth_jwt"
    assert result["errors"] == {}


async def test_reauth_success_requests_an_immediate_poll(hass, bank_patches):
    entry = _entry(hass)
    flow = _reauth_flow(hass, entry)
    result = await flow.async_step_reauth(dict(entry.data))
    assert result["step_id"] == "reauth_auth"
    with (
        patch(
            "custom_components.enablebanking.api.EnableBankingClient.async_create_session",
            new_callable=AsyncMock,
            return_value={"session_id": "new-session", "access": {"valid_until": AGREED}},
        ),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        done = await flow.async_step_reauth_auth({CONF_AUTH_CODE: "the-code"})
    assert done["type"] == "abort"
    assert done["reason"] == "reauth_successful"
    assert consume_poll_on_setup(hass, entry.entry_id) is True


async def test_session_rejection_notifies_and_does_not_duplicate(hass, bank_patches):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingSessionError("expired")
    )
    with patch.object(type(entry), "async_start_reauth"):
        await coordinator._async_update_data()
        await coordinator._async_update_data()
    bank_patches.assert_awaited_once()
    note = _notes(hass)[f"enablebanking_reauth_{entry.entry_id}"]
    assert note["title"] == "Sydbank: re-authorisation required"
    assert AUTH_URL in note["message"]
    assert "log in with MitID" in note["message"]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"consent_{entry.entry_id}")
    assert issue is not None
    assert issue.translation_key == "consent_revoked"
    assert issue.is_persistent is True
    assert issue.is_fixable is True
    assert issue.data == {"entry_id": entry.entry_id, "action": "reauth"}
    view = coordinator.consent_view()
    assert view.status == CONSENT_REVOKED
    assert "consent_expires_at" not in consent_state_attributes(view)
    sensor = EnableBankingConsentSensor(coordinator)
    assert sensor.native_value == CONSENT_REVOKED
    coordinator._cancel_link_refresh()


async def test_stale_auth_link_is_replaced(hass, bank_patches):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingSessionError("expired")
    )
    fresh = "https://auth.enablebanking.com/ais/start?sessionid=fresh"
    with patch.object(type(entry), "async_start_reauth"):
        await coordinator._async_update_data()
        coordinator._auth_link_at = datetime.now(UTC) - timedelta(minutes=51)
        bank_patches.return_value = fresh
        await coordinator._async_update_data()
    assert bank_patches.await_count == 2
    assert fresh in _notes(hass)[f"enablebanking_reauth_{entry.entry_id}"]["message"]
    assert len(_notes(hass)) == 1
    coordinator._cancel_link_refresh()


async def test_rejected_connection_without_a_dead_session_has_no_bank_link(hass):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingAuthenticationError("jwt")
    )
    with (
        patch.object(type(entry), "async_start_reauth") as reauth,
        patch(
            "custom_components.enablebanking.api.EnableBankingClient.async_start_auth",
            new_callable=AsyncMock,
        ) as start_auth,
    ):
        await coordinator._async_update_data()
    reauth.assert_called_once()
    start_auth.assert_not_awaited()
    message = _notes(hass)[f"enablebanking_reauth_{entry.entry_id}"]["message"]
    assert "rejected the connection" in message
    assert "auth.enablebanking.com" not in message
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"consent_{entry.entry_id}")
    assert issue is not None
    assert issue.translation_key == "consent_rejected"
    coordinator._cancel_link_refresh()


async def test_missing_credentials_point_at_the_integration(hass):
    entry = _entry(hass, **{CONF_PRIVATE_KEY: "", CONF_APP_ID: ""})
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingSessionError("expired")
    )
    with patch.object(type(entry), "async_start_reauth"):
        await coordinator._async_update_data()
    message = _notes(hass)[f"enablebanking_reauth_{entry.entry_id}"]["message"]
    assert "/config/integrations/integration/enablebanking" in message
    assert "auth.enablebanking.com" not in message
    coordinator._cancel_link_refresh()


async def test_successful_poll_clears_the_notice(hass, bank_patches):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingSessionError("expired")
    )
    with patch.object(type(entry), "async_start_reauth"):
        await coordinator._async_update_data()
    coordinator.client.async_get_all_balances = AsyncMock(return_value=BalancesResult())
    with patch.object(coordinator, "_save_cache", new_callable=AsyncMock):
        await coordinator._async_update_data()
    assert f"enablebanking_reauth_{entry.entry_id}" not in _notes(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"consent_{entry.entry_id}") is None
    assert coordinator.consent_invalid is None
    assert coordinator.consent_view().status == CONSENT_OK


async def test_expiring_consent_raises_a_repair(hass):
    soon = (datetime.now(UTC) + timedelta(days=10)).isoformat()
    entry = _entry(hass, **{CONF_CONSENT_EXPIRES_AT: soon})
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(return_value=BalancesResult())
    with patch.object(coordinator, "_save_cache", new_callable=AsyncMock):
        await coordinator._async_update_data()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"consent_{entry.entry_id}")
    assert issue is not None
    assert issue.translation_key == "consent_expiring"
    assert issue.severity == ir.IssueSeverity.WARNING
    assert issue.data["action"] == "reconfigure"
    assert "enablebanking_expiry_" in next(iter(_notes(hass)))


async def test_stored_rejection_survives_a_restart(hass):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.consent_invalid = CONSENT_REVOKED
    await coordinator._save_cache()
    restored = _coordinator(hass, entry)
    await restored.async_load_cache()
    assert restored.last_error == "consent_expired"
    assert restored.consent_view().status == CONSENT_REVOKED


def test_setup_poll_skips_a_full_rate_limit_and_runs_when_stale(hass):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.last_refresh = datetime.now(UTC)
    coordinator._cached["stable"] = _account(polled=datetime.now(UTC) - timedelta(days=3))
    assert coordinator.needs_catchup() is False
    assert coordinator.needs_setup_poll() is True
    coordinator._cached["stable"].rate_limited_until = datetime.now(UTC) + timedelta(hours=2)
    assert coordinator.needs_setup_poll() is False


async def test_setup_after_reauth_polls_immediately(hass):
    entry = _entry(hass)
    request_poll_on_setup(hass, entry.entry_id)
    scheduled: dict[str, object] = {}

    def _later(_hass, delay, action):
        scheduled["delay"] = delay
        scheduled["action"] = action
        return lambda: None

    integration = MagicMock()
    integration.version = "0.11.0b3"
    with (
        patch(
            "custom_components.enablebanking.async_get_integration",
            new_callable=AsyncMock,
            return_value=integration,
        ),
        patch("custom_components.enablebanking.async_setup_panel", new_callable=AsyncMock),
        patch("custom_components.enablebanking.async_setup_llm_api"),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            new_callable=AsyncMock,
        ),
        patch("custom_components.enablebanking.async_call_later", side_effect=_later),
        patch.object(EnableBankingCoordinator, "async_refresh", new_callable=AsyncMock) as refresh,
        patch.object(EnableBankingCoordinator, "register_scheduled_polls", return_value=[]),
    ):
        assert await async_setup_entry(hass, entry) is True
        action = scheduled["action"]
        assert scheduled["delay"] == 0.0
        await action(datetime.now(UTC))
    refresh.assert_awaited()


async def test_refresh_button_and_service_use_the_same_poll(hass):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.async_refresh = AsyncMock()
    button = EnableBankingRefreshButton(coordinator)
    button.hass = hass
    await button.async_press()
    _register_services(hass)
    await hass.services.async_call(DOMAIN, "refresh", blocking=True)
    assert coordinator.async_refresh.await_count == 2
    await async_poll_coordinator(coordinator)
    assert coordinator.async_refresh.await_count == 3


async def test_repair_opens_with_a_confirm_step(hass):
    entry = _entry(hass)
    issue_id = f"consent_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="consent_revoked",
        translation_placeholders={
            "name": "Sydbank",
            "login_method": "MitID",
            "agreed_until": "28 May 2027",
        },
        data={"entry_id": entry.entry_id, "action": "reauth"},
    )
    flow = ConsentRepairFlow({"entry_id": entry.entry_id, "action": "reauth"})
    flow.hass = hass
    flow.context = {"issue_id": issue_id}
    result = await flow.async_step_init()
    assert result["type"] == "form"
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["name"] == "Sydbank"


async def test_removing_the_bank_clears_the_notice(hass, bank_patches):
    entry = _entry(hass)
    coordinator = _coordinator(hass, entry)
    coordinator.client.async_get_all_balances = AsyncMock(
        side_effect=EnableBankingSessionError("expired")
    )
    with patch.object(type(entry), "async_start_reauth"):
        await coordinator._async_update_data()
    coordinator._cancel_link_refresh()
    await async_remove_entry(hass, entry)
    assert _notes(hass) == {}
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"consent_{entry.entry_id}") is None
