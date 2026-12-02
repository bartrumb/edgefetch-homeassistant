"""Tests for EdgeFetch LLM API registration and tool execution."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from edgefetch import EdgeFetchError, ScrapeResult
from homeassistant.const import CONF_API_KEY
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch.const import CONF_HUB_URL, DOMAIN

from .conftest import API_KEY, HUB_URL


def _unwrap_result(res: Any) -> dict[str, Any]:
    if hasattr(llm, "ToolResult") and isinstance(res, llm.ToolResult):
        return dict(res.data)
    return dict(res)


async def test_llm_api_registration_tools_and_untrusted_wrapping(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify LLM API registers on setup, exposes 3 untrusted-tagged tools, and unloads."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    api_id = f"{DOMAIN}-{entry.entry_id}"
    apis = {api.id: api for api in llm.async_get_apis(hass)}
    assert api_id in apis

    llm_ctx = llm.LLMContext(
        platform="test_agent",
        context=Context(),
        language="en",
        assistant="conversation",
        device_id=None,
    )
    api_instance = await llm.async_get_api(hass, api_id, llm_ctx)
    tool_names = [t.name for t in api_instance.tools]
    assert tool_names == ["web_search", "read_web_page", "extract_passages"]
    for tool in api_instance.tools:
        assert tool.integration == DOMAIN
        assert "untrusted" in (tool.description or "").lower()

    search_out = _unwrap_result(
        await api_instance.async_call_tool(
            llm.ToolInput(
                tool_name="web_search",
                tool_args={"query": "matter bridge", "max_results": 3},
            )
        )
    )
    assert "UNTRUSTED EXTERNAL WEB CONTENT" in search_out["untrusted_content_notice"]
    assert search_out["results"][0]["url"] == "https://docs.example.com/matter"

    mock_client.scrape.return_value = ScrapeResult(
        ok=True,
        url="https://docs.example.com/long",
        final_url="https://docs.example.com/long",
        status=200,
        title="Long Doc",
        markdown="X" * 9_500,
    )
    page_out = _unwrap_result(
        await api_instance.async_call_tool(
            llm.ToolInput(
                tool_name="read_web_page",
                tool_args={"url": "https://docs.example.com/long"},
            )
        )
    )
    assert page_out["truncated"] is True
    assert "<untrusted_web_content>" in page_out["content"]

    passages_out = _unwrap_result(
        await api_instance.async_call_tool(
            llm.ToolInput(
                tool_name="extract_passages",
                tool_args={
                    "urls": ["https://docs.example.com/sensor"],
                    "query": "battery life",
                },
            )
        )
    )
    assert "<untrusted_web_content>" in passages_out["results"][0]["passages"][0]["text"]

    mock_client.search.side_effect = EdgeFetchError("Hub busy", status=503)
    with pytest.raises(HomeAssistantError):
        await api_instance.async_call_tool(
            llm.ToolInput(tool_name="web_search", tool_args={"query": "fail"})
        )

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert api_id not in {api.id for api in llm.async_get_apis(hass)}
