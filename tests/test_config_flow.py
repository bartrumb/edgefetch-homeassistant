"""Config flow, options, reauth, Hass.io discovery, and subentry flow tests."""

from __future__ import annotations

from unittest.mock import MagicMock

from edgefetch import EdgeFetchAuthError, EdgeFetchConnectionError
from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_USER
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch.const import (
    CONF_DEFAULT_FORMATS,
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_MAX_RESULTS,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_ADAPTER_FIELD,
    SOURCE_RECORD_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)

from .conftest import API_KEY, HUB_URL


async def test_user_flow_success_and_duplicate_abort(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test user config flow validates health + capabilities and sets unique_id."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: f"{HUB_URL}/", CONF_API_KEY: API_KEY},
    )
    await hass.async_block_till_done()

    assert result2["type"] is FlowResultType.CREATE_ENTRY
    assert result2["title"] == "EdgeFetch (hub.example.com)"
    assert result2["data"] == {
        CONF_HUB_URL: HUB_URL,
        CONF_API_KEY: API_KEY,
        CONF_IS_ADDON: False,
    }
    assert result2["result"].unique_id == HUB_URL

    dup = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    dup2 = await hass.config_entries.flow.async_configure(
        dup["flow_id"],
        {CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    assert dup2["type"] is FlowResultType.ABORT
    assert dup2["reason"] == "already_configured"


async def test_user_flow_errors_and_recovery(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test invalid URL, invalid auth, unreachable Hub, and recovery."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    bad_url = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: "ftp://hub.example.com", CONF_API_KEY: API_KEY},
    )
    assert bad_url["type"] is FlowResultType.FORM
    assert bad_url["errors"] == {CONF_HUB_URL: "invalid_url"}

    mock_client.capabilities.side_effect = EdgeFetchAuthError("bad key", status=401)
    bad_auth = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: HUB_URL, CONF_API_KEY: "ef_bad_key"},
    )
    assert bad_auth["type"] is FlowResultType.FORM
    assert bad_auth["errors"] == {"base": "invalid_auth"}

    mock_client.capabilities.side_effect = None
    mock_client.health.side_effect = EdgeFetchConnectionError("unreachable")
    unreachable = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    assert unreachable["type"] is FlowResultType.FORM
    assert unreachable["errors"] == {"base": "cannot_connect"}

    mock_client.health.side_effect = None
    recovered = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY},
    )
    await hass.async_block_till_done()
    assert recovered["type"] is FlowResultType.CREATE_ENTRY


async def test_reauth_flow(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test reauthentication flow updates caller key and reloads entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch (hub.example.com)",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: "ef_old_expired", CONF_IS_ADDON: False},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    mock_client.capabilities.side_effect = EdgeFetchAuthError("still bad", status=401)
    bad = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_API_KEY: "ef_wrong"},
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"] == {"base": "invalid_auth"}

    mock_client.capabilities.side_effect = None
    good = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_API_KEY: "ef_rotated_fresh_key"},
    )
    await hass.async_block_till_done()
    assert good["type"] is FlowResultType.ABORT
    assert good["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == "ef_rotated_fresh_key"


async def test_hassio_discovery_flow(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test Supervisor discovery confirms caller key and sets up local add-on Hub."""
    mock_client.capabilities.return_value = MagicMock(
        ok=True,
        version="v2.8.43",
        public_origin=None,
        adapter_count=491,
    )
    mock_client.openapi_origin.return_value = "http://local-edgefetch:8788"

    discovery = HassioServiceInfo(
        config={"host": "local-edgefetch", "port": 8788},
        name="EdgeFetch Hub Add-on",
        slug="local_edgefetch",
        uuid="disc-uuid-1",
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=discovery,
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"

    done = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_API_KEY: API_KEY},
    )
    await hass.async_block_till_done()
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"] == {
        CONF_HUB_URL: "http://local-edgefetch:8788",
        CONF_API_KEY: API_KEY,
        CONF_IS_ADDON: True,
    }


async def test_options_and_watched_page_subentry_flows(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test OptionsFlowWithReload and WatchedPageSubentryFlow user + reconfigure."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_URL,
        title="EdgeFetch (hub.example.com)",
        data={CONF_HUB_URL: HUB_URL, CONF_API_KEY: API_KEY, CONF_IS_ADDON: False},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    opt_init = await hass.config_entries.options.async_init(entry.entry_id)
    assert opt_init["type"] is FlowResultType.FORM
    opt_done = await hass.config_entries.options.async_configure(
        opt_init["flow_id"],
        {CONF_MAX_RESULTS: 8, CONF_DEFAULT_FORMATS: ["markdown", "records"]},
    )
    await hass.async_block_till_done()
    assert opt_done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_MAX_RESULTS] == 8
    assert entry.options[CONF_DEFAULT_FORMATS] == ["markdown", "records"]

    sub_init = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_WATCHED_PAGE),
        context={"source": SOURCE_USER},
    )
    assert sub_init["type"] is FlowResultType.FORM

    sub_bad = await hass.config_entries.subentries.async_configure(
        sub_init["flow_id"],
        {
            CONF_NAME: "Sensor Price",
            CONF_URL: "not-a-url",
            CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
            CONF_FIELD_PATH: "",
            CONF_SCAN_INTERVAL_MINUTES: 15,
        },
    )
    assert sub_bad["type"] is FlowResultType.FORM
    assert sub_bad["errors"] == {
        CONF_URL: "invalid_url",
        CONF_FIELD_PATH: "invalid_field_path",
    }

    sub_ok = await hass.config_entries.subentries.async_configure(
        sub_init["flow_id"],
        {
            CONF_NAME: "Sensor Price",
            CONF_URL: "https://shop.example.com/products/sensor",
            CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
            CONF_FIELD_PATH: "price",
            CONF_SCAN_INTERVAL_MINUTES: 20,
        },
    )
    await hass.async_block_till_done()
    assert sub_ok["type"] is FlowResultType.CREATE_ENTRY
    assert len(entry.subentries) == 1

    created_sub = next(iter(entry.subentries.values()))
    reconf_init = await entry.start_subentry_reconfigure_flow(hass, created_sub.subentry_id)
    assert reconf_init["type"] is FlowResultType.FORM
    reconf_done = await hass.config_entries.subentries.async_configure(
        reconf_init["flow_id"],
        {
            CONF_NAME: "Sensor Record Price",
            CONF_URL: "https://shop.example.com/products/sensor",
            CONF_SOURCE_TYPE: SOURCE_RECORD_FIELD,
            CONF_FIELD_PATH: "records[0].price",
            CONF_SCAN_INTERVAL_MINUTES: 30,
        },
    )
    await hass.async_block_till_done()
    assert reconf_done["type"] is FlowResultType.ABORT
    assert reconf_done["reason"] == "reconfigure_successful"
