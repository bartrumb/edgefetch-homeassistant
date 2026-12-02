"""Tests for Hub connectivity binary sensor, fleet sensor, and watched-page sensors."""

from __future__ import annotations

from types import MappingProxyType
from unittest.mock import MagicMock

from edgefetch import EdgeFetchAuthError, EdgeFetchConnectionError, ScrapeResult
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch.const import (
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_ADAPTER_FIELD,
    SOURCE_JSON_FILTER,
    SOURCE_RECORD_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)

from .conftest import API_KEY, HUB_URL


async def test_hub_sensors_with_and_without_admin_read(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify connected-nodes sensor is created only when key has `admin-read`."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    conn_entity_id = ent_reg.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_hub_connectivity"
    )
    nodes_entity_id = ent_reg.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_connected_nodes"
    )
    assert conn_entity_id is not None
    assert nodes_entity_id is not None

    conn_state = hass.states.get(conn_entity_id)
    nodes_state = hass.states.get(nodes_entity_id)
    assert conn_state is not None and conn_state.state == STATE_ON
    assert nodes_state is not None and nodes_state.state == "2"
    assert nodes_state.attributes["distinct_public_ips"] == 2
    assert nodes_state.attributes["node_ids"] == ["site-arm64", "site-x86"]

    mock_client.health.side_effect = EdgeFetchConnectionError("offline")
    await entry.runtime_data.hub_coordinator.async_refresh()
    await hass.async_block_till_done()
    conn_state_after = hass.states.get(conn_entity_id)
    assert conn_state_after is not None and conn_state_after.state == STATE_OFF

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED

    # Fetch-only key: `agents()` raises 403 insufficient_scope -> no connected_nodes sensor
    mock_client.health.side_effect = None
    mock_client.agents.side_effect = EdgeFetchAuthError(
        "insufficient_scope", status=403, code="insufficient_scope"
    )
    entry_fetch_only = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://fetch-only.example.com",
        title="EdgeFetch Fetch Only",
        data={
            CONF_HUB_URL: "https://fetch-only.example.com",
            CONF_API_KEY: "ef_fetch_only_key",
        },
    )
    entry_fetch_only.add_to_hass(hass)
    await hass.config_entries.async_setup(entry_fetch_only.entry_id)
    await hass.async_block_till_done()

    assert (
        ent_reg.async_get_entity_id(
            "sensor", DOMAIN, f"{entry_fetch_only.entry_id}_connected_nodes"
        )
        is None
    )


async def test_watched_page_sensors_parse_currency_units_and_attributes(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify watched-page subentries map adapter fields, records, and jsonFilter."""
    sub_price = ConfigSubentry(
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="Kettle Price",
        unique_id="https://shop.example.com/kettle|adapter_field|price",
        data=MappingProxyType(
            {
                CONF_NAME: "Kettle Price",
                CONF_URL: "https://shop.example.com/kettle",
                CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
                CONF_FIELD_PATH: "price",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
    )
    sub_rec = ConfigSubentry(
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="First Record Color",
        unique_id="https://shop.example.com/kettle|record_field|records[0].color",
        data=MappingProxyType(
            {
                CONF_NAME: "First Record Color",
                CONF_URL: "https://shop.example.com/kettle",
                CONF_SOURCE_TYPE: SOURCE_RECORD_FIELD,
                CONF_FIELD_PATH: "records[0].color",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
    )
    sub_json = ConfigSubentry(
        subentry_type=SUBENTRY_TYPE_WATCHED_PAGE,
        title="Outdoor Temp",
        unique_id="https://api.example.com/weather|json_filter|.temp",
        data=MappingProxyType(
            {
                CONF_NAME: "Outdoor Temp",
                CONF_URL: "https://api.example.com/weather",
                CONF_SOURCE_TYPE: SOURCE_JSON_FILTER,
                CONF_FIELD_PATH: ".temp",
                CONF_SCAN_INTERVAL_MINUTES: 15,
            }
        ),
    )

    async def _fake_scrape(
        url: str,
        formats: list[str] | None = None,
        json_filter: str | None = None,
        **_: object,
    ) -> ScrapeResult:
        if json_filter == ".temp":
            return ScrapeResult(
                ok=True,
                url=url,
                final_url=url,
                status=200,
                via="hub-direct",
                markdown='"21.5 °C"',
            )
        return ScrapeResult(
            ok=True,
            url=url,
            final_url=url,
            status=200,
            via="agent:site-arm64",
            extractor_id="shopify-product",
            metadata={"price": "$129.50", "currency": "USD"},
            records=[{"title": "Kettle", "fields": {"color": "Matte Black"}}],
        )

    mock_client.scrape.side_effect = _fake_scrape

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
        subentries_data=[
            {
                "data": dict(sub_price.data),
                "subentry_id": sub_price.subentry_id,
                "subentry_type": sub_price.subentry_type,
                "title": sub_price.title,
                "unique_id": sub_price.unique_id,
            },
            {
                "data": dict(sub_rec.data),
                "subentry_id": sub_rec.subentry_id,
                "subentry_type": sub_rec.subentry_type,
                "title": sub_rec.title,
                "unique_id": sub_rec.unique_id,
            },
            {
                "data": dict(sub_json.data),
                "subentry_id": sub_json.subentry_id,
                "subentry_type": sub_json.subentry_type,
                "title": sub_json.title,
                "unique_id": sub_json.unique_id,
            },
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    price_eid = ent_reg.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{sub_price.subentry_id}_value"
    )
    rec_eid = ent_reg.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{sub_rec.subentry_id}_value"
    )
    json_eid = ent_reg.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{sub_json.subentry_id}_value"
    )
    assert price_eid is not None
    assert rec_eid is not None
    assert json_eid is not None

    price_state = hass.states.get(price_eid)
    assert price_state is not None
    assert price_state.state == "129.5"
    assert price_state.attributes["unit_of_measurement"] == "USD"
    assert price_state.attributes["device_class"] == "monetary"
    assert price_state.attributes["url"] == "https://shop.example.com/kettle"
    assert price_state.attributes["via"] == "agent:site-arm64"
    assert "fetched_at" in price_state.attributes

    rec_state = hass.states.get(rec_eid)
    assert rec_state is not None
    assert rec_state.state == "Matte Black"

    json_state = hass.states.get(json_eid)
    assert json_state is not None
    assert json_state.state == "21.5"
    assert json_state.attributes["unit_of_measurement"] == "°C"
    assert json_state.attributes["state_class"] == "measurement"


async def test_setup_entry_auth_and_connection_failures(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Verify ConfigEntryAuthFailed and ConfigEntryNotReady during setup."""
    mock_client.capabilities.side_effect = EdgeFetchAuthError("expired", status=401)
    auth_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://auth-fail.example.com",
        title="Auth Fail",
        data={CONF_HUB_URL: "https://auth-fail.example.com", CONF_API_KEY: API_KEY},
    )
    auth_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(auth_entry.entry_id)
    await hass.async_block_till_done()
    assert auth_entry.state is ConfigEntryState.SETUP_ERROR

    mock_client.capabilities.side_effect = None
    mock_client.health.side_effect = EdgeFetchConnectionError("down")
    conn_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://conn-fail.example.com",
        title="Conn Fail",
        data={CONF_HUB_URL: "https://conn-fail.example.com", CONF_API_KEY: API_KEY},
    )
    conn_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(conn_entry.entry_id)
    await hass.async_block_till_done()
    assert conn_entry.state is ConfigEntryState.SETUP_RETRY
