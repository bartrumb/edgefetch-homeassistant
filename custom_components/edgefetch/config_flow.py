"""Config flow, options flow, and watched-page subentry flow for EdgeFetch."""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlowWithReload,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .client import EdgeFetchClient
from .const import (
    CONF_DAILY_CALL_CAP,
    CONF_DEFAULT_FORMATS,
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_MAX_RESULTS,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SEARCH_BUDGET_USD,
    CONF_SOURCE_TYPE,
    DEFAULT_DAILY_CALL_CAP,
    DEFAULT_FORMATS,
    DEFAULT_MAX_RESULTS,
    DEFAULT_SEARCH_BUDGET_USD,
    DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_DAILY_CALL_CAP,
    MAX_SEARCH_BUDGET_USD,
    MAX_WATCHED_SCAN_INTERVAL_MINUTES,
    MIN_DAILY_CALL_CAP,
    MIN_SEARCH_BUDGET_USD,
    MIN_WATCHED_SCAN_INTERVAL_MINUTES,
    SOURCE_ADAPTER_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
    SUPPORTED_SCRAPE_FORMATS,
    SUPPORTED_SOURCE_TYPES,
)
from .exceptions import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
)
from .models import CapabilitiesStatus, HealthStatus

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HUB_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        probatio.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)

STEP_API_KEY_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)

OPTIONS_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_MAX_RESULTS, default=DEFAULT_MAX_RESULTS): NumberSelector(
            NumberSelectorConfig(
                min=1,
                max=20,
                step=1,
                mode=NumberSelectorMode.BOX,
            )
        ),
        probatio.Required(
            CONF_DEFAULT_FORMATS,
            default=list(DEFAULT_FORMATS),
        ): SelectSelector(
            SelectSelectorConfig(
                options=list(SUPPORTED_SCRAPE_FORMATS),
                multiple=True,
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="scrape_formats",
            )
        ),
        probatio.Required(
            CONF_DAILY_CALL_CAP,
            default=DEFAULT_DAILY_CALL_CAP,
        ): NumberSelector(
            NumberSelectorConfig(
                min=MIN_DAILY_CALL_CAP,
                max=MAX_DAILY_CALL_CAP,
                step=1,
                mode=NumberSelectorMode.BOX,
            )
        ),
        probatio.Required(
            CONF_SEARCH_BUDGET_USD,
            default=DEFAULT_SEARCH_BUDGET_USD,
        ): NumberSelector(
            NumberSelectorConfig(
                min=MIN_SEARCH_BUDGET_USD,
                max=MAX_SEARCH_BUDGET_USD,
                step=0.001,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement="USD",
            )
        ),
    }
)

WATCHED_PAGE_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): TextSelector(),
        probatio.Required(CONF_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        probatio.Required(
            CONF_SOURCE_TYPE,
            default=SOURCE_ADAPTER_FIELD,
        ): SelectSelector(
            SelectSelectorConfig(
                options=list(SUPPORTED_SOURCE_TYPES),
                mode=SelectSelectorMode.DROPDOWN,
                translation_key="source_type",
            )
        ),
        probatio.Required(CONF_FIELD_PATH): TextSelector(),
        probatio.Required(
            CONF_SCAN_INTERVAL_MINUTES,
            default=DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
        ): NumberSelector(
            NumberSelectorConfig(
                min=MIN_WATCHED_SCAN_INTERVAL_MINUTES,
                max=MAX_WATCHED_SCAN_INTERVAL_MINUTES,
                step=1,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement="min",
            )
        ),
    }
)


_SUPERVISOR_SUBNET = ipaddress.ip_network("172.30.32.0/23")
_GENERIC_OPENAPI_FALLBACK = "https://edgefetch.dev"


def _validate_watched_page_url(raw_url: str) -> str | None:
    """Validate a public https:// target URL for watched-page polling."""
    cleaned = raw_url.strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    host = parsed.hostname.rstrip(".").lower()
    if (
        not host
        or "." not in host
        or host == "localhost"
        or host.endswith((".local", ".localhost", ".home.arpa", ".internal"))
    ):
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return cleaned
    return None


def _validate_manual_hub_url(raw_url: str) -> str | None:
    """Validate a manual Hub URL, blocking Supervisor SSRF and remote HTTP."""
    cleaned = raw_url.strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    # The client appends request paths to this base, so a query or fragment would swallow them.
    if "?" in cleaned or "#" in cleaned:
        return None
    host = parsed.hostname.rstrip(".").lower()
    if host in {"supervisor", "hassio", "homeassistant"} or host.endswith(".hass.io"):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Hostname: allow https anywhere; allow http only on local LAN names
        is_local_host = host == "localhost" or host.endswith((".local", ".home.arpa"))
        if parsed.scheme == "http" and not is_local_host:
            return None
        if host == "localhost" and (parsed.port or 80) == 8123:
            return None
        return cleaned

    if ip.is_unspecified or ip.is_link_local or ip.is_multicast:
        return None
    if isinstance(ip, ipaddress.IPv4Address) and ip in _SUPERVISOR_SUBNET:
        return None
    if ip.is_loopback and (parsed.port or (443 if parsed.scheme == "https" else 80)) == 8123:
        return None
    if parsed.scheme == "http" and not (ip.is_private or ip.is_loopback):
        return None
    return cleaned


def _usable_openapi_origin(openapi_orig: str | None, client_hub_url: str) -> str | None:
    """Ignore Go Hub's generic `https://edgefetch.dev` OpenAPI fallback on non-cloud Hubs."""
    if not openapi_orig:
        return None
    norm_oa = openapi_orig.strip().rstrip("/").lower()
    norm_hub = client_hub_url.strip().rstrip("/").lower()
    if norm_oa == _GENERIC_OPENAPI_FALLBACK and norm_hub != _GENERIC_OPENAPI_FALLBACK:
        return None
    return openapi_orig


async def _async_validate_hub_connection(
    hass: HomeAssistant,
    hub_url: str,
    api_key: str,
) -> tuple[str, str, HealthStatus, CapabilitiesStatus]:
    """Validate Hub URL + caller key via `health()` and `capabilities()`."""
    session = async_get_clientsession(hass)
    client = EdgeFetchClient(
        hub_url=hub_url,
        api_key=api_key,
        session=session,
    )
    health = await client.health()
    if not health.ok:
        raise EdgeFetchConnectionError(f"EdgeFetch Hub at {client.hub_url} reported unhealthy")

    caps = await client.capabilities()

    openapi_orig: str | None = None
    if not health.hub_id and not caps.public_origin:
        try:
            openapi_orig = _usable_openapi_origin(await client.openapi_origin(), client.hub_url)
        except (EdgeFetchConnectionError, EdgeFetchError):
            openapi_orig = None

    unique_id = health.hub_id or caps.public_origin or openapi_orig or client.hub_url.lower()
    return client.hub_url, unique_id, health, caps


async def _async_probe_unauthenticated_unique_id(
    hass: HomeAssistant,
    hub_url: str,
) -> str:
    """Best-effort unauthenticated identity probe for Supervisor discovery."""
    session = async_get_clientsession(hass)
    try:
        client = EdgeFetchClient(hub_url=hub_url, api_key="", session=session)
    except EdgeFetchError:
        return hub_url.strip().rstrip("/").lower()

    try:
        health = await client.health()
        if health.hub_id:
            return health.hub_id
    except (EdgeFetchConnectionError, EdgeFetchError):
        return client.hub_url.lower()

    try:
        openapi_orig = _usable_openapi_origin(await client.openapi_origin(), client.hub_url)
        if openapi_orig:
            return openapi_orig
    except (EdgeFetchConnectionError, EdgeFetchError):
        pass

    return client.hub_url.lower()


def _hub_title(normalized_url: str, *, addon_name: str | None = None) -> str:
    """Build a human-friendly config entry title."""
    if addon_name:
        return addon_name
    host = urlsplit(normalized_url).netloc or normalized_url
    return f"EdgeFetch ({host})"


class EdgeFetchConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for EdgeFetch."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize flow state."""
        self._hassio_hub_url: str | None = None
        self._hassio_addon_name: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EdgeFetchOptionsFlow:
        """Create the options flow handler."""
        return EdgeFetchOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: ConfigEntry,
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return supported subentry flows for EdgeFetch."""
        return {SUBENTRY_TYPE_WATCHED_PAGE: WatchedPageSubentryFlow}

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Handle initial setup initiated by the user."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_url = str(user_input[CONF_HUB_URL]).strip()
            raw_key = str(user_input[CONF_API_KEY]).strip()
            if _validate_manual_hub_url(raw_url) is None:
                errors[CONF_HUB_URL] = "invalid_url"
            elif not raw_key:
                errors[CONF_API_KEY] = "invalid_auth"
            else:
                try:
                    normalized_url, unique_id, _, _ = await _async_validate_hub_connection(
                        self.hass,
                        raw_url,
                        raw_key,
                    )
                except EdgeFetchAuthError:
                    errors["base"] = "invalid_auth"
                except EdgeFetchConnectionError:
                    errors["base"] = "cannot_connect"
                except EdgeFetchError as err:
                    if err.code == "invalid_hub_url":
                        errors[CONF_HUB_URL] = "invalid_url"
                    else:
                        errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error validating EdgeFetch Hub")
                    errors["base"] = "unknown"
                else:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=_hub_title(normalized_url),
                        data={
                            CONF_HUB_URL: normalized_url,
                            CONF_API_KEY: raw_key,
                            CONF_IS_ADDON: False,
                        },
                    )

        schema = (
            self.add_suggested_values_to_schema(STEP_USER_DATA_SCHEMA, user_input)
            if user_input is not None
            else STEP_USER_DATA_SCHEMA
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            description_placeholders={"example_url": "https://hub.example.com"},
            errors=errors,
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],
    ) -> ConfigFlowResult:
        """Start reauthentication when a caller key expires or is revoked."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Prompt for a replacement caller key and reload the entry."""
        reauth_entry = self._get_reauth_entry()
        hub_url = str(reauth_entry.data[CONF_HUB_URL])
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_key = str(user_input[CONF_API_KEY]).strip()
            if not raw_key:
                errors[CONF_API_KEY] = "invalid_auth"
            else:
                try:
                    _, unique_id, _, _ = await _async_validate_hub_connection(
                        self.hass,
                        hub_url,
                        raw_key,
                    )
                except EdgeFetchAuthError:
                    errors["base"] = "invalid_auth"
                except (EdgeFetchConnectionError, EdgeFetchError):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error during EdgeFetch reauthentication")
                    errors["base"] = "unknown"
                else:
                    if reauth_entry.unique_id is not None:
                        await self.async_set_unique_id(unique_id)
                        self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(
                        reauth_entry,
                        data_updates={CONF_API_KEY: raw_key},
                    )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_API_KEY_SCHEMA,
            description_placeholders={"hub_url": hub_url},
            errors=errors,
        )

    async def async_step_hassio(
        self,
        discovery_info: HassioServiceInfo,
    ) -> ConfigFlowResult:
        """Handle Supervisor discovery from the local EdgeFetch add-on in hub mode."""
        cfg = discovery_info.config
        if isinstance(cfg.get("url"), str) and cfg["url"].strip():
            hub_url = cfg["url"].strip().rstrip("/")
        else:
            host = str(cfg.get("host", "127.0.0.1")).strip()
            port = int(cfg.get("port", 8788))
            scheme = "https" if cfg.get("ssl") else "http"
            hub_url = f"{scheme}://{host}:{port}"

        unique_id = await _async_probe_unauthenticated_unique_id(self.hass, hub_url)
        await self.async_set_unique_id(unique_id)
        existing_entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, unique_id
        )
        if existing_entry is not None and existing_entry.data.get(CONF_IS_ADDON) is True:
            self._abort_if_unique_id_configured(
                updates={
                    CONF_HUB_URL: hub_url,
                    CONF_IS_ADDON: True,
                }
            )
        else:
            self._abort_if_unique_id_configured()

        self._hassio_hub_url = hub_url
        self._hassio_addon_name = discovery_info.name or "EdgeFetch"
        self.context["title_placeholders"] = {"name": self._hassio_addon_name}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm Supervisor add-on discovery by entering the caller key."""
        assert self._hassio_hub_url is not None
        addon_name = self._hassio_addon_name or "EdgeFetch"
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_key = str(user_input[CONF_API_KEY]).strip()
            if not raw_key:
                errors[CONF_API_KEY] = "invalid_auth"
            else:
                try:
                    normalized_url, unique_id, _, _ = await _async_validate_hub_connection(
                        self.hass,
                        self._hassio_hub_url,
                        raw_key,
                    )
                except EdgeFetchAuthError:
                    errors["base"] = "invalid_auth"
                except (EdgeFetchConnectionError, EdgeFetchError):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error confirming EdgeFetch add-on")
                    errors["base"] = "unknown"
                else:
                    await self.async_set_unique_id(unique_id)
                    existing_entry = self.hass.config_entries.async_entry_for_domain_unique_id(
                        DOMAIN, unique_id
                    )
                    if (
                        existing_entry is not None
                        and existing_entry.data.get(CONF_IS_ADDON) is True
                    ):
                        self._abort_if_unique_id_configured(
                            updates={
                                CONF_HUB_URL: normalized_url,
                                CONF_IS_ADDON: True,
                            }
                        )
                    else:
                        self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=_hub_title(normalized_url, addon_name=addon_name),
                        data={
                            CONF_HUB_URL: normalized_url,
                            CONF_API_KEY: raw_key,
                            CONF_IS_ADDON: True,
                        },
                    )

        return self.async_show_form(
            step_id="hassio_confirm",
            data_schema=STEP_API_KEY_SCHEMA,
            description_placeholders={
                "addon": addon_name,
                "hub_url": self._hassio_hub_url,
            },
            errors=errors,
        )


class EdgeFetchOptionsFlow(OptionsFlowWithReload):
    """Manage default action options for an EdgeFetch config entry."""

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Configure default max_results and default_formats."""
        errors: dict[str, str] = {}

        if user_input is not None:
            formats = list(user_input.get(CONF_DEFAULT_FORMATS, []))
            if not formats:
                errors[CONF_DEFAULT_FORMATS] = "empty_formats"
            else:
                return self.async_create_entry(
                    data={
                        CONF_MAX_RESULTS: int(user_input[CONF_MAX_RESULTS]),
                        CONF_DEFAULT_FORMATS: formats,
                        CONF_DAILY_CALL_CAP: int(
                            user_input.get(CONF_DAILY_CALL_CAP, DEFAULT_DAILY_CALL_CAP)
                        ),
                        CONF_SEARCH_BUDGET_USD: float(
                            user_input.get(
                                CONF_SEARCH_BUDGET_USD,
                                DEFAULT_SEARCH_BUDGET_USD,
                            )
                        ),
                    }
                )

        suggested = dict(self.config_entry.options)
        if user_input is not None:
            suggested.update(user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_DATA_SCHEMA,
                suggested,
            ),
            errors=errors,
        )


class WatchedPageSubentryFlow(ConfigSubentryFlow):
    """Add or reconfigure a watched-page sensor subentry."""

    def _validate_subentry_input(
        self,
        user_input: dict[str, Any],
        *,
        exclude_subentry_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None, dict[str, str], str | None]:
        """Validate watched-page fields and check subentry uniqueness."""
        errors: dict[str, str] = {}
        name = str(user_input.get(CONF_NAME, "")).strip()
        raw_url = str(user_input.get(CONF_URL, "")).strip()
        source_type = str(user_input.get(CONF_SOURCE_TYPE, SOURCE_ADAPTER_FIELD))
        field_path = str(user_input.get(CONF_FIELD_PATH, "")).strip()
        scan_minutes = int(
            user_input.get(
                CONF_SCAN_INTERVAL_MINUTES,
                DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
            )
        )

        if not name:
            errors[CONF_NAME] = "empty_name"

        valid_url = _validate_watched_page_url(raw_url)
        if valid_url is None:
            errors[CONF_URL] = "invalid_url"

        if not field_path:
            errors[CONF_FIELD_PATH] = "empty_field_path"

        if errors or valid_url is None:
            return None, None, errors, None

        sub_unique_id = f"{valid_url}|{source_type}|{field_path}"
        entry = self._get_entry()
        for existing in entry.subentries.values():
            if exclude_subentry_id and existing.subentry_id == exclude_subentry_id:
                continue
            if existing.unique_id == sub_unique_id:
                return None, None, errors, "already_configured"

        cleaned_data: dict[str, Any] = {
            CONF_NAME: name,
            CONF_URL: valid_url,
            CONF_SOURCE_TYPE: source_type,
            CONF_FIELD_PATH: field_path,
            CONF_SCAN_INTERVAL_MINUTES: max(
                MIN_WATCHED_SCAN_INTERVAL_MINUTES,
                min(MAX_WATCHED_SCAN_INTERVAL_MINUTES, scan_minutes),
            ),
        }
        return cleaned_data, sub_unique_id, errors, None

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> SubentryFlowResult:
        """Create a new watched-page subentry and reload the parent entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            cleaned_data, sub_unique_id, errors, abort_reason = self._validate_subentry_input(
                user_input
            )
            if abort_reason is not None:
                return self.async_abort(reason=abort_reason)
            if cleaned_data is not None and sub_unique_id is not None:
                entry = self._get_entry()
                if entry.state is ConfigEntryState.LOADED:
                    self.hass.loop.call_soon(
                        self.hass.config_entries.async_schedule_reload,
                        entry.entry_id,
                    )
                return self.async_create_entry(
                    title=cleaned_data[CONF_NAME],
                    data=cleaned_data,
                    unique_id=sub_unique_id,
                )

        schema = (
            self.add_suggested_values_to_schema(WATCHED_PAGE_DATA_SCHEMA, user_input)
            if user_input is not None
            else WATCHED_PAGE_DATA_SCHEMA
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> SubentryFlowResult:
        """Update an existing watched-page subentry and reload the parent entry."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}

        if user_input is not None:
            cleaned_data, sub_unique_id, errors, abort_reason = self._validate_subentry_input(
                user_input,
                exclude_subentry_id=subentry.subentry_id,
            )
            if abort_reason is not None:
                return self.async_abort(reason=abort_reason)
            if cleaned_data is not None and sub_unique_id is not None:
                return self.async_update_reload_and_abort(
                    entry,
                    subentry,
                    title=cleaned_data[CONF_NAME],
                    data=cleaned_data,
                    unique_id=sub_unique_id,
                )

        suggested = dict(subentry.data)
        if CONF_NAME not in suggested:
            suggested[CONF_NAME] = subentry.title
        if user_input is not None:
            suggested.update(user_input)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                WATCHED_PAGE_DATA_SCHEMA,
                suggested,
            ),
            errors=errors,
        )
