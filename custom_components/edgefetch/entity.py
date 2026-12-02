"""Shared base entities and DeviceInfo builders for the EdgeFetch integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_URL
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EdgeFetchHubCoordinator

if TYPE_CHECKING:
    from . import EdgeFetchConfigEntry


def build_hub_device_info(entry: EdgeFetchConfigEntry) -> DeviceInfo:
    """Return DeviceInfo representing the configured EdgeFetch Hub service."""
    runtime = entry.runtime_data
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="EdgeFetch",
        model="EdgeFetch Hub",
        sw_version=runtime.hub_version,
        configuration_url=runtime.client.hub_url,
        entry_type=DeviceEntryType.SERVICE,
    )


def build_watched_page_device_info(
    entry: EdgeFetchConfigEntry,
    subentry: ConfigSubentry,
) -> DeviceInfo:
    """Return DeviceInfo for an individual watched-page subentry."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_{subentry.subentry_id}")},
        name=subentry.title,
        manufacturer="EdgeFetch",
        model="Watched Page",
        configuration_url=str(subentry.data[CONF_URL]),
        entry_type=DeviceEntryType.SERVICE,
        via_device=(DOMAIN, entry.entry_id),
    )


class EdgeFetchHubEntity(CoordinatorEntity[EdgeFetchHubCoordinator]):
    """Base entity attached to the EdgeFetch Hub service device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        coordinator: EdgeFetchHubCoordinator,
        unique_suffix: str,
    ) -> None:
        """Initialize the EdgeFetch Hub entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{unique_suffix}"
        self._attr_device_info = build_hub_device_info(entry)
