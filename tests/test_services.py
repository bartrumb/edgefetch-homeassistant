"""Tests for EdgeFetch data-returning actions (`SupportsResponse.ONLY`)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from edgefetch import EdgeFetchError, EdgeFetchRateLimitError, ScrapeResult
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch.const import (
    ACTION_MARKDOWN_MAX_CHARS,
    CONF_HUB_URL,
    DOMAIN,
    SERVICE_CATALOG,
    SERVICE_EXTRACT,
    SERVICE_SCRAPE,
    SERVICE_SEARCH,
)

from .conftest import API_KEY, HUB_URL


async def _setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch (hub.example.com)",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_all_four_actions_return_data(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify search, scrape, extract, and catalog actions return trimmed JSON."""
    entry = await _setup_entry(hass)

    search_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH,
        {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "query": "matter bridge"},
        blocking=True,
        return_response=True,
    )
    assert search_resp is not None
    assert search_resp["count"] == 1
    assert search_resp["results"][0]["url"] == "https://docs.example.com/matter"

    scrape_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_SCRAPE,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "url": "https://shop.example.com/products/sensor",
            "formats": ["markdown", "records"],
        },
        blocking=True,
        return_response=True,
    )
    assert scrape_resp is not None
    assert scrape_resp["extractor_id"] == "shopify-product"
    assert scrape_resp["truncated"] is False
    assert scrape_resp["records"][0]["price"] == "$29.99"

    extract_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_EXTRACT,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "urls": ["https://docs.example.com/sensor"],
            "query": "battery life",
        },
        blocking=True,
        return_response=True,
    )
    assert extract_resp is not None
    assert extract_resp["results"][0]["chunks"][0]["heading"] == "Battery"

    catalog_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_CATALOG,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "url": "https://shop.example.com",
            "platform": "shopify",
        },
        blocking=True,
        return_response=True,
    )
    assert catalog_resp is not None
    assert catalog_resp["catalog_id"] == "cat_example_01"
    assert catalog_resp["products"] == 12


async def test_scrape_caps_large_markdown_and_surfaces_errors(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify 20,000-character cap on `edgefetch.scrape` and error translation."""
    entry = await _setup_entry(hass)

    huge_md = "A" * 25_500
    mock_client.scrape.return_value = ScrapeResult(
        ok=True,
        url="https://docs.example.com/huge",
        final_url="https://docs.example.com/huge",
        status=200,
        markdown=huge_md,
        artifact_id="art_123",
    )

    capped = await hass.services.async_call(
        DOMAIN,
        SERVICE_SCRAPE,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "url": "https://docs.example.com/huge",
        },
        blocking=True,
        return_response=True,
    )
    assert capped is not None
    assert len(capped["markdown"]) == ACTION_MARKDOWN_MAX_CHARS
    assert capped["truncated"] is True
    assert capped["nextOffset"] == ACTION_MARKDOWN_MAX_CHARS
    assert capped["artifactId"] == "art_123"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_CATALOG,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id},
            blocking=True,
            return_response=True,
        )

    mock_client.scrape.side_effect = EdgeFetchError("SSRF blocked", status=400, code="invalid_url")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SCRAPE,
            {
                ATTR_CONFIG_ENTRY_ID: entry.entry_id,
                "url": "https://docs.example.com/bad",
            },
            blocking=True,
            return_response=True,
        )

    mock_client.search.side_effect = EdgeFetchRateLimitError("Slow down", retry_after=10.0)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SEARCH,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "query": "test"},
            blocking=True,
            return_response=True,
        )
