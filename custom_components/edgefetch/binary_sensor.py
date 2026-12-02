"""Connectivity binary sensor for the EdgeFetch Hub."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EdgeFetchConfigEntry
from .coordinator import EdgeFetchHubCoordinator
from .entity import EdgeFetchHubEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EdgeFetchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the EdgeFetch Hub connectivity binary sensor."""
    async_add_entities([EdgeFetchHubConnectivitySensor(entry, entry.runtime_data.hub_coordinator)])


class EdgeFetchHubConnectivitySensor(EdgeFetchHubEntity, BinarySensorEntity):
    """Binary sensor reporting whether the EdgeFetch Hub is reachable."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "hub_connectivity"

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        coordinator: EdgeFetchHubCoordinator,
    ) -> None:
        """Initialize the Hub connectivity binary sensor."""
        super().__init__(entry, coordinator, "hub_connectivity")

    @property
    def is_on(self) -> bool:
        """Return True when `GET /health` reports `ok: true`."""
        return self.coordinator.data.connected
