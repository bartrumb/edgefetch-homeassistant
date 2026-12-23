"""DataUpdateCoordinators and spend-protection tracker for EdgeFetch."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import EdgeFetchClient
from .const import (
    CONF_DAILY_CALL_CAP,
    CONF_FIELD_PATH,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SOURCE_TYPE,
    DEFAULT_DAILY_CALL_CAP,
    DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    HUB_POLL_INTERVAL,
    MIN_WATCHED_SCAN_INTERVAL_MINUTES,
    SOURCE_ADAPTER_FIELD,
    SOURCE_JSON_FILTER,
    SOURCE_RECORD_FIELD,
)
from .exceptions import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
)
from .models import AgentsStatus, ScrapeResult

if TYPE_CHECKING:
    from . import EdgeFetchConfigEntry

_LOGGER = logging.getLogger(__name__)

_USAGE_STORE_KEY = f"{DOMAIN}_daily_usage"

_CURRENCY_SYMBOLS: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "CA$": "CAD",
    "A$": "AUD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}

_RECORD_PATH_RE = re.compile(r"^(?:records)?\[?(\d+)\]?\.?(.*)$")
_LEADING_CURRENCY_RE = re.compile(r"^\s*(US\$|CA\$|A\$|[\$€£¥])\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*$")
_TRAILING_UNIT_RE = re.compile(r"^\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z°%µ/²³]{1,8})\s*$")
_PLAIN_NUMBER_RE = re.compile(r"^\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*$")
_ISO_CURRENCIES: frozenset[str] = frozenset(
    {"USD", "EUR", "GBP", "CAD", "AUD", "JPY", "CHF", "SEK", "NOK", "DKK", "NZD"}
)


def daily_cap_issue_id(entry_id: str) -> str:
    """Return the Repair issue ID for an entry's daily call cap."""
    return f"daily_call_cap_{entry_id}"


class DailyCallBudgetTracker:
    """Per-entry UTC-day call counter enforcing `daily_call_cap`, storage, and Repairs."""

    def __init__(self, hass: HomeAssistant, entry: EdgeFetchConfigEntry) -> None:
        """Initialize tracker backed by `hass.data` + persistent Home Assistant Store."""
        self._hass = hass
        self._entry = entry
        self._disk_store: Store[dict[str, Any]] = Store(
            hass,
            version=1,
            key=f"{DOMAIN}.daily_usage.{entry.entry_id}",
        )
        store: dict[str, dict[str, Any]] = hass.data.setdefault(_USAGE_STORE_KEY, {})
        today = dt_util.utcnow().date().isoformat()
        state = store.get(entry.entry_id)
        if state is None or state.get("utc_date") != today:
            store[entry.entry_id] = {"utc_date": today, "count": 0}
        self._store = store

    async def async_load(self) -> None:
        """Load persisted UTC daily count from `.storage` if in-memory count is empty."""
        today = dt_util.utcnow().date().isoformat()
        persisted = await self._disk_store.async_load()
        if isinstance(persisted, dict) and persisted.get("utc_date") == today:
            saved_count = int(persisted.get("count", 0))
            state = self._sync_day()
            if saved_count > int(state["count"]):
                state["count"] = saved_count
        self.sync_repair_issue()

    @property
    def daily_cap(self) -> int:
        """Return configured `daily_call_cap`."""
        return int(self._entry.options.get(CONF_DAILY_CALL_CAP, DEFAULT_DAILY_CALL_CAP))

    @property
    def calls_today(self) -> int:
        """Return calls made during the current UTC date."""
        state = self._sync_day()
        return int(state["count"])

    def _sync_day(self) -> dict[str, Any]:
        today = dt_util.utcnow().date().isoformat()
        state = self._store.setdefault(
            self._entry.entry_id,
            {"utc_date": today, "count": 0},
        )
        if state["utc_date"] != today:
            state["utc_date"] = today
            state["count"] = 0
            ir.async_delete_issue(
                self._hass,
                DOMAIN,
                daily_cap_issue_id(self._entry.entry_id),
            )
            self._schedule_persist(state)
        return state

    def _schedule_persist(self, state: dict[str, Any]) -> None:
        snapshot = {"utc_date": str(state["utc_date"]), "count": int(state["count"])}
        self._hass.async_create_task(self._disk_store.async_save(snapshot))

    def _create_cap_issue(self, cap: int) -> None:
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            daily_cap_issue_id(self._entry.entry_id),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="daily_call_cap_reached",
            translation_placeholders={
                "cap": str(cap),
                "title": self._entry.title,
            },
        )

    def sync_repair_issue(self) -> None:
        """Create or clear the daily-cap Repair issue based on current count vs `daily_cap`."""
        state = self._sync_day()
        cap = self.daily_cap
        if int(state["count"]) >= cap:
            self._create_cap_issue(cap)
        else:
            ir.async_delete_issue(
                self._hass,
                DOMAIN,
                daily_cap_issue_id(self._entry.entry_id),
            )

    def clear_issue_if_under_cap(self) -> None:
        """Synchronize the daily-cap Repair issue against `daily_cap`."""
        self.sync_repair_issue()

    def consume_or_raise(self, units: int = 1) -> None:
        """Record `units` billable calls and raise Repair issue once `daily_cap` is hit."""
        charge = max(1, int(units))
        state = self._sync_day()
        cap = self.daily_cap
        cur = int(state["count"])

        if cur >= cap or cur + charge > cap:
            self._create_cap_issue(cap)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="daily_call_cap_reached",
                translation_placeholders={
                    "cap": str(cap),
                    "title": self._entry.title,
                },
            )

        new_count = cur + charge
        state["count"] = new_count
        self._schedule_persist(state)
        if new_count >= cap:
            self._create_cap_issue(cap)
        else:
            ir.async_delete_issue(
                self._hass,
                DOMAIN,
                daily_cap_issue_id(self._entry.entry_id),
            )


@dataclass(slots=True, frozen=True)
class HubStatusSnapshot:
    """Point-in-time status of an EdgeFetch Hub and optional worker fleet."""

    connected: bool
    version: str | None = None
    connected_nodes: int | None = None
    distinct_public_ips: int = 0
    node_ids: list[str] = field(default_factory=list)


@dataclass(slots=True, frozen=True)
class WatchedPageSnapshot:
    """Latest structured value fetched for a watched page subentry."""

    value: float | int | str | None
    unit: str | None
    currency: str | None
    is_numeric: bool
    url: str
    fetched_at: datetime
    via: str | None
    extractor_id: str | None = None


def _traverse_mapping_path(data: Any, dotted_path: str) -> Any:
    """Resolve a dotted key / list-index path on structured JSON returned by EdgeFetch."""
    cleaned = dotted_path.strip().lstrip(".")
    if not cleaned:
        return data
    cur: Any = data
    for raw_part in cleaned.split("."):
        if cur is None:
            return None
        idx_match = re.match(r"^([^\[\]]+)?\[(\d+)\]$", raw_part)
        if idx_match:
            key_name, idx_str = idx_match.groups()
            if key_name:
                if not isinstance(cur, dict):
                    return None
                cur = cur.get(key_name)
            if not isinstance(cur, list):
                return None
            idx = int(idx_str)
            if idx < 0 or idx >= len(cur):
                return None
            cur = cur[idx]
            continue
        if isinstance(cur, list) and raw_part.isdigit():
            idx = int(raw_part)
            if idx < 0 or idx >= len(cur):
                return None
            cur = cur[idx]
        elif isinstance(cur, dict):
            cur = cur.get(raw_part)
        else:
            return None
    return cur


def _coerce_scalar_value(
    raw_val: Any,
    fallback_currency: str | None = None,
) -> tuple[float | int | str | None, str | None, str | None, bool]:
    """Convert a structured Hub scalar into (native_value, unit, currency, is_numeric)."""
    if raw_val is None or isinstance(raw_val, bool):
        if isinstance(raw_val, bool):
            return ("true" if raw_val else "false", None, None, False)
        return (None, None, None, False)

    norm_currency = (
        fallback_currency.strip().upper()
        if isinstance(fallback_currency, str) and len(fallback_currency.strip()) == 3
        else None
    )

    if isinstance(raw_val, int):
        return (raw_val, norm_currency, norm_currency, True)
    if isinstance(raw_val, float):
        num_val: float | int = int(raw_val) if raw_val.is_integer() else raw_val
        return (num_val, norm_currency, norm_currency, True)

    if isinstance(raw_val, dict | list):
        encoded = json.dumps(raw_val, ensure_ascii=False)
        return (encoded[:255], None, None, False)

    text = str(raw_val).strip()
    if not text:
        return (None, None, None, False)

    cur_match = _LEADING_CURRENCY_RE.match(text)
    if cur_match:
        sym, num_txt = cur_match.groups()
        iso = _CURRENCY_SYMBOLS.get(sym, norm_currency or sym)
        val_f = float(num_txt.replace(",", ""))
        val_out: float | int = int(val_f) if val_f.is_integer() else val_f
        return (val_out, iso, iso, True)

    plain_match = _PLAIN_NUMBER_RE.match(text)
    if plain_match:
        val_f = float(plain_match.group(1).replace(",", ""))
        val_out = int(val_f) if val_f.is_integer() else val_f
        return (val_out, norm_currency, norm_currency, True)

    unit_match = _TRAILING_UNIT_RE.match(text)
    if unit_match:
        num_txt, unit_txt = unit_match.groups()
        val_f = float(num_txt.replace(",", ""))
        val_out = int(val_f) if val_f.is_integer() else val_f
        upper_u = unit_txt.upper()
        if upper_u in _ISO_CURRENCIES:
            return (val_out, upper_u, upper_u, True)
        return (val_out, unit_txt, None, True)

    return (text[:255], None, None, False)


def extract_watched_value(
    result: ScrapeResult,
    source_type: str,
    field_path: str,
) -> tuple[float | int | str | None, str | None, str | None, bool]:
    """Read the requested structured field from an EdgeFetch ScrapeResult."""
    fallback_currency: str | None = None
    if isinstance(result.metadata.get("currency"), str):
        fallback_currency = result.metadata["currency"]

    raw_val: Any = None
    if source_type == SOURCE_RECORD_FIELD:
        rec_match = _RECORD_PATH_RE.match(field_path.strip())
        if rec_match:
            rec_idx = int(rec_match.group(1))
            remainder = rec_match.group(2)
            if 0 <= rec_idx < len(result.records):
                record = result.records[rec_idx]
                if isinstance(record.get("currency"), str):
                    fallback_currency = record["currency"]
                raw_val = _traverse_mapping_path(record, remainder)
                if raw_val is None and isinstance(record.get("fields"), dict):
                    raw_val = _traverse_mapping_path(record["fields"], remainder)
        else:
            raw_val = _traverse_mapping_path({"records": result.records}, field_path)

    elif source_type == SOURCE_JSON_FILTER:
        if result.json_data is not None:
            raw_val = result.json_data
        elif "filtered" in result.raw:
            raw_val = result.raw["filtered"]
        elif result.markdown is not None:
            stripped = result.markdown.strip()
            try:
                raw_val = json.loads(stripped)
            except ValueError:
                raw_val = stripped

    else:  # SOURCE_ADAPTER_FIELD
        raw_val = _traverse_mapping_path(result.metadata, field_path)
        if raw_val is None and result.records:
            first_rec = result.records[0]
            if isinstance(first_rec.get("currency"), str):
                fallback_currency = first_rec["currency"]
            raw_val = _traverse_mapping_path(first_rec, field_path)
            if raw_val is None and isinstance(first_rec.get("fields"), dict):
                raw_val = _traverse_mapping_path(first_rec["fields"], field_path)
        if raw_val is None and result.json_data is not None:
            raw_val = _traverse_mapping_path(result.json_data, field_path)
        if raw_val is None:
            raw_val = _traverse_mapping_path(result.raw, field_path)

    return _coerce_scalar_value(raw_val, fallback_currency=fallback_currency)


class EdgeFetchHubCoordinator(DataUpdateCoordinator[HubStatusSnapshot]):
    """Coordinator polling Hub connectivity and (when permitted) connected nodes."""

    config_entry: EdgeFetchConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: EdgeFetchConfigEntry,
        client: EdgeFetchClient,
        *,
        has_admin_read: bool,
    ) -> None:
        """Initialize the Hub status coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_hub_{entry.entry_id}",
            update_interval=HUB_POLL_INTERVAL,
        )
        self.client = client
        self.has_admin_read = has_admin_read

    async def _async_update_data(self) -> HubStatusSnapshot:
        """Poll `GET /health` and, if authorized, `GET /agents` (liveness, not billed)."""
        try:
            health = await self.client.health()
        except EdgeFetchAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (EdgeFetchConnectionError, EdgeFetchError):
            return HubStatusSnapshot(connected=False)

        if not health.ok:
            return HubStatusSnapshot(connected=False, version=health.version)

        connected_nodes = health.connected_agents
        distinct_ips = 0
        node_ids: list[str] = []

        if self.has_admin_read:
            try:
                agents_status: AgentsStatus = await self.client.agents()
                connected_nodes = agents_status.connected
                distinct_ips = agents_status.distinct_public_ips
                node_ids = [node.site_id for node in agents_status.agents if node.site_id]
            except EdgeFetchAuthError as err:
                if err.status == 401:
                    raise ConfigEntryAuthFailed(str(err)) from err
                self.has_admin_read = False
            except (EdgeFetchConnectionError, EdgeFetchError) as err:
                _LOGGER.debug("Transient failure polling /agents: %s", err)

        return HubStatusSnapshot(
            connected=True,
            version=health.version,
            connected_nodes=connected_nodes,
            distinct_public_ips=distinct_ips,
            node_ids=node_ids,
        )


class EdgeFetchWatchedPageCoordinator(DataUpdateCoordinator[WatchedPageSnapshot]):
    """Coordinator fetching a single watched page on a >= 15-minute schedule."""

    config_entry: EdgeFetchConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: EdgeFetchConfigEntry,
        subentry: ConfigSubentry,
        client: EdgeFetchClient,
        call_tracker: DailyCallBudgetTracker,
    ) -> None:
        """Initialize the watched-page coordinator."""
        raw_minutes = int(
            subentry.data.get(
                CONF_SCAN_INTERVAL_MINUTES,
                DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES,
            )
        )
        interval_minutes = max(MIN_WATCHED_SCAN_INTERVAL_MINUTES, raw_minutes)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_watched_{subentry.subentry_id}",
            update_interval=HUB_POLL_INTERVAL.__class__(minutes=interval_minutes),
        )
        self.subentry = subentry
        self.client = client
        self.call_tracker = call_tracker
        self.target_url: str = str(subentry.data[CONF_URL])
        self.source_type: str = str(subentry.data.get(CONF_SOURCE_TYPE, SOURCE_ADAPTER_FIELD))
        self.field_path: str = str(subentry.data[CONF_FIELD_PATH])

    async def _async_update_data(self) -> WatchedPageSnapshot:
        """Fetch the watched page via EdgeFetch Hub and map the configured value."""
        try:
            self.call_tracker.consume_or_raise()
        except HomeAssistantError as err:
            raise UpdateFailed(str(err)) from err

        try:
            if self.source_type == SOURCE_RECORD_FIELD:
                result = await self.client.scrape(
                    self.target_url,
                    formats=["records"],
                )
            elif self.source_type == SOURCE_JSON_FILTER:
                result = await self.client.scrape(
                    self.target_url,
                    formats=["markdown"],
                    json_filter=self.field_path,
                )
            else:
                result = await self.client.scrape(
                    self.target_url,
                    formats=["markdown", "records"],
                )
        except EdgeFetchAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (EdgeFetchConnectionError, EdgeFetchError) as err:
            raise UpdateFailed(f"EdgeFetch failed to fetch {self.target_url}: {err}") from err

        value, unit, currency, is_numeric = extract_watched_value(
            result,
            self.source_type,
            self.field_path,
        )
        return WatchedPageSnapshot(
            value=value,
            unit=unit,
            currency=currency,
            is_numeric=is_numeric,
            url=result.final_url or self.target_url,
            fetched_at=dt_util.utcnow(),
            via=result.via,
            extractor_id=result.extractor_id,
        )
