"""Binary sensor platform for EdgeFetch Hub connectivity."""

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

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EdgeFetchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the EdgeFetch Hub connectivity binary sensor."""
    async_add_entities([EdgeFetchHubConnectivitySensor(entry, entry.runtime_data.hub_coordinator)])


class EdgeFetchHubConnectivitySensor(EdgeFetchHubEntity, BinarySensorEntity):
    """Diagnostic connectivity binary sensor for an EdgeFetch Hub."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "hub_connectivity"

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        coordinator: EdgeFetchHubCoordinator,
    ) -> None:
        """Initialize the connectivity binary sensor."""
        super().__init__(entry, coordinator, "hub_connectivity")

    @property
    def is_on(self) -> bool:
        """Return True when `/health` reports `ok: true`."""
        return bool(self.coordinator.data and self.coordinator.data.connected)
