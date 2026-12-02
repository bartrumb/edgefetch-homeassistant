"""Tests for EdgeFetch diagnostics redaction."""

from __future__ import annotations

from unittest.mock import MagicMock

from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch.const import (
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_ADAPTER_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)
from custom_components.edgefetch.diagnostics import async_get_config_entry_diagnostics

from .conftest import API_KEY, HUB_URL


async def test_diagnostics_redacts_keys_and_credentialed_urls(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify diagnostics never leak caller keys or URL credentials/tokens."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_WATCHED_PAGE,
                "title": "Feed",
                "unique_id": "feed_1",
                "data": {
                    CONF_NAME: "Feed",
                    CONF_URL: "https://alice:supersecret@example.com/feed?token=tok_999&page=2",
                    CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
                    CONF_FIELD_PATH: "price",
                    CONF_SCAN_INTERVAL_MINUTES: 15,
                },
            }
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    serialized = repr(diag)

    assert API_KEY not in serialized
    assert "supersecret" not in serialized
    assert "tok_999" not in serialized
    assert diag["entry"]["data"][CONF_API_KEY] == REDACTED
    sub_diag = next(iter(diag["entry"]["subentries"].values()))
    assert "page=2" in sub_diag["data"][CONF_URL]
    assert REDACTED in sub_diag["data"][CONF_URL]
