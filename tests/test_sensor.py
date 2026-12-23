"""Tests for EdgeFetch binary_sensor, connected_nodes sensor, and watched_page sensors."""

from __future__ import annotations

from datetime import timedelta
from types import MappingProxyType
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import (
    CONF_API_KEY,
    CONF_NAME,
    CONF_URL,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.edgefetch import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    HealthStatus,
    ScrapeResult,
)
from custom_components.edgefetch.const import (
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DOMAIN,
    HUB_POLL_INTERVAL,
    SOURCE_ADAPTER_FIELD,
    SOURCE_JSON_FILTER,
    SOURCE_RECORD_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)
from custom_components.edgefetch.coordinator import extract_watched_value

from .conftest import TEST_API_KEY, TEST_HUB_ID, TEST_HUB_URL


async def test_hub_connectivity_and_admin_nodes_sensor(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test binary_sensor + connected_nodes sensor creation, attributes, offline, and unload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Hub",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    conn_state = hass.states.get("binary_sensor.edgefetch_hub_hub_connectivity")
    assert conn_state is not None
    assert conn_state.state == STATE_ON

    nodes_state = hass.states.get("sensor.edgefetch_hub_connected_worker_nodes")
    assert nodes_state is not None
    assert nodes_state.state == "2"
    assert nodes_state.attributes["distinct_public_ips"] == 2
    assert nodes_state.attributes["node_ids"] == ["node-alpha", "node-beta"]

    # Simulate hub going unreachable on next poll
    mock_client.health.side_effect = EdgeFetchConnectionError("Offline")
    async_fire_time_changed(hass, dt_util.utcnow() + HUB_POLL_INTERVAL + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert hass.states.get("binary_sensor.edgefetch_hub_hub_connectivity").state == STATE_OFF
    assert hass.states.get("sensor.edgefetch_hub_connected_worker_nodes").state == STATE_UNAVAILABLE

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_non_admin_key_omits_connected_nodes_sensor(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify `connected_nodes` sensor is NOT created when key lacks `admin-read`."""
    mock_client.agents.side_effect = EdgeFetchAuthError(
        "Insufficient scope",
        status=403,
        code="insufficient_scope",
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch FetchOnly",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("binary_sensor.edgefetch_fetchonly_hub_connectivity") is not None
    assert hass.states.get("sensor.edgefetch_fetchonly_connected_worker_nodes") is None


async def test_setup_entry_auth_failed_and_not_ready(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify `async_setup_entry` raises `ConfigEntryAuthFailed` and `ConfigEntryNotReady`."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Hub",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)

    mock_client.capabilities.side_effect = EdgeFetchAuthError("Revoked", status=401)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR

    mock_client.capabilities.side_effect = None
    mock_client.health.return_value = HealthStatus(ok=False)
    entry2 = MockConfigEntry(
        domain=DOMAIN,
        unique_id="hub-2",
        title="EdgeFetch Hub 2",
        data={
            CONF_HUB_URL: "https://hub2.example.com",
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry2.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry2.entry_id)
    assert entry2.state is ConfigEntryState.SETUP_RETRY

    # Connection error on setup -> SETUP_RETRY, and transient agents error during setup
    mock_client.health.side_effect = EdgeFetchConnectionError("Down")
    entry3 = MockConfigEntry(
        domain=DOMAIN,
        unique_id="hub-3",
        title="EdgeFetch Hub 3",
        data={
            CONF_HUB_URL: "https://hub3.example.com",
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry3.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry3.entry_id)
    assert entry3.state is ConfigEntryState.SETUP_RETRY

    mock_client.health.side_effect = None
    mock_client.health.return_value = HealthStatus(ok=True, hub_id="hub-4")
    mock_client.agents.side_effect = EdgeFetchConnectionError("Agents transient")
    entry4 = MockConfigEntry(
        domain=DOMAIN,
        unique_id="hub-4",
        title="EdgeFetch Hub 4",
        data={
            CONF_HUB_URL: "https://hub4.example.com",
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry4.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry4.entry_id)
    await hass.async_block_till_done()


async def test_watched_page_sensors_currency_unit_and_string(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test watched-page sensors across adapter_field, record_field (monetary), and json_filter."""
    sub_price = ConfigSubentry(
        data=MappingProxyType(
            {
                CONF_NAME: "Adapter Price",
                CONF_URL: "https://rubygems.org/gems/rails",
                CONF_SOURCE_TYPE: SOURCE_RECORD_FIELD,
                CONF_FIELD_PATH: "records[0].price",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="Adapter Price",
        unique_id="u1",
    )
    sub_version = ConfigSubentry(
        data=MappingProxyType(
            {
                CONF_NAME: "Rails Version",
                CONF_URL: "https://rubygems.org/gems/rails",
                CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
                CONF_FIELD_PATH: "version",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="Rails Version",
        unique_id="u2",
    )
    sub_json = ConfigSubentry(
        data=MappingProxyType(
            {
                CONF_NAME: "JSON Downloads",
                CONF_URL: "https://rubygems.org/gems/rails",
                CONF_SOURCE_TYPE: SOURCE_JSON_FILTER,
                CONF_FIELD_PATH: "$.downloads",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="JSON Downloads",
        unique_id="u3",
    )

    mock_client.scrape.side_effect = [
        ScrapeResult(
            ok=True,
            url="https://rubygems.org/gems/rails",
            final_url="https://rubygems.org/gems/rails",
            status=200,
            via="hub-direct",
            extractor_id="rubygems",
            records=[{"price": "$19.99"}],
        ),
        ScrapeResult(
            ok=True,
            url="https://rubygems.org/gems/rails",
            final_url="https://rubygems.org/gems/rails",
            status=200,
            via="hub-direct",
            extractor_id="rubygems",
            metadata={"version": "v8.1.0-rc1"},
        ),
        ScrapeResult(
            ok=True,
            url="https://rubygems.org/gems/rails",
            final_url="https://rubygems.org/gems/rails",
            status=200,
            via="worker-node",
            json_data=None,
            markdown="42.5 °C",
        ),
    ]

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Hub",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
        subentries_data=[
            {
                "data": dict(sub_price.data),
                "subentry_type": sub_price.subentry_type,
                "title": sub_price.title,
                "unique_id": sub_price.unique_id,
            },
            {
                "data": dict(sub_version.data),
                "subentry_type": sub_version.subentry_type,
                "title": sub_version.title,
                "unique_id": sub_version.unique_id,
            },
            {
                "data": dict(sub_json.data),
                "subentry_type": sub_json.subentry_type,
                "title": sub_json.title,
                "unique_id": sub_json.unique_id,
            },
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price_st = hass.states.get("sensor.adapter_price")
    assert price_st is not None
    assert price_st.state == "19.99"
    assert price_st.attributes["unit_of_measurement"] == "USD"
    assert price_st.attributes["device_class"] == "monetary"
    assert price_st.attributes["url"] == "https://rubygems.org/gems/rails"
    assert price_st.attributes["via"] == "hub-direct"
    assert price_st.attributes["extractor_id"] == "rubygems"
    assert "fetched_at" in price_st.attributes

    ver_st = hass.states.get("sensor.rails_version")
    assert ver_st is not None
    assert ver_st.state == "v8.1.0-rc1"

    json_st = hass.states.get("sensor.json_downloads")
    assert json_st is not None
    assert json_st.state == "42.5"
    assert json_st.attributes["unit_of_measurement"] == "°C"
    assert json_st.attributes["state_class"] == "measurement"

    # Verify Hub entities remain intact alongside subentry devices
    assert hass.states.get("binary_sensor.edgefetch_hub_hub_connectivity") is not None
    assert hass.states.get("sensor.edgefetch_hub_connected_worker_nodes") is not None


def test_extract_watched_value_edge_cases() -> None:
    """Unit-test scalar coercion for units, currencies, booleans, dicts, and nested paths."""
    res = ScrapeResult(
        ok=True,
        url="https://example.com",
        final_url="https://example.com",
        status=200,
        records=[
            {
                "currency": "eur",
                "fields": {"nested": [10, 25.5], "flag": True, "obj": {"a": 1}},
                "trailing": "99 GBP",
            }
        ],
    )
    assert extract_watched_value(res, SOURCE_RECORD_FIELD, "records[0].nested[1]") == (
        25.5,
        "EUR",
        "EUR",
        True,
    )
    assert extract_watched_value(res, SOURCE_RECORD_FIELD, "records[0].flag") == (
        "true",
        None,
        None,
        False,
    )
    assert extract_watched_value(res, SOURCE_RECORD_FIELD, "records[0].obj") == (
        '{"a": 1}',
        None,
        None,
        False,
    )
    assert extract_watched_value(res, SOURCE_RECORD_FIELD, "records[0].trailing") == (
        99,
        "GBP",
        "GBP",
        True,
    )

    # Also test plain number, float, empty string, None, list index, json_filter JSON-in-markdown,
    # and adapter_field fallback across records / json_data / raw
    res_meta = ScrapeResult(
        ok=True,
        url="https://example.com",
        final_url="https://example.com",
        status=200,
        metadata={"currency": "USD"},
        json_data={"stats": {"count": "1,250"}},
        markdown='{"filtered_val": 77.0}',
        raw={"filtered": 88, "extra": ""},
    )
    assert extract_watched_value(res_meta, SOURCE_ADAPTER_FIELD, "stats.count") == (
        1250,
        "USD",
        "USD",
        True,
    )
    assert extract_watched_value(res_meta, SOURCE_ADAPTER_FIELD, "extra") == (
        None,
        None,
        None,
        False,
    )
    assert extract_watched_value(res_meta, SOURCE_ADAPTER_FIELD, "missing.path") == (
        None,
        None,
        None,
        False,
    )
    res_raw_filtered = ScrapeResult(
        ok=True,
        url="https://example.com",
        final_url="https://example.com",
        status=200,
        metadata={"currency": "USD"},
        raw={"filtered": 88},
    )
    assert extract_watched_value(res_raw_filtered, SOURCE_JSON_FILTER, "$.filtered") == (
        88,
        "USD",
        "USD",
        True,
    )
    res_md_json = ScrapeResult(
        ok=True,
        url="https://example.com",
        final_url="https://example.com",
        status=200,
        markdown="19.5",
    )
    assert extract_watched_value(res_md_json, SOURCE_JSON_FILTER, "$.v") == (
        19.5,
        None,
        None,
        True,
    )


async def test_coordinator_error_branches_and_utc_rollover(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Cover coordinator auth/transient errors, watched-page failures, and UTC day rollover."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch Rollover",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
        options={"daily_call_cap": 1},
        subentries_data=[
            {
                "data": {
                    CONF_NAME: "Watched Failure Test",
                    CONF_URL: "https://rubygems.org/gems/rails",
                    CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
                    CONF_FIELD_PATH: "downloads",
                    CONF_SCAN_INTERVAL_MINUTES: 15,
                },
                "subentry_type": SUBENTRY_TYPE_WATCHED_PAGE,
                "title": "Watched Failure Test",
                "unique_id": "sub-err-1",
            }
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Initial watched-page refresh used 1/1 daily calls; next refresh hits cap -> unavailable
    w_coord = next(iter(entry.runtime_data.watched_coordinators.values()))
    await w_coord.async_refresh()
    assert w_coord.last_update_success is False

    # Advance clock to next UTC day -> resets counter and allows refresh, then test scrape error
    future = dt_util.utcnow() + timedelta(days=2)
    async_fire_time_changed(hass, future)
    await hass.async_block_till_done()

    from unittest.mock import patch

    with patch("custom_components.edgefetch.coordinator.dt_util.utcnow", return_value=future):
        assert entry.runtime_data.call_tracker.calls_today == 0
        mock_client.scrape.side_effect = EdgeFetchConnectionError("Timeout")
        await w_coord.async_refresh()
        assert w_coord.last_update_success is False

    # Test hub coordinator /agents transient failure and 403 downgrade
    hub_coord = entry.runtime_data.hub_coordinator
    mock_client.agents.side_effect = EdgeFetchConnectionError("Transient")
    await hub_coord.async_refresh()
    assert hub_coord.data.connected is True

    mock_client.agents.side_effect = EdgeFetchAuthError("Scope removed", status=403)
    await hub_coord.async_refresh()
    assert hub_coord.has_admin_read is False

    mock_client.health.return_value = HealthStatus(ok=False, version="2.9.0")
    await hub_coord.async_refresh()
    assert hub_coord.data.connected is False
