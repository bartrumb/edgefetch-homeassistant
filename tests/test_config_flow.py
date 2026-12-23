"""Tests for EdgeFetch config flow, options flow, reauth, hassio, and subentries."""

from __future__ import annotations

from unittest.mock import MagicMock

from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_USER
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.edgefetch import (
    CapabilitiesStatus,
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
    HealthStatus,
)
from custom_components.edgefetch.const import (
    CONF_DAILY_CALL_CAP,
    CONF_DEFAULT_FORMATS,
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_MAX_RESULTS,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SEARCH_BUDGET_USD,
    CONF_SOURCE_TYPE,
    DOMAIN,
    SOURCE_ADAPTER_FIELD,
    SOURCE_RECORD_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
)

from .conftest import TEST_API_KEY, TEST_HUB_ID, TEST_HUB_URL


async def test_user_flow_success(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test standard user config flow sets unique_id and creates entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_HUB_URL: f"{TEST_HUB_URL}/",
            CONF_API_KEY: f"  {TEST_API_KEY}  ",
        },
    )
    await hass.async_block_till_done()

    assert result2["type"] is FlowResultType.CREATE_ENTRY
    assert result2["title"] == "EdgeFetch (hub.example.com)"
    assert result2["data"] == {
        CONF_HUB_URL: TEST_HUB_URL,
        CONF_API_KEY: TEST_API_KEY,
        CONF_IS_ADDON: False,
    }
    assert result2["result"].unique_id == TEST_HUB_ID


async def test_user_flow_unique_id_fallbacks_and_duplicate(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test unique_id fallback via openapi_origin and duplicate detection."""
    mock_client.health.return_value = HealthStatus(ok=True, version="2.9.0", hub_id=None)
    mock_client.capabilities.return_value = CapabilitiesStatus(
        ok=True,
        version="2.9.0",
        public_origin=None,
    )
    mock_client.openapi_origin.return_value = "https://canonical.example.com"

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "https://canonical.example.com"

    dup = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    assert dup["type"] is FlowResultType.ABORT
    assert dup["reason"] == "already_configured"


async def test_user_flow_errors_and_recovery(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test invalid URL, blank key, auth error, connection error, unhealthy, and recovery."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )

    # 1. Invalid URL
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: "ftp://bad.example.com", CONF_API_KEY: TEST_API_KEY},
    )
    assert res["type"] is FlowResultType.FORM
    assert res["errors"] == {CONF_HUB_URL: "invalid_url"}

    # 2. Blank API key
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: "   "},
    )
    assert res["type"] is FlowResultType.FORM
    assert res["errors"] == {CONF_API_KEY: "invalid_auth"}

    # 3. Auth failure
    mock_client.capabilities.side_effect = EdgeFetchAuthError("Unauthorized")
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: "ef_bad_key"},
    )
    assert res["type"] is FlowResultType.FORM
    assert res["errors"] == {"base": "invalid_auth"}
    mock_client.capabilities.side_effect = None

    # 4. Connection failure
    mock_client.health.side_effect = EdgeFetchConnectionError("Timeout")
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    assert res["type"] is FlowResultType.FORM
    assert res["errors"] == {"base": "cannot_connect"}
    mock_client.health.side_effect = None

    # 5. Unhealthy hub (`ok=False`)
    mock_client.health.return_value = HealthStatus(ok=False)
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    assert res["type"] is FlowResultType.FORM
    assert res["errors"] == {"base": "cannot_connect"}

    # 6. Generic EdgeFetchError & unexpected RuntimeError
    mock_client.health.side_effect = EdgeFetchError("503", status=503)
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    assert res["errors"] == {"base": "cannot_connect"}

    mock_client.health.side_effect = RuntimeError("boom")
    res = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    assert res["errors"] == {"base": "unknown"}

    # 7. Recovery -> create entry
    mock_client.health.side_effect = None
    mock_client.health.return_value = HealthStatus(
        ok=True,
        version="2.9.0",
        hub_id=TEST_HUB_ID,
    )
    res_ok = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HUB_URL: TEST_HUB_URL, CONF_API_KEY: TEST_API_KEY},
    )
    await hass.async_block_till_done()
    assert res_ok["type"] is FlowResultType.CREATE_ENTRY


async def test_options_flow_and_reload(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test EdgeFetchOptionsFlow updates options and reloads entry cleanly."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    opt_init = await hass.config_entries.options.async_init(entry.entry_id)
    assert opt_init["type"] is FlowResultType.FORM
    assert opt_init["step_id"] == "init"

    # Empty formats rejected
    opt_bad = await hass.config_entries.options.async_configure(
        opt_init["flow_id"],
        {
            CONF_MAX_RESULTS: 8,
            CONF_DEFAULT_FORMATS: [],
            CONF_DAILY_CALL_CAP: 250,
            CONF_SEARCH_BUDGET_USD: 0.02,
        },
    )
    assert opt_bad["type"] is FlowResultType.FORM
    assert opt_bad["errors"] == {CONF_DEFAULT_FORMATS: "empty_formats"}

    # Valid options saved + entry reloaded without ValueError
    opt_ok = await hass.config_entries.options.async_configure(
        opt_init["flow_id"],
        {
            CONF_MAX_RESULTS: 10,
            CONF_DEFAULT_FORMATS: ["markdown", "records"],
            CONF_DAILY_CALL_CAP: 250,
            CONF_SEARCH_BUDGET_USD: 0.02,
        },
    )
    await hass.async_block_till_done()

    assert opt_ok["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_MAX_RESULTS: 10,
        CONF_DEFAULT_FORMATS: ["markdown", "records"],
        CONF_DAILY_CALL_CAP: 250,
        CONF_SEARCH_BUDGET_USD: 0.02,
    }


async def test_reauth_flow_updates_existing_entry(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test reauth flow handles errors, mismatch, and updates key on existing entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: "ef_expired_key",
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    flow = await entry.start_reauth_flow(hass)
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "reauth_confirm"

    # Invalid replacement key
    mock_client.capabilities.side_effect = EdgeFetchAuthError("Still invalid")
    bad = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: "ef_wrong_key"},
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"] == {"base": "invalid_auth"}

    # Transient connection failure
    mock_client.capabilities.side_effect = EdgeFetchConnectionError("Down")
    conn_err = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    assert conn_err["errors"] == {"base": "cannot_connect"}
    mock_client.capabilities.side_effect = None

    # Valid replacement key for same hub
    done = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    await hass.async_block_till_done()

    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == TEST_API_KEY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reauth_flow_unique_id_mismatch(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test reauth aborts if the hub now reports a different unique_id."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="original-hub-id",
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: "ef_old",
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    flow = await entry.start_reauth_flow(hass)

    mock_client.health.return_value = HealthStatus(ok=True, hub_id="different-hub-id")
    res = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    assert res["type"] is FlowResultType.ABORT
    assert res["reason"] == "unique_id_mismatch"


async def test_hassio_discovery_flow_and_address_update(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test Supervisor discovery prompts for caller key, sets is_addon, and updates host."""
    discovery = HassioServiceInfo(
        config={"host": "a0d7b954-edgefetch", "port": 8788, "ssl": False},
        name="EdgeFetch Add-on",
        slug="a0d7b954_edgefetch",
        uuid="1234-5678",
    )

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=discovery,
    )
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "hassio_confirm"

    # Bad key first
    mock_client.capabilities.side_effect = EdgeFetchAuthError("Invalid")
    bad = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: "ef_wrong"},
    )
    assert bad["type"] is FlowResultType.FORM
    assert bad["errors"] == {"base": "invalid_auth"}
    mock_client.capabilities.side_effect = None

    # Good key creates add-on entry
    created = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    await hass.async_block_till_done()
    assert created["type"] is FlowResultType.CREATE_ENTRY
    entry = created["result"]
    assert entry.data[CONF_IS_ADDON] is True
    assert entry.data[CONF_HUB_URL] == "http://a0d7b954-edgefetch:8788"

    # Subsequent discovery with updated port updates entry URL and aborts
    discovery_moved = HassioServiceInfo(
        config={"host": "a0d7b954-edgefetch", "port": 9788, "ssl": False},
        name="EdgeFetch Add-on",
        slug="a0d7b954_edgefetch",
        uuid="1234-5678",
    )
    dup = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=discovery_moved,
    )
    assert dup["type"] is FlowResultType.ABORT
    assert dup["reason"] == "already_configured"
    assert entry.data[CONF_HUB_URL] == "http://a0d7b954-edgefetch:9788"


async def test_hassio_discovery_unauthenticated_probe_fallbacks(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Cover Supervisor discovery when add-on `/health` is still starting or lacks hub_id."""
    mock_client.health.side_effect = EdgeFetchConnectionError("Starting up")
    discovery = HassioServiceInfo(
        config={"url": "http://local-edgefetch:8788/"},
        name="EdgeFetch Local",
        slug="local_edgefetch",
        uuid="uuid-999",
    )
    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=discovery,
    )
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "hassio_confirm"

    # Blank key + connection error on confirm before succeeding
    blank = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: "   "},
    )
    assert blank["errors"] == {CONF_API_KEY: "invalid_auth"}

    conn = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    assert conn["errors"] == {"base": "cannot_connect"}

    mock_client.health.side_effect = None
    mock_client.health.return_value = HealthStatus(ok=True, hub_id=None)
    mock_client.capabilities.return_value = CapabilitiesStatus(
        ok=True,
        version="2.9.0",
        public_origin=None,
    )
    mock_client.openapi_origin.side_effect = EdgeFetchError("No openapi")
    ok_res = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_API_KEY: TEST_API_KEY},
    )
    await hass.async_block_till_done()
    assert ok_res["type"] is FlowResultType.CREATE_ENTRY

    # Also test hassio unauthenticated probe when health has no hub_id and openapi_origin is used
    mock_client.openapi_origin.side_effect = None
    mock_client.openapi_origin.return_value = "http://addon-origin:8788"
    discovery2 = HassioServiceInfo(
        config={"url": "http://addon2:8788/"},
        name="EdgeFetch Local 2",
        slug="local_edgefetch_2",
        uuid="uuid-1000",
    )
    flow2 = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=discovery2,
    )
    assert flow2["type"] is FlowResultType.FORM


async def test_watched_page_subentry_create_validate_and_reconfigure(
    hass: HomeAssistant,
    mock_client: MagicMock,
) -> None:
    """Test adding, validating, deduplicating, and reconfiguring watched-page subentries."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_HUB_ID,
        title="EdgeFetch (hub.example.com)",
        data={
            CONF_HUB_URL: TEST_HUB_URL,
            CONF_API_KEY: TEST_API_KEY,
            CONF_IS_ADDON: False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    sub_flow = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_WATCHED_PAGE),
        context={"source": SOURCE_USER},
    )
    assert sub_flow["type"] is FlowResultType.FORM
    assert sub_flow["step_id"] == "user"

    # Validation errors: empty name, invalid URL with userinfo, empty field_path
    sub_err = await hass.config_entries.subentries.async_configure(
        sub_flow["flow_id"],
        {
            CONF_NAME: "   ",
            CONF_URL: "https://user:pass@example.com/item",
            CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
            CONF_FIELD_PATH: "  ",
            CONF_SCAN_INTERVAL_MINUTES: 15,
        },
    )
    assert sub_err["type"] is FlowResultType.FORM
    assert sub_err["errors"] == {
        CONF_NAME: "empty_name",
        CONF_URL: "invalid_url",
        CONF_FIELD_PATH: "empty_field_path",
    }

    # Valid watched page creates subentry AND reloads entry so sensor appears immediately
    sub_ok = await hass.config_entries.subentries.async_configure(
        sub_flow["flow_id"],
        {
            CONF_NAME: "Rails Downloads",
            CONF_URL: "https://rubygems.org/gems/rails",
            CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
            CONF_FIELD_PATH: "downloads",
            CONF_SCAN_INTERVAL_MINUTES: 30,
        },
    )
    await hass.async_block_till_done()
    assert sub_ok["type"] is FlowResultType.CREATE_ENTRY
    assert len(entry.subentries) == 1
    subentry = next(iter(entry.subentries.values()))

    sensor_states = [
        st for st in hass.states.async_all("sensor") if "rails_downloads" in st.entity_id
    ]
    assert len(sensor_states) == 1
    assert sensor_states[0].state == "550000000"

    # Duplicate subentry aborted
    dup_flow = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE_WATCHED_PAGE),
        context={"source": SOURCE_USER},
    )
    dup_res = await hass.config_entries.subentries.async_configure(
        dup_flow["flow_id"],
        {
            CONF_NAME: "Duplicate",
            CONF_URL: "https://rubygems.org/gems/rails",
            CONF_SOURCE_TYPE: SOURCE_ADAPTER_FIELD,
            CONF_FIELD_PATH: "downloads",
            CONF_SCAN_INTERVAL_MINUTES: 15,
        },
    )
    assert dup_res["type"] is FlowResultType.ABORT
    assert dup_res["reason"] == "already_configured"

    # Reconfigure subentry to track record price
    reconf_flow = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert reconf_flow["type"] is FlowResultType.FORM
    assert reconf_flow["step_id"] == "reconfigure"

    # Invalid URL on reconfigure shows form with errors
    reconf_bad = await hass.config_entries.subentries.async_configure(
        reconf_flow["flow_id"],
        {
            CONF_NAME: "Rails Price",
            CONF_URL: "not-a-valid-url",
            CONF_SOURCE_TYPE: SOURCE_RECORD_FIELD,
            CONF_FIELD_PATH: "records[0].price",
            CONF_SCAN_INTERVAL_MINUTES: 60,
        },
    )
    assert reconf_bad["type"] is FlowResultType.FORM
    assert reconf_bad["errors"] == {CONF_URL: "invalid_url"}

    reconf_ok = await hass.config_entries.subentries.async_configure(
        reconf_flow["flow_id"],
        {
            CONF_NAME: "Rails Price",
            CONF_URL: "https://rubygems.org/gems/rails",
            CONF_SOURCE_TYPE: SOURCE_RECORD_FIELD,
            CONF_FIELD_PATH: "records[0].price",
            CONF_SCAN_INTERVAL_MINUTES: 60,
        },
    )
    await hass.async_block_till_done()
    assert reconf_ok["type"] is FlowResultType.ABORT
    assert reconf_ok["reason"] == "reconfigure_successful"
    assert entry.subentries[subentry.subentry_id].title == "Rails Price"
