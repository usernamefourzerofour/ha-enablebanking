"""Pagination is all-or-nothing, GET only, and does not log financial payloads."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.enablebanking.api import EnableBankingClient
from custom_components.enablebanking.errors import (
    EnableBankingAPIError,
    EnableBankingRateLimitError,
)

START, END = date(2026, 9, 1), date(2026, 9, 30)


async def test_all_pages_and_query_parameters():
    client = EnableBankingClient(MagicMock(), "jwt", "session")
    client._request = AsyncMock(
        side_effect=[
            {"transactions": [{"entry_reference": "1"}], "continuation_key": "opaque-key"},
            {"transactions": [{"entry_reference": "2"}], "continuation_key": None},
        ]
    )
    assert len(await client.async_get_transactions_complete("uid", START, END)) == 2
    calls = client._request.await_args_list
    assert calls[0].args == ("GET", "/accounts/uid/transactions")
    assert calls[0].kwargs["params"] == {
        "date_from": "2026-09-01",
        "date_to": "2026-09-30",
        "strategy": "default",
    }
    assert calls[1].kwargs["params"]["continuation_key"] == "opaque-key"


@pytest.mark.parametrize(
    "second",
    [
        {"transactions": [], "continuation_key": "repeat"},
        {"not_transactions": []},
        {"transactions": ["bad-row"]},
        EnableBankingRateLimitError("limited"),
    ],
)
async def test_no_partial_success(second):
    client = EnableBankingClient(MagicMock(), "jwt", "session")
    client._request = AsyncMock(
        side_effect=[
            {"transactions": [{"entry_reference": "1"}], "continuation_key": "repeat"},
            second,
        ]
    )
    with pytest.raises(EnableBankingAPIError):
        await client.async_get_transactions_complete("uid", START, END)


async def test_financial_response_body_not_logged(caplog):
    response = MagicMock(status=200)
    response.text = AsyncMock(return_value='{"transactions": [{"description": "SECRET_SHOP"}]}')
    response.json = AsyncMock(return_value={"transactions": []})
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.request.return_value = context
    client = EnableBankingClient(session, "SECRET_JWT", "SECRET_SESSION")
    with caplog.at_level("DEBUG"):
        await client.async_get_transactions_complete("SECRET_ACCOUNT", START, END)
    assert not any(
        secret in caplog.text
        for secret in (
            "SECRET_SHOP",
            "SECRET_JWT",
            "SECRET_SESSION",
            "SECRET_ACCOUNT",
        )
    )
