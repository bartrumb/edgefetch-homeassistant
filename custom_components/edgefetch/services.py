"""Data-returning actions for the EdgeFetch integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

import probatio
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, service

from .const import (
    ACTION_MARKDOWN_MAX_CHARS,
    CONF_DEFAULT_FORMATS,
    CONF_MAX_RESULTS,
    CONF_SEARCH_BUDGET_USD,
    DEFAULT_FORMATS,
    DEFAULT_MAX_RESULTS,
    DEFAULT_SEARCH_BUDGET_USD,
    DOMAIN,
    MAX_SEARCH_BUDGET_USD,
    MIN_SEARCH_BUDGET_USD,
    SERVICE_CATALOG,
    SERVICE_EXTRACT,
    SERVICE_SCRAPE,
    SERVICE_SEARCH,
    SUPPORTED_SCRAPE_FORMATS,
)
from .exceptions import (
    EdgeFetchAuthError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
)

if TYPE_CHECKING:
    from . import EdgeFetchConfigEntry

CATALOG_RECORD_CAP = 250

SEARCH_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("query"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("max_results"): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=1, max=20),
        ),
        probatio.Optional("time_range"): probatio.In(["day", "week", "month", "year"]),
        probatio.Optional("detail", default="standard"): probatio.In(
            ["compact", "standard", "full"]
        ),
        probatio.Optional("budget_usd"): probatio.All(
            probatio.Coerce(float),
            probatio.Range(min=MIN_SEARCH_BUDGET_USD, max=MAX_SEARCH_BUDGET_USD),
        ),
    }
)

SCRAPE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("url"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("formats"): probatio.All(
            cv.ensure_list,
            [probatio.In(SUPPORTED_SCRAPE_FORMATS)],
            probatio.Length(min=1),
        ),
        probatio.Optional("json_filter"): cv.string,
        probatio.Optional("query"): cv.string,
    }
)

EXTRACT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("urls"): probatio.All(
            cv.ensure_list,
            [probatio.All(cv.string, probatio.Length(min=1))],
            probatio.Length(min=1, max=20),
        ),
        probatio.Optional("query"): cv.string,
        probatio.Optional("chunks_per_source"): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=1, max=10),
        ),
    }
)

CATALOG_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("url"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("platform"): probatio.In(["auto", "shopify", "woocommerce"]),
        probatio.Optional("collection"): cv.string,
        probatio.Optional("fields"): probatio.In(["full", "lean"]),
        probatio.Optional("max_pages"): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=1, max=50),
        ),
        probatio.Optional("limit"): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=1, max=250),
        ),
        probatio.Optional("offset"): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=0),
        ),
        probatio.Optional("available_only"): cv.boolean,
        probatio.Optional("query"): cv.string,
    }
)


def _raise_action_error(err: EdgeFetchError) -> NoReturn:
    """Translate an EdgeFetchError into a Home Assistant action exception."""
    if err.code in {"invalid_url", "invalid_hub_url", "bad_request"} or err.status in {
        400,
        422,
    }:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_action_input",
            translation_placeholders={"error": str(err)},
        ) from err

    if isinstance(err, EdgeFetchAuthError):
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_auth_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    if isinstance(err, EdgeFetchRateLimitError):
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="action_rate_limited",
            translation_placeholders={"error": str(err)},
        ) from err

    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="action_failed",
        translation_placeholders={"error": str(err)},
    ) from err


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register EdgeFetch data-returning actions."""
    if hass.services.has_service(DOMAIN, SERVICE_SEARCH):
        return

    async def async_handle_search(call: ServiceCall) -> ServiceResponse:
        """Execute `edgefetch.search` and return trimmed search results."""
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass,
            DOMAIN,
            call.data[ATTR_CONFIG_ENTRY_ID],
        )
        entry.runtime_data.call_tracker.consume_or_raise()

        max_results = int(
            call.data.get(
                "max_results",
                entry.options.get(CONF_MAX_RESULTS, DEFAULT_MAX_RESULTS),
            )
        )
        entry_budget = float(entry.options.get(CONF_SEARCH_BUDGET_USD, DEFAULT_SEARCH_BUDGET_USD))
        raw_call_budget = call.data.get("budget_usd")
        effective_budget = (
            min(float(raw_call_budget), entry_budget)
            if raw_call_budget is not None
            else entry_budget
        )

        try:
            result = await entry.runtime_data.client.search(
                query=call.data["query"],
                max_results=max_results,
                time_range=call.data.get("time_range"),
                detail=call.data.get("detail", "standard"),
                budget_usd=effective_budget,
            )
        except EdgeFetchError as err:
            _raise_action_error(err)

        items: list[dict[str, Any]] = []
        for hit in result.results:
            item: dict[str, Any] = {
                "title": hit.title,
                "url": hit.url,
                "snippet": hit.snippet,
            }
            if hit.description is not None:
                item["description"] = hit.description
            if hit.score is not None:
                item["score"] = hit.score
            if hit.published_date is not None:
                item["published_date"] = hit.published_date
            if hit.markdown is not None:
                item["markdown"] = hit.markdown[:ACTION_MARKDOWN_MAX_CHARS]
            items.append(item)

        return {
            "ok": result.ok,
            "query": result.query,
            "provider": result.provider,
            "cached": result.cached,
            "results": items,
        }

    async def async_handle_scrape(call: ServiceCall) -> ServiceResponse:
        """Execute `edgefetch.scrape` with 20k-character Markdown safety cap."""
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass,
            DOMAIN,
            call.data[ATTR_CONFIG_ENTRY_ID],
        )
        entry.runtime_data.call_tracker.consume_or_raise()

        formats: list[str] = list(
            call.data.get(
                "formats",
                entry.options.get(CONF_DEFAULT_FORMATS, DEFAULT_FORMATS),
            )
        )
        try:
            result = await entry.runtime_data.client.scrape(
                url=call.data["url"],
                formats=formats,
                json_filter=call.data.get("json_filter"),
                query=call.data.get("query"),
            )
        except EdgeFetchError as err:
            _raise_action_error(err)

        markdown = result.markdown
        truncated = result.truncated
        next_offset = result.next_offset

        if markdown is not None and len(markdown) > ACTION_MARKDOWN_MAX_CHARS:
            markdown = markdown[:ACTION_MARKDOWN_MAX_CHARS]
            truncated = True
            if next_offset is None:
                next_offset = ACTION_MARKDOWN_MAX_CHARS

        response: dict[str, Any] = {
            "ok": result.ok,
            "url": result.url,
            "final_url": result.final_url,
            "status": result.status,
            "via": result.via,
            "cached": result.cached,
            "rendered": result.rendered,
            "extractor_id": result.extractor_id,
            "title": result.title,
            "description": result.description,
            "markdown": markdown,
            "records": result.records,
            "links": result.links,
            "json": result.json_data,
            "metadata": result.metadata,
            "truncated": truncated,
        }
        if next_offset is not None:
            response["next_offset"] = next_offset
        return response

    async def async_handle_extract(call: ServiceCall) -> ServiceResponse:
        """Execute `edgefetch.extract` to retrieve BM25-ranked passages."""
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass,
            DOMAIN,
            call.data[ATTR_CONFIG_ENTRY_ID],
        )
        urls = list(call.data["urls"])
        entry.runtime_data.call_tracker.consume_or_raise(units=max(1, len(urls)))

        try:
            result = await entry.runtime_data.client.extract(
                urls=urls,
                query=call.data.get("query"),
                chunks_per_source=call.data.get("chunks_per_source"),
            )
        except EdgeFetchError as err:
            _raise_action_error(err)

        items: list[dict[str, Any]] = []
        for entry_item in result.results:
            chunks = [
                {
                    "ordinal": chunk.ordinal,
                    "heading": chunk.heading,
                    "score": chunk.score,
                    "text": chunk.text[:ACTION_MARKDOWN_MAX_CHARS],
                }
                for chunk in entry_item.chunks
            ]
            items.append(
                {
                    "url": entry_item.url,
                    "final_url": entry_item.final_url,
                    "status": entry_item.status,
                    "title": entry_item.title,
                    "extractor_id": entry_item.extractor_id,
                    "cached": entry_item.cached,
                    "no_relevant_match": entry_item.no_relevant_match,
                    "score": entry_item.score,
                    "chunks": chunks,
                }
            )

        return {
            "ok": result.ok,
            "query": result.query,
            "via": result.via,
            "results": items,
            "failed_results": result.failed_results,
        }

    async def async_handle_catalog(call: ServiceCall) -> ServiceResponse:
        """Execute `edgefetch.catalog` for Shopify and WooCommerce storefronts."""
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass,
            DOMAIN,
            call.data[ATTR_CONFIG_ENTRY_ID],
        )
        entry.runtime_data.call_tracker.consume_or_raise()

        try:
            result = await entry.runtime_data.client.catalog(
                url=call.data["url"],
                platform=call.data.get("platform"),
                collection=call.data.get("collection"),
                fields=call.data.get("fields"),
                max_pages=call.data.get("max_pages"),
                limit=call.data.get("limit"),
                offset=call.data.get("offset"),
                available_only=call.data.get("available_only"),
                query=call.data.get("query"),
            )
        except EdgeFetchError as err:
            _raise_action_error(err)

        records = result.records[:CATALOG_RECORD_CAP]
        truncated = len(result.records) > CATALOG_RECORD_CAP
        response: dict[str, Any] = {
            "ok": result.ok,
            "catalog_id": result.catalog_id,
            "status": result.status,
            "platform": result.platform,
            "origin": result.origin,
            "products": result.products,
            "variants": result.variants,
            "has_more": result.has_more or truncated,
            "truncated": truncated,
            "records": records,
        }
        if result.diff is not None:
            response["diff"] = result.diff
        return response

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEARCH,
        async_handle_search,
        schema=SEARCH_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SCRAPE,
        async_handle_scrape,
        schema=SCRAPE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_EXTRACT,
        async_handle_extract,
        schema=EXTRACT_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CATALOG,
        async_handle_catalog,
        schema=CATALOG_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
