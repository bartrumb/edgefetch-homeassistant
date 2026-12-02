"""Config flow, options flow, Hass.io discovery, and watched-page subentries for EdgeFetch."""

from __future__ import annotations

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

from edgefetch import (
    EdgeFetchAuthError,
    EdgeFetchClient,
    EdgeFetchConnectionError,
    EdgeFetchError,
)

from .const import (
    CONF_DEFAULT_FORMATS,
    CONF_FIELD_PATH,
    CONF_HUB_URL,
    CONF_IS_ADDON,
    CONF_MAX_RESULTS,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DEFAULT_FORMATS,
    DEFAULT_MAX_RESULTS,
    DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_WATCHED_SCAN_INTERVAL_MINUTES,
    MIN_WATCHED_SCAN_INTERVAL_MINUTES,
    SOURCE_ADAPTER_FIELD,
    SUBENTRY_TYPE_WATCHED_PAGE,
    SUPPORTED_SCRAPE_FORMATS,
    SUPPORTED_SOURCE_TYPES,
)

_LOGGER = logging.getLogger(__name__)


def _canonical_origin(url: str) -> str:
    """Normalize an HTTP(S) URL to `scheme://host[:port]` lowercase."""
    parsed = urlsplit(url.strip().rstrip("/"))
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _is_valid_http_url(url: str) -> bool:
    """Return True when `url` is a valid http:// or https:// URL without userinfo."""
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return not (parsed.username or parsed.password)


async def _async_probe_hub_identity(hass: HomeAssistant, hub_url: str) -> str:
    """Resolve a stable Hub unique ID without requiring authentication."""
    session = async_get_clientsession(hass)
    client = EdgeFetchClient(hub_url=hub_url, api_key="probe", session=session)
    try:
        health = await client.health()
        if health.hub_id:
            return health.hub_id
    except EdgeFetchError:
        pass
    try:
        oa_origin = await client.openapi_origin()
        if oa_origin and _is_valid_http_url(oa_origin):
            return _canonical_origin(oa_origin)
    except EdgeFetchError:
        pass
    return _canonical_origin(client.hub_url)


async def _async_validate_hub_credentials(
    hass: HomeAssistant,
    hub_url: str,
    api_key: str,
) -> tuple[str, str]:
    """Validate Hub liveness + caller key and return `(normalized_hub_url, unique_id)`."""
    session = async_get_clientsession(hass)
    client = EdgeFetchClient(hub_url=hub_url, api_key=api_key, session=session)

    health = await client.health()
    if not health.ok:
        raise EdgeFetchConnectionError("Hub /health reported ok=false")

    caps = await client.capabilities()

    unique_id = health.hub_id
    if not unique_id and caps.public_origin and _is_valid_http_url(caps.public_origin):
        unique_id = _canonical_origin(caps.public_origin)
    if not unique_id:
        try:
            oa_origin = await client.openapi_origin()
            if oa_origin and _is_valid_http_url(oa_origin):
                unique_id = _canonical_origin(oa_origin)
        except EdgeFetchError:
            unique_id = None
    if not unique_id:
        unique_id = _canonical_origin(client.hub_url)

    return client.hub_url, unique_id


def _build_user_schema(default_url: str = "https://hub.example.com") -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_HUB_URL, default=default_url): TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)
            ),
            probatio.Required(CONF_API_KEY): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
    )


def _build_key_only_schema() -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_API_KEY): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
    )


def _build_watched_page_schema() -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_NAME): TextSelector(TextSelectorConfig()),
            probatio.Required(CONF_URL): TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)
            ),
            probatio.Required(CONF_SOURCE_TYPE, default=SOURCE_ADAPTER_FIELD): SelectSelector(
                SelectSelectorConfig(
                    options=list(SUPPORTED_SOURCE_TYPES),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="source_type",
                )
            ),
            probatio.Required(CONF_FIELD_PATH): TextSelector(TextSelectorConfig()),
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


class EdgeFetchConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for EdgeFetch."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize flow state."""
        self._hassio_hub_url: str | None = None
        self._hassio_addon_name: str = "EdgeFetch"

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EdgeFetchOptionsFlow:
        """Return the options flow handler."""
        return EdgeFetchOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return supported config subentry flows."""
        return {SUBENTRY_TYPE_WATCHED_PAGE: WatchedPageSubentryFlow}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle manual setup via Hub URL and caller key."""
        errors: dict[str, str] = {}
        suggested_url = "https://hub.example.com"

        if user_input is not None:
            raw_url = str(user_input[CONF_HUB_URL]).strip()
            raw_key = str(user_input[CONF_API_KEY]).strip()
            suggested_url = raw_url

            if not _is_valid_http_url(raw_url):
                errors[CONF_HUB_URL] = "invalid_url"
            else:
                try:
                    norm_url, unique_id = await _async_validate_hub_credentials(
                        self.hass, raw_url, raw_key
                    )
                except EdgeFetchAuthError:
                    errors["base"] = "invalid_auth"
                except EdgeFetchConnectionError:
                    errors["base"] = "cannot_connect"
                except EdgeFetchError as err:
                    errors["base"] = (
                        "invalid_url" if err.code == "invalid_hub_url" else "cannot_connect"
                    )
                except Exception:
                    _LOGGER.exception("Unexpected error validating EdgeFetch Hub")
                    errors["base"] = "unknown"
                else:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                    host_label = urlsplit(norm_url).netloc
                    return self.async_create_entry(
                        title=f"EdgeFetch ({host_label})",
                        data={
                            CONF_HUB_URL: norm_url,
                            CONF_API_KEY: raw_key,
                            CONF_IS_ADDON: False,
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_user_schema(suggested_url),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication when a caller key expires or is revoked."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a replacement caller key for an existing EdgeFetch Hub."""
        reauth_entry = self._get_reauth_entry()
        hub_url = str(reauth_entry.data[CONF_HUB_URL])
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_key = str(user_input[CONF_API_KEY]).strip()
            try:
                await _async_validate_hub_credentials(self.hass, hub_url, raw_key)
            except EdgeFetchAuthError:
                errors["base"] = "invalid_auth"
            except EdgeFetchConnectionError, EdgeFetchError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during EdgeFetch reauth")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_API_KEY: raw_key},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_build_key_only_schema(),
            description_placeholders={"hub_url": hub_url},
            errors=errors,
        )

    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> ConfigFlowResult:
        """Handle Supervisor discovery announced by the local EdgeFetch add-on."""
        cfg = discovery_info.config
        host = str(cfg.get("host", "127.0.0.1")).strip()
        port = int(cfg.get("port", 8788))
        scheme = "https" if cfg.get("ssl") else "http"
        hub_url = f"{scheme}://{host}:{port}"

        unique_id = await _async_probe_hub_identity(self.hass, hub_url)
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured(updates={CONF_HUB_URL: hub_url})

        self._hassio_hub_url = hub_url
        self._hassio_addon_name = discovery_info.name or "EdgeFetch"
        self.context["title_placeholders"] = {"name": self._hassio_addon_name}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setup of the discovered EdgeFetch add-on Hub."""
        assert self._hassio_hub_url is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_key = str(user_input[CONF_API_KEY]).strip()
            try:
                norm_url, _ = await _async_validate_hub_credentials(
                    self.hass, self._hassio_hub_url, raw_key
                )
            except EdgeFetchAuthError:
                errors["base"] = "invalid_auth"
            except EdgeFetchConnectionError, EdgeFetchError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error confirming EdgeFetch add-on")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=self._hassio_addon_name,
                    data={
                        CONF_HUB_URL: norm_url,
                        CONF_API_KEY: raw_key,
                        CONF_IS_ADDON: True,
                    },
                )

        return self.async_show_form(
            step_id="hassio_confirm",
            data_schema=_build_key_only_schema(),
            description_placeholders={
                "addon": self._hassio_addon_name,
                "hub_url": self._hassio_hub_url,
            },
            errors=errors,
        )


class EdgeFetchOptionsFlow(OptionsFlowWithReload):
    """Options flow for default search count and scrape formats."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage EdgeFetch options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_MAX_RESULTS,
                    default=self.config_entry.options.get(CONF_MAX_RESULTS, DEFAULT_MAX_RESULTS),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=1,
                        max=20,
                        step=1,
                        mode=NumberSelectorMode.SLIDER,
                    )
                ),
                probatio.Required(
                    CONF_DEFAULT_FORMATS,
                    default=self.config_entry.options.get(CONF_DEFAULT_FORMATS, DEFAULT_FORMATS),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(SUPPORTED_SCRAPE_FORMATS),
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="scrape_formats",
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class WatchedPageSubentryFlow(ConfigSubentryFlow):
    """Subentry flow for adding or reconfiguring watched-page sensors."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a new watched-page sensor subentry."""
        errors: dict[str, str] = {}
        entry = self._get_entry()

        if user_input is not None:
            cleaned = self._validate_watched_input(user_input, errors)
            if not errors:
                unique_id = (
                    f"{cleaned[CONF_URL]}|{cleaned[CONF_SOURCE_TYPE]}|{cleaned[CONF_FIELD_PATH]}"
                )
                for existing in entry.subentries.values():
                    if existing.unique_id == unique_id:
                        return self.async_abort(reason="already_configured")

                if entry.state is ConfigEntryState.LOADED:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)

                return self.async_create_entry(
                    title=cleaned[CONF_NAME],
                    data=cleaned,
                    unique_id=unique_id,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_watched_page_schema(),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Reconfigure an existing watched-page subentry."""
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}

        if user_input is not None:
            cleaned = self._validate_watched_input(user_input, errors)
            if not errors:
                unique_id = (
                    f"{cleaned[CONF_URL]}|{cleaned[CONF_SOURCE_TYPE]}|{cleaned[CONF_FIELD_PATH]}"
                )
                for existing in entry.subentries.values():
                    if (
                        existing.subentry_id != subentry.subentry_id
                        and existing.unique_id == unique_id
                    ):
                        return self.async_abort(reason="already_configured")

                return self.async_update_reload_and_abort(
                    entry,
                    subentry,
                    title=cleaned[CONF_NAME],
                    data=cleaned,
                    unique_id=unique_id,
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _build_watched_page_schema(),
                subentry.data,
            ),
            errors=errors,
        )

    @staticmethod
    def _validate_watched_input(
        user_input: Mapping[str, Any],
        errors: dict[str, str],
    ) -> dict[str, Any]:
        """Validate URL, field path, and >= 15 minute interval."""
        url = str(user_input.get(CONF_URL, "")).strip()
        field_path = str(user_input.get(CONF_FIELD_PATH, "")).strip()
        name = str(user_input.get(CONF_NAME, "")).strip()
        source_type = str(user_input.get(CONF_SOURCE_TYPE, SOURCE_ADAPTER_FIELD))
        interval = max(
            MIN_WATCHED_SCAN_INTERVAL_MINUTES,
            int(
                user_input.get(
                    CONF_SCAN_INTERVAL_MINUTES,
                    DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
                )
            ),
        )

        if not _is_valid_http_url(url):
            errors[CONF_URL] = "invalid_url"
        if not field_path:
            errors[CONF_FIELD_PATH] = "invalid_field_path"

        return {
            CONF_NAME: name or url,
            CONF_URL: url,
            CONF_SOURCE_TYPE: source_type,
            CONF_FIELD_PATH: field_path,
            CONF_SCAN_INTERVAL_MINUTES: interval,
        }
