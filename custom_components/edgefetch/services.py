"""Actions (services) for the EdgeFetch integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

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

from edgefetch import (
    CatalogResult,
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
    ExtractResult,
    ScrapeResult,
    SearchResult,
)

from .const import (
    ACTION_MARKDOWN_MAX_CHARS,
    CONF_DEFAULT_FORMATS,
    CONF_MAX_RESULTS,
    DEFAULT_FORMATS,
    DEFAULT_MAX_RESULTS,
    DOMAIN,
    SERVICE_CATALOG,
    SERVICE_EXTRACT,
    SERVICE_SCRAPE,
    SERVICE_SEARCH,
    SUPPORTED_SCRAPE_FORMATS,
)

if TYPE_CHECKING:
    from . import EdgeFetchConfigEntry

SEARCH_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("query"): cv.string,
        probatio.Optional("max_results"): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=20)
        ),
        probatio.Optional("time_range"): probatio.In(["day", "week", "month", "year"]),
        probatio.Optional("detail", default="standard"): probatio.In(
            ["compact", "standard", "full"]
        ),
    }
)

SCRAPE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required("url"): cv.url,
        probatio.Optional("formats"): probatio.All(
            cv.ensure_list,
            [probatio.In(list(SUPPORTED_SCRAPE_FORMATS))],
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
            probatio.Length(min=1, max=20),
            [cv.url],
        ),
        probatio.Optional("query"): cv.string,
        probatio.Optional("chunks_per_source"): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=10)
        ),
    }
)

CATALOG_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Optional("url"): cv.url,
        probatio.Optional("catalog_id"): cv.string,
        probatio.Optional("platform", default="auto"): probatio.In(
            ["auto", "shopify", "woocommerce"]
        ),
        probatio.Optional("collection"): cv.string,
        probatio.Optional("fields", default="lean"): probatio.In(["full", "lean"]),
        probatio.Optional("limit", default=25): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=100)
        ),
        probatio.Optional("offset", default=0): probatio.All(
            probatio.Coerce(int), probatio.Range(min=0, max=100_000)
        ),
        probatio.Optional("available_only"): cv.boolean,
        probatio.Optional("query"): cv.string,
    }
)


def _raise_ha_error(err: Exception) -> None:
    """Translate EdgeFetch client exceptions into Home Assistant exceptions."""
    if isinstance(err, EdgeFetchError) and err.status in {400, 422}:
        raise ServiceValidationError(
            str(err),
            translation_domain=DOMAIN,
            translation_key="invalid_request",
            translation_placeholders={"reason": str(err)},
        ) from err
    if isinstance(err, EdgeFetchRateLimitError):
        raise HomeAssistantError(
            str(err),
            translation_domain=DOMAIN,
            translation_key="rate_limited",
            translation_placeholders={"reason": str(err)},
        ) from err
    if isinstance(err, (EdgeFetchAuthError, EdgeFetchConnectionError, EdgeFetchError)):
        raise HomeAssistantError(
            str(err),
            translation_domain=DOMAIN,
            translation_key="hub_request_failed",
            translation_placeholders={"reason": str(err)},
        ) from err
    raise HomeAssistantError(str(err)) from err


def _format_search_response(res: SearchResult) -> dict[str, Any]:
    """Trim SearchResult to automation-friendly JSON."""
    items: list[dict[str, Any]] = []
    for hit in res.results:
        entry: dict[str, Any] = {
            "title": hit.title,
            "url": hit.url,
            "snippet": hit.snippet[:1_000],
        }
        if hit.published_date:
            entry["published_date"] = hit.published_date
        if hit.score is not None:
            entry["score"] = hit.score
        if hit.markdown:
            entry["markdown"] = hit.markdown[:4_000]
        items.append(entry)

    out: dict[str, Any] = {
        "query": res.query,
        "count": len(items),
        "results": items,
        "cached": res.cached,
    }
    if res.provider:
        out["provider"] = res.provider
    return out


def _format_scrape_response(res: ScrapeResult) -> dict[str, Any]:
    """Trim ScrapeResult and cap Markdown at 20,000 characters."""
    truncated = res.truncated
    next_offset = res.next_offset
    markdown = res.markdown

    if markdown is not None and len(markdown) > ACTION_MARKDOWN_MAX_CHARS:
        markdown = markdown[:ACTION_MARKDOWN_MAX_CHARS]
        truncated = True
        if next_offset is None:
            next_offset = ACTION_MARKDOWN_MAX_CHARS

    out: dict[str, Any] = {
        "url": res.url,
        "final_url": res.final_url,
        "status": res.status,
        "cached": res.cached,
        "rendered": res.rendered,
        "truncated": truncated,
    }
    if res.title:
        out["title"] = res.title
    if res.description:
        out["description"] = res.description
    if res.via:
        out["via"] = res.via
    if res.extractor_id:
        out["extractor_id"] = res.extractor_id
    if markdown is not None:
        out["markdown"] = markdown
    if res.records:
        out["records"] = res.records[:100]
    if res.links:
        out["links"] = res.links[:200]
    if res.json_data is not None:
        out["json"] = res.json_data
    if res.metadata:
        out["metadata"] = res.metadata
    if next_offset is not None:
        out["nextOffset"] = next_offset
    if res.artifact_id:
        out["artifactId"] = res.artifact_id
    return out


def _format_extract_response(res: ExtractResult) -> dict[str, Any]:
    """Trim ExtractResult passages to compact JSON."""
    items: list[dict[str, Any]] = []
    for item in res.results:
        chunks = [
            {
                "ordinal": ch.ordinal,
                "heading": ch.heading,
                "text": ch.text[:4_000],
                "score": ch.score,
            }
            for ch in item.chunks
        ]
        entry: dict[str, Any] = {
            "url": item.url,
            "status": item.status,
            "cached": item.cached,
            "no_relevant_match": item.no_relevant_match,
            "chunks": chunks,
        }
        if item.title:
            entry["title"] = item.title
        if item.extractor_id:
            entry["extractor_id"] = item.extractor_id
        if item.score is not None:
            entry["score"] = item.score
        items.append(entry)

    out: dict[str, Any] = {
        "query": res.query,
        "results": items,
        "failed_results": res.failed_results,
    }
    if res.via:
        out["via"] = res.via
    return out


def _format_catalog_response(res: CatalogResult) -> dict[str, Any]:
    """Trim CatalogResult to bounded JSON."""
    out: dict[str, Any] = {
        "catalog_id": res.catalog_id,
        "status": res.status,
        "platform": res.platform,
        "origin": res.origin,
        "products": res.products,
        "variants": res.variants,
        "has_more": res.has_more,
        "records": res.records[:100],
    }
    if res.diff is not None:
        out["diff"] = res.diff
    return out


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register EdgeFetch data-returning actions."""
    if hass.services.has_service(DOMAIN, SERVICE_SEARCH):
        return

    async def async_handle_search(call: ServiceCall) -> ServiceResponse:
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        max_results: int = int(
            call.data.get("max_results") or entry.options.get(CONF_MAX_RESULTS, DEFAULT_MAX_RESULTS)
        )
        try:
            res = await entry.runtime_data.client.search(
                query=call.data["query"],
                max_results=max_results,
                time_range=call.data.get("time_range"),
                detail=call.data.get("detail", "standard"),
            )
        except Exception as err:
            _raise_ha_error(err)
            raise
        return _format_search_response(res)

    async def async_handle_scrape(call: ServiceCall) -> ServiceResponse:
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        formats: list[str] = list(
            call.data.get("formats") or entry.options.get(CONF_DEFAULT_FORMATS, DEFAULT_FORMATS)
        )
        try:
            res = await entry.runtime_data.client.scrape(
                url=call.data["url"],
                formats=formats,
                json_filter=call.data.get("json_filter"),
                query=call.data.get("query"),
            )
        except Exception as err:
            _raise_ha_error(err)
            raise
        return _format_scrape_response(res)

    async def async_handle_extract(call: ServiceCall) -> ServiceResponse:
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        try:
            res = await entry.runtime_data.client.extract(
                urls=call.data["urls"],
                query=call.data.get("query"),
                chunks_per_source=call.data.get("chunks_per_source"),
            )
        except Exception as err:
            _raise_ha_error(err)
            raise
        return _format_extract_response(res)

    async def async_handle_catalog(call: ServiceCall) -> ServiceResponse:
        entry: EdgeFetchConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        if not call.data.get("url") and not call.data.get("catalog_id"):
            raise ServiceValidationError(
                "Either url or catalog_id is required for edgefetch.catalog",
                translation_domain=DOMAIN,
                translation_key="catalog_missing_target",
            )
        try:
            res = await entry.runtime_data.client.catalog(
                url=call.data.get("url"),
                catalog_id=call.data.get("catalog_id"),
                platform=call.data.get("platform"),
                collection=call.data.get("collection"),
                fields=call.data.get("fields"),
                limit=call.data.get("limit"),
                offset=call.data.get("offset"),
                available_only=call.data.get("available_only"),
                query=call.data.get("query"),
            )
        except Exception as err:
            _raise_ha_error(err)
            raise
        return _format_catalog_response(res)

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
