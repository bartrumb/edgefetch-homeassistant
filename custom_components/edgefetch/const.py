"""Constants for the EdgeFetch integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "edgefetch"

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
]

CONF_HUB_URL = "hub_url"
CONF_IS_ADDON = "is_addon"

CONF_MAX_RESULTS = "max_results"
CONF_DEFAULT_FORMATS = "default_formats"
CONF_DAILY_CALL_CAP = "daily_call_cap"
CONF_SEARCH_BUDGET_USD = "search_budget_usd"

DEFAULT_MAX_RESULTS = 5
DEFAULT_FORMATS: list[str] = ["markdown"]
SUPPORTED_SCRAPE_FORMATS: tuple[str, ...] = ("markdown", "records", "links", "json")

DEFAULT_DAILY_CALL_CAP = 500
MIN_DAILY_CALL_CAP = 1
MAX_DAILY_CALL_CAP = 100_000

DEFAULT_SEARCH_BUDGET_USD = 0.01
MIN_SEARCH_BUDGET_USD = 0.0
MAX_SEARCH_BUDGET_USD = 5.0

SUBENTRY_TYPE_WATCHED_PAGE = "watched_page"
CONF_SOURCE_TYPE = "source_type"
CONF_FIELD_PATH = "field_path"
CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"

SOURCE_ADAPTER_FIELD = "adapter_field"
SOURCE_RECORD_FIELD = "record_field"
SOURCE_JSON_FILTER = "json_filter"
SUPPORTED_SOURCE_TYPES: tuple[str, ...] = (
    SOURCE_ADAPTER_FIELD,
    SOURCE_RECORD_FIELD,
    SOURCE_JSON_FILTER,
)

MIN_WATCHED_SCAN_INTERVAL_MINUTES = 15
DEFAULT_WATCHED_SCAN_INTERVAL_MINUTES = 15
MAX_WATCHED_SCAN_INTERVAL_MINUTES = 1440

HUB_POLL_INTERVAL = timedelta(minutes=5)

ACTION_MARKDOWN_MAX_CHARS = 20_000
LLM_READ_PAGE_DEFAULT_MAX_CHARS = 8_000
LLM_READ_PAGE_MAX_CHARS_CAP = 20_000

SERVICE_SEARCH = "search"
SERVICE_SCRAPE = "scrape"
SERVICE_EXTRACT = "extract"
SERVICE_CATALOG = "catalog"
