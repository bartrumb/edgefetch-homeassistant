"""Tests for EdgeFetch data-returning actions (`search`, `scrape`, `extract`, `catalog`)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
    ScrapeResult,
)
from custom_components.edgefetch.const import (
    ACTION_MARKDOWN_MAX_CHARS,
    CONF_DAILY_CALL_CAP,
    CONF_DEFAULT_FORMATS,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_MAX_RESULTS,
    CONF_SEARCH_BUDGET_USD,
    DOMAIN,
    SERVICE_CATALOG,
    SERVICE_EXTRACT,
    SERVICE_SCRAPE,
    SERVICE_SEARCH,
)
from custom_components.edgefetch.coordinator import daily_cap_issue_id

from .conftest import TEST_API_KEY, TEST_HUB_ID, TEST_HUB_URL


async def _setup_loaded_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            "is_addon": False,
        },
        options={
            CONF_MAX_RESULTS: 7,
            CONF_DEFAULT_FORMATS: ["markdown", "links"],
            CONF_DAILY_CALL_CAP: 500,
            CONF_SEARCH_BUDGET_USD: 0.025,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_services_registered_in_async_setup(hass: HomeAssistant) -> None:
    """Verify actions exist when `async_setup` runs even without a config entry."""
    assert await async_setup_component(hass, DOMAIN, {})
    for action in (SERVICE_SEARCH, SERVICE_SCRAPE, SERVICE_EXTRACT, SERVICE_CATALOG):
        assert hass.services.has_service(DOMAIN, action)


async def test_search_action_uses_options_and_returns_hits(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test `edgefetch.search` defaults `max_results` to entry option and returns JSON."""
    entry = await _setup_loaded_entry(hass)

    resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "query": "home assistant matter",
            "time_range": "month",
        },
        blocking=True,
        return_response=True,
    )
    mock_client.search.assert_awaited_once_with(
        query="home assistant matter",
        max_results=7,
        time_range="month",
        detail="standard",
        budget_usd=0.025,
    )
    assert resp is not None
    assert resp["ok"] is True
    assert resp["results"][0]["title"] == "Matter Integration Guide"

    # Per-call budget_usd lower than entry cap is honored; higher is capped at entry cap
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "query": "free search",
            "budget_usd": 0.0,
        },
        blocking=True,
        return_response=True,
    )
    assert mock_client.search.await_args_list[-1].kwargs["budget_usd"] == 0.0

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "query": "capped search",
            "budget_usd": 1.5,
        },
        blocking=True,
        return_response=True,
    )
    assert mock_client.search.await_args_list[-1].kwargs["budget_usd"] == 0.025


async def test_daily_call_cap_raises_repair_issue_and_clears_on_option_increase(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify hitting `daily_call_cap` creates a Repair issue, blocks calls, and clears cleanly."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="hub-cap-test",
        title="EdgeFetch Capped",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
        options={
            CONF_MAX_RESULTS: 5,
            CONF_DEFAULT_FORMATS: ["markdown"],
            CONF_DAILY_CALL_CAP: 2,
            CONF_SEARCH_BUDGET_USD: 0.01,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    issue_reg = ir.async_get(hass)
    issue_id = daily_cap_issue_id(entry.entry_id)
    assert issue_reg.async_get_issue(DOMAIN, issue_id) is None

    # Calls 1 and 2 succeed
    for _ in range(2):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SEARCH,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "query": "ok"},
            blocking=True,
            return_response=True,
        )

    # Call 3 hits daily_call_cap -> raises HomeAssistantError + creates Repair issue
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SCRAPE,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "url": "https://rubygems.org/gems/rails"},
            blocking=True,
            return_response=True,
        )

    issue = issue_reg.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == ir.IssueSeverity.WARNING
    assert issue.translation_key == "daily_call_cap_reached"

    # Increasing daily_call_cap in options reloads entry and clears Repair issue
    opt_flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        opt_flow["flow_id"],
        {
            CONF_MAX_RESULTS: 5,
            CONF_DEFAULT_FORMATS: ["markdown"],
            CONF_DAILY_CALL_CAP: 10,
            CONF_SEARCH_BUDGET_USD: 0.01,
        },
    )
    await hass.async_block_till_done()

    assert issue_reg.async_get_issue(DOMAIN, issue_id) is None
    # Subsequent call succeeds
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SEARCH,
        {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "query": "after cap increase"},
        blocking=True,
        return_response=True,
    )
    assert await hass.config_entries.async_remove(entry.entry_id)


async def test_scrape_action_truncates_large_markdown(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test `edgefetch.scrape` caps Markdown at 20,000 chars with `truncated` + `next_offset`."""
    entry = await _setup_loaded_entry(hass)
    huge_md = "A" * (ACTION_MARKDOWN_MAX_CHARS + 500)
    mock_client.scrape.return_value = ScrapeResult(
        ok=True,
        url="https://docs.example.com/huge",
        final_url="https://docs.example.com/huge",
        status=200,
        via="worker-1",
        extractor_id="docs",
        title="Huge Page",
        markdown=huge_md,
        truncated=False,
        next_offset=None,
    )

    resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_SCRAPE,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "url": "https://docs.example.com/huge",
        },
        blocking=True,
        return_response=True,
    )
    mock_client.scrape.assert_awaited_once_with(
        url="https://docs.example.com/huge",
        formats=["markdown", "links"],
        json_filter=None,
        query=None,
    )
    assert resp is not None
    assert len(resp["markdown"]) == ACTION_MARKDOWN_MAX_CHARS
    assert resp["truncated"] is True
    assert resp["next_offset"] == ACTION_MARKDOWN_MAX_CHARS


async def test_extract_and_catalog_actions(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test `edgefetch.extract` and `edgefetch.catalog` return structured JSON."""
    entry = await _setup_loaded_entry(hass)

    ext_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_EXTRACT,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "urls": ["https://rubygems.org/gems/rails"],
            "query": "framework license",
            "chunks_per_source": 2,
        },
        blocking=True,
        return_response=True,
    )
    assert ext_resp is not None
    assert ext_resp["ok"] is True
    assert ext_resp["results"][0]["chunks"][0]["text"] == "Released under the MIT License."

    cat_resp = await hass.services.async_call(
        DOMAIN,
        SERVICE_CATALOG,
        {
            ATTR_CONFIG_ENTRY_ID: entry.entry_id,
            "url": "https://store.example.com",
            "platform": "shopify",
            "fields": "lean",
            "available_only": True,
            "limit": 10,
        },
        blocking=True,
        return_response=True,
    )
    assert cat_resp is not None
    assert cat_resp["platform"] == "shopify"
    assert len(cat_resp["records"]) == 2
    assert cat_resp["diff"] == {"added": 1, "removed": 0}


async def test_action_error_mapping(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify actions raise translated ServiceValidationError / HomeAssistantError."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # 1. Invalid URL -> ServiceValidationError
    mock_client.scrape.side_effect = EdgeFetchError(
        "Private URL rejected",
        status=422,
        code="invalid_url",
    )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SCRAPE,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "url": "http://127.0.0.1"},
            blocking=True,
            return_response=True,
        )

    # 2. Auth error -> HomeAssistantError
    mock_client.search.side_effect = EdgeFetchAuthError("Insufficient scope", status=403)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SEARCH,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "query": "test"},
            blocking=True,
            return_response=True,
        )

    # 3. Rate limit -> HomeAssistantError
    mock_client.extract.side_effect = EdgeFetchRateLimitError("Slow down", retry_after=10.0)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_EXTRACT,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "urls": ["https://example.com"]},
            blocking=True,
            return_response=True,
        )

    # 4. Connection error -> HomeAssistantError
    mock_client.catalog.side_effect = EdgeFetchConnectionError("Hub unreachable")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_CATALOG,
            {ATTR_CONFIG_ENTRY_ID: entry.entry_id, "url": "https://store.example.com"},
            blocking=True,
            return_response=True,
        )
