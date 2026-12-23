"""Tests for EdgeFetch config-entry diagnostics redaction."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch import ScrapeResult
from custom_components.edgefetch.const import (
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_ADAPTER_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)
from custom_components.edgefetch.diagnostics import (
    REDACTED,
    async_get_config_entry_diagnostics,
    redact_url_credentials,
)

from .conftest import TEST_API_KEY, TEST_HUB_ID, TEST_HUB_URL


async def test_config_entry_diagnostics_redacts_secrets_and_url_credentials(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Ensure caller keys and embedded URL userinfo never leak in diagnostics."""
    mock_client.scrape.return_value = ScrapeResult(
        ok=True,
        url="https://alice:supersecret@example.com/feed",
        final_url="https://alice:supersecret@example.com/feed",
        status=200,
        via="hub-direct",
        extractor_id="rss",
        metadata={"items": 4},
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Hub",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
        subentries_data=[
            {
                "data": {
                    CONF_NAME: "Feed Items",
                    CONF_URL: "https://alice:supersecret@example.com/feed",
                    CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
                    CONF_FIELD_PATH: "items",
                    CONF_SCAN_INTERVAL_MINUTES: 15,
                },
                "subentry_type": SUBENTRY_TYPE_WATCHED_PAGE,
                "title": "Feed Items",
                "unique_id": "sub-diag-1",
            }
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(diag)

    assert TEST_API_KEY not in serialized
    assert "supersecret" not in serialized
    assert "alice:" not in serialized
    assert diag["entry"]["data"][CONF_API_KEY] == REDACTED
    assert diag["hub"]["adapter_count"] == 491
    assert diag["watched_pages"][0]["snapshot"]["url"] == ("https://**REDACTED**@example.com/feed")
    assert redact_url_credentials("https://[::1]:8443/ok") == "https://[::1]:8443/ok"
    assert (
        redact_url_credentials("https://u:p@[::1]:8443/ok") == "https://**REDACTED**@[::1]:8443/ok"
    )
