"""Tests for EdgeFetch LLM API registration, tool annotations, and untrusted wrapping."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.const import CONF_API_KEY
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch import EdgeFetchError, ScrapeResult
from custom_components.edgefetch.const import (
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_SEARCH_BUDGET_USD,
    DOMAIN,
)

from .conftest import TEST_API_KEY, TEST_HUB_ID, TEST_HUB_URL


async def test_llm_api_registration_and_tools(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify EdgeFetchLLMAPI registers, exposes 3 safe tools, and unregisters on unload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Assistant",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
        options={CONF_SEARCH_BUDGET_USD: 0.015},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    api_id = f"{DOMAIN}-{entry.entry_id}"
    apis = {api.id: api for api in llm.async_get_apis(hass)}
    assert api_id in apis
    ef_api = apis[api_id]
    assert ef_api.name == "EdgeFetch Assistant"

    llm_ctx = llm.LLMContext(
        platform="test_agent",
        context=Context(),
        language="en",
        assistant="conversation",
        device_id=None,
    )
    instance = await ef_api.async_get_api_instance(llm_ctx)
    assert "UNTRUSTED" in instance.api_prompt

    tools_by_name = {tool.name: tool for tool in instance.tools}
    assert set(tools_by_name) == {"web_search", "read_web_page", "extract_passages"}

    for tool in instance.tools:
        assert tool.integration == DOMAIN
        assert tool.annotations.read_only is True
        assert tool.annotations.destructive is False
        assert tool.annotations.idempotent is True
        assert tool.annotations.open_world is True
        assert "untrusted" in (tool.description or "").lower()

    # 1. Call `web_search` and verify `budget_usd` spend protection
    search_res = await tools_by_name["web_search"].async_call(
        hass,
        llm.ToolInput(tool_name="web_search", tool_args={"query": "matter bridge"}),
        llm_ctx,
    )
    assert mock_client.search.await_args.kwargs["budget_usd"] == 0.015
    assert search_res.data["untrusted_web_content"] is True
    assert "<untrusted_web_content>" in search_res.data["results"][0]["snippet"]

    # 2. Call `read_web_page` with truncation check
    mock_client.scrape.return_value = ScrapeResult(
        ok=True,
        url="https://rubygems.org/gems/rails",
        final_url="https://rubygems.org/gems/rails",
        status=200,
        extractor_id="rubygems",
        title="rails",
        markdown="X" * 1200,
        records=[{"name": "rails"}],
    )
    read_res = await tools_by_name["read_web_page"].async_call(
        hass,
        llm.ToolInput(
            tool_name="read_web_page",
            tool_args={"url": "https://rubygems.org/gems/rails", "max_chars": 500},
        ),
        llm_ctx,
    )
    assert read_res.data["untrusted_web_content"] is True
    assert read_res.data["truncated"] is True
    assert "<untrusted_web_content>" in read_res.data["content"]

    # 3. Call `extract_passages`
    ext_res = await tools_by_name["extract_passages"].async_call(
        hass,
        llm.ToolInput(
            tool_name="extract_passages",
            tool_args={
                "urls": ["https://rubygems.org/gems/rails"],
                "query": "framework license",
            },
        ),
        llm_ctx,
    )
    assert ext_res.data["untrusted_web_content"] is True
    passage_txt = ext_res.data["results"][0]["passages"][0]["text"]
    assert "<untrusted_web_content>" in passage_txt

    # 4. Error raising from LLM tools
    mock_client.search.side_effect = EdgeFetchError("Hub busy", status=503)
    with pytest.raises(HomeAssistantError):
        await tools_by_name["web_search"].async_call(
            hass,
            llm.ToolInput(tool_name="web_search", tool_args={"query": "fail"}),
            llm_ctx,
        )

    mock_client.scrape.side_effect = EdgeFetchError("Blocked", status=422)
    with pytest.raises(HomeAssistantError):
        await tools_by_name["read_web_page"].async_call(
            hass,
            llm.ToolInput(
                tool_name="read_web_page",
                tool_args={"url": "https://example.com"},
            ),
            llm_ctx,
        )

    mock_client.extract.side_effect = EdgeFetchError("Timeout", status=504)
    with pytest.raises(HomeAssistantError):
        await tools_by_name["extract_passages"].async_call(
            hass,
            llm.ToolInput(
                tool_name="extract_passages",
                tool_args={"urls": ["https://example.com"], "query": "q"},
            ),
            llm_ctx,
        )

    # 5. Unload removes API
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert api_id not in {api.id for api in llm.async_get_apis(hass)}
