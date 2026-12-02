"""Sensors for EdgeFetch worker fleet count and watched pages."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_URL, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EdgeFetchConfigEntry
from .const import DOMAIN, SUBENTRY_TYPE_WATCHED_PAGE
from .coordinator import EdgeFetchHubCoordinator, EdgeFetchWatchedPageCoordinator
from .entity import EdgeFetchHubEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EdgeFetchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up EdgeFetch Hub node sensor (if admin-read) and watched-page sensors."""
    runtime = entry.runtime_data
    if runtime.has_admin_read:
        async_add_entities([EdgeFetchConnectedNodesSensor(entry, runtime.hub_coordinator)])

    for subentry in entry.get_subentries_of_type(SUBENTRY_TYPE_WATCHED_PAGE):
        watched_coord = runtime.watched_coordinators.get(subentry.subentry_id)
        if watched_coord is None:
            continue
        async_add_entities(
            [EdgeFetchWatchedPageSensor(entry, subentry, watched_coord)],
            config_subentry_id=subentry.subentry_id,
        )


class EdgeFetchConnectedNodesSensor(EdgeFetchHubEntity, SensorEntity):
    """Sensor reporting connected EdgeFetch worker nodes (admin-read keys only)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "connected_nodes"

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        coordinator: EdgeFetchHubCoordinator,
    ) -> None:
        """Initialize the connected-nodes sensor."""
        super().__init__(entry, coordinator, "connected_nodes")

    @property
    def native_value(self) -> int | None:
        """Return the number of connected worker nodes."""
        return self.coordinator.data.connected_nodes

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return fleet public-IP diversity and site IDs."""
        return {
            "distinct_public_ips": self.coordinator.data.distinct_public_ips,
            "node_ids": self.coordinator.data.node_ids,
        }


class EdgeFetchWatchedPageSensor(CoordinatorEntity[EdgeFetchWatchedPageCoordinator], SensorEntity):
    """Sensor tracking one structured field from a watched URL via EdgeFetch."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "watched_page"

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        subentry: ConfigSubentry,
        coordinator: EdgeFetchWatchedPageCoordinator,
    ) -> None:
        """Initialize the watched-page sensor."""
        super().__init__(coordinator)
        self._subentry = subentry
        self._attr_unique_id = f"{entry.entry_id}_{subentry.subentry_id}_value"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="EdgeFetch",
            model="Watched Web Page",
            configuration_url=str(subentry.data[CONF_URL]),
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | int | str | None:
        """Return the parsed numeric or string value."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the parsed unit or ISO currency code."""
        if self.coordinator.data is None or not self.coordinator.data.is_numeric:
            return None
        return self.coordinator.data.unit

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Return MONETARY when a currency code was detected."""
        if (
            self.coordinator.data is not None
            and self.coordinator.data.is_numeric
            and self.coordinator.data.currency is not None
        ):
            return SensorDeviceClass.MONETARY
        return None

    @property
    def state_class(self) -> SensorStateClass | None:
        """Return MEASUREMENT for non-monetary numeric values."""
        if (
            self.coordinator.data is not None
            and self.coordinator.data.is_numeric
            and self.coordinator.data.currency is None
        ):
            return SensorStateClass.MEASUREMENT
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return `url`, `fetched_at`, and `via` (plus `extractor_id` when matched)."""
        if self.coordinator.data is None:
            return {"url": str(self._subentry.data[CONF_URL])}
        attrs: dict[str, Any] = {
            "url": self.coordinator.data.url,
            "fetched_at": self.coordinator.data.fetched_at.isoformat(),
            "via": self.coordinator.data.via,
        }
        if self.coordinator.data.extractor_id:
            attrs["extractor_id"] = self.coordinator.data.extractor_id
        if self.coordinator.data.currency:
            attrs["currency"] = self.coordinator.data.currency
        return attrs
