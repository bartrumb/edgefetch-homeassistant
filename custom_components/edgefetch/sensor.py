"""Sensor platform for EdgeFetch connected nodes and watched pages."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EdgeFetchConfigEntry
from .const import SUBENTRY_TYPE_WATCHED_PAGE
from .coordinator import (
    EdgeFetchHubCoordinator,
    EdgeFetchWatchedPageCoordinator,
    WatchedPageSnapshot,
)
from .entity import EdgeFetchHubEntity, build_watched_page_device_info

PARALLEL_UPDATES = 0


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
        coordinator = runtime.watched_coordinators.get(subentry.subentry_id)
        if coordinator is None:
            continue
        async_add_entities(
            [EdgeFetchWatchedPageSensor(entry, subentry, coordinator)],
            config_subentry_id=subentry.subentry_id,
        )


class EdgeFetchConnectedNodesSensor(EdgeFetchHubEntity, SensorEntity):
    """Diagnostic sensor reporting connected EdgeFetch worker nodes."""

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
    def available(self) -> bool:
        """Mark unavailable when the Hub itself is unreachable."""
        return bool(
            super().available
            and self.coordinator.data is not None
            and self.coordinator.data.connected
        )

    @property
    def native_value(self) -> int | None:
        """Return the count of connected worker nodes."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.connected_nodes

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose fleet IP diversity and connected site IDs."""
        if self.coordinator.data is None:
            return {}
        return {
            "distinct_public_ips": self.coordinator.data.distinct_public_ips,
            "node_ids": list(self.coordinator.data.node_ids),
        }


class EdgeFetchWatchedPageSensor(
    CoordinatorEntity[EdgeFetchWatchedPageCoordinator],
    SensorEntity,
):
    """Sensor tracking a structured field from an EdgeFetch watched page."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self,
        entry: EdgeFetchConfigEntry,
        subentry: ConfigSubentry,
        coordinator: EdgeFetchWatchedPageCoordinator,
    ) -> None:
        """Initialize the watched-page sensor."""
        super().__init__(coordinator)
        self._subentry = subentry
        self._attr_unique_id = f"{entry.entry_id}_{subentry.subentry_id}"
        self._attr_device_info = build_watched_page_device_info(entry, subentry)

    @property
    def _snapshot(self) -> WatchedPageSnapshot | None:
        return self.coordinator.data

    @property
    def native_value(self) -> float | int | str | None:
        """Return the latest extracted scalar value."""
        if self._snapshot is None:
            return None
        return self._snapshot.value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit or ISO currency code for numeric values."""
        snap = self._snapshot
        if snap is None or not snap.is_numeric:
            return None
        return snap.currency or snap.unit

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Use MONETARY device class when an ISO currency is detected."""
        snap = self._snapshot
        if snap is not None and snap.is_numeric and snap.currency:
            return SensorDeviceClass.MONETARY
        return None

    @property
    def state_class(self) -> SensorStateClass | None:
        """Expose MEASUREMENT state class for non-monetary numeric values."""
        snap = self._snapshot
        if snap is None or not snap.is_numeric:
            return None
        if snap.currency:
            return None
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return provenance metadata (`url`, `fetched_at`, `via`, `extractor_id`)."""
        snap = self._snapshot
        if snap is None:
            return {"url": self.coordinator.target_url}
        attrs: dict[str, Any] = {
            "url": snap.url,
            "fetched_at": snap.fetched_at.isoformat(),
            "via": snap.via,
        }
        if snap.extractor_id is not None:
            attrs["extractor_id"] = snap.extractor_id
        return attrs
