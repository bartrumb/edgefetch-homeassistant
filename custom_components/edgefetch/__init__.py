"""The EdgeFetch integration for Home Assistant."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
    llm as ha_llm,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.typing import ConfigType

from .client import EdgeFetchClient
from .const import (
    CONF_HUB_URL,
    DOMAIN,
    PLATFORMS,
    SUBENTRY_TYPE_WATCHED_PAGE,
)
from .coordinator import (
    DailyCallBudgetTracker,
    EdgeFetchHubCoordinator,
    EdgeFetchWatchedPageCoordinator,
    daily_cap_issue_id,
)
from .exceptions import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
)
from .llm import EdgeFetchLLMAPI
from .models import (
    AgentNodeInfo,
    AgentsStatus,
    CapabilitiesStatus,
    CatalogFields,
    CatalogPlatform,
    CatalogResult,
    ExtractChunk,
    ExtractItem,
    ExtractResult,
    HealthStatus,
    InteractAction,
    InteractActionType,
    InteractResult,
    JsonFormatSpec,
    RenderMode,
    ScrapeFormat,
    ScrapeResult,
    SearchDetail,
    SearchHit,
    SearchMode,
    SearchResult,
    SearchTimeRange,
    VisibilityMode,
)
from .services import async_setup_services

__all__ = [
    "CONFIG_SCHEMA",
    "AgentNodeInfo",
    "AgentsStatus",
    "CapabilitiesStatus",
    "CatalogFields",
    "CatalogPlatform",
    "CatalogResult",
    "EdgeFetchAuthError",
    "EdgeFetchClient",
    "EdgeFetchConfigEntry",
    "EdgeFetchConnectionError",
    "EdgeFetchError",
    "EdgeFetchRateLimitError",
    "EdgeFetchRuntimeData",
    "ExtractChunk",
    "ExtractItem",
    "ExtractResult",
    "HealthStatus",
    "InteractAction",
    "InteractActionType",
    "InteractResult",
    "JsonFormatSpec",
    "RenderMode",
    "ScrapeFormat",
    "ScrapeResult",
    "SearchDetail",
    "SearchHit",
    "SearchMode",
    "SearchResult",
    "SearchTimeRange",
    "VisibilityMode",
    "async_remove_entry",
    "async_setup",
    "async_setup_entry",
    "async_unload_entry",
]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass(slots=True)
class EdgeFetchRuntimeData:
    """Runtime data stored on an EdgeFetchConfigEntry."""

    client: EdgeFetchClient
    hub_coordinator: EdgeFetchHubCoordinator
    call_tracker: DailyCallBudgetTracker
    watched_coordinators: dict[str, EdgeFetchWatchedPageCoordinator] = field(default_factory=dict)
    has_admin_read: bool = False
    hub_version: str | None = None
    adapter_count: int | None = None


type EdgeFetchConfigEntry = ConfigEntry[EdgeFetchRuntimeData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the EdgeFetch domain and register actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EdgeFetchConfigEntry) -> bool:
    """Set up EdgeFetch from a config entry."""
    session = async_get_clientsession(hass)
    client = EdgeFetchClient(
        hub_url=entry.data[CONF_HUB_URL],
        api_key=entry.data[CONF_API_KEY],
        session=session,
    )

    try:
        health = await client.health()
        caps = await client.capabilities()
    except EdgeFetchAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="invalid_auth",
        ) from err
    except (EdgeFetchConnectionError, EdgeFetchError) as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"hub_url": client.hub_url},
        ) from err

    if not health.ok:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"hub_url": client.hub_url},
        )

    has_admin_read = False
    try:
        await client.agents()
        has_admin_read = True
    except EdgeFetchAuthError:
        has_admin_read = False
    except (EdgeFetchConnectionError, EdgeFetchError) as err:
        _LOGGER.debug("Skipping admin-read node sensor probe due to error: %s", err)

    call_tracker = DailyCallBudgetTracker(hass, entry)
    await call_tracker.async_load()

    hub_coordinator = EdgeFetchHubCoordinator(
        hass,
        entry,
        client,
        has_admin_read=has_admin_read,
    )
    await hub_coordinator.async_config_entry_first_refresh()

    watched_coordinators: dict[str, EdgeFetchWatchedPageCoordinator] = {}
    for subentry in entry.get_subentries_of_type(SUBENTRY_TYPE_WATCHED_PAGE):
        watched_coord = EdgeFetchWatchedPageCoordinator(
            hass,
            entry,
            subentry,
            client,
            call_tracker,
        )
        await watched_coord.async_refresh()
        watched_coordinators[subentry.subentry_id] = watched_coord

    entry.runtime_data = EdgeFetchRuntimeData(
        client=client,
        hub_coordinator=hub_coordinator,
        call_tracker=call_tracker,
        watched_coordinators=watched_coordinators,
        has_admin_read=has_admin_read,
        hub_version=caps.version or health.version,
        adapter_count=caps.adapter_count,
    )

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="EdgeFetch",
        model="EdgeFetch Hub",
        sw_version=entry.runtime_data.hub_version,
        configuration_url=client.hub_url,
        entry_type=DeviceEntryType.SERVICE,
    )

    entry.async_on_unload(
        ha_llm.async_register_api(
            hass,
            EdgeFetchLLMAPI(
                hass=hass,
                id=f"{DOMAIN}-{entry.entry_id}",
                name=entry.title,
                entry=entry,
            ),
        )
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EdgeFetchConfigEntry) -> bool:
    """Unload an EdgeFetch config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up daily call tracking state and any Repairs issue on entry removal."""
    ir.async_delete_issue(hass, DOMAIN, daily_cap_issue_id(entry.entry_id))
    usage_store = hass.data.get(f"{DOMAIN}_daily_usage")
    if isinstance(usage_store, dict):
        usage_store.pop(entry.entry_id, None)
