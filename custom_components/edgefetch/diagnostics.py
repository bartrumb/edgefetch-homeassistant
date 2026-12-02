"""Diagnostics support for the EdgeFetch integration."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant

from . import EdgeFetchConfigEntry
from .const import CONF_HUB_URL

TO_REDACT: set[str] = {
    CONF_API_KEY,
    "api_key",
    "token",
    "caller_token",
    "authorization",
    "password",
    "secret",
}

_SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "auth",
        "key",
        "password",
        "secret",
        "sig",
        "signature",
        "token",
    }
)


def sanitize_diagnostic_url(raw_url: str) -> str:
    """Redact embedded userinfo (`user:pass@`) and secret query parameters from a URL."""
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        return REDACTED
    if not parts.scheme or not parts.netloc:
        return raw_url

    netloc = parts.netloc
    if "@" in netloc:
        host_part = netloc.rsplit("@", 1)[1]
        netloc = f"{REDACTED}:{REDACTED}@{host_part}"

    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        redacted_pairs = [
            (k, REDACTED if k.lower() in _SENSITIVE_QUERY_KEYS else v) for k, v in pairs
        ]
        query = urlencode(redacted_pairs)

    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _sanitize_nested_urls(obj: Any) -> Any:
    """Recursively sanitize URL strings in diagnostics structures."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, val in obj.items():
            if key in {CONF_URL, CONF_HUB_URL, "url", "final_url"} and isinstance(val, str):
                out[key] = sanitize_diagnostic_url(val)
            else:
                out[key] = _sanitize_nested_urls(val)
        return out
    if isinstance(obj, list):
        return [_sanitize_nested_urls(item) for item in obj]
    return obj


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: EdgeFetchConfigEntry,
) -> dict[str, Any]:
    """Return redacted diagnostics for an EdgeFetch config entry."""
    runtime = entry.runtime_data
    hub_data = runtime.hub_coordinator.data

    watched_summary: dict[str, Any] = {}
    for sub_id, coord in runtime.watched_coordinators.items():
        snap = coord.data
        watched_summary[sub_id] = {
            "source_type": coord.source_type,
            "field_path": coord.field_path,
            "url": sanitize_diagnostic_url(coord.target_url),
            "last_update_success": coord.last_update_success,
            "snapshot": (
                {
                    "value": snap.value,
                    "unit": snap.unit,
                    "currency": snap.currency,
                    "url": sanitize_diagnostic_url(snap.url),
                    "fetched_at": snap.fetched_at.isoformat(),
                    "via": snap.via,
                    "extractor_id": snap.extractor_id,
                }
                if snap is not None
                else None
            ),
        }

    raw_payload: dict[str, Any] = {
        "entry": {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "data": dict(entry.data),
            "options": dict(entry.options),
            "subentries": {
                sub_id: {
                    "subentry_type": sub.subentry_type,
                    "title": sub.title,
                    "data": dict(sub.data),
                }
                for sub_id, sub in entry.subentries.items()
            },
        },
        "hub": {
            "connected": hub_data.connected,
            "version": runtime.hub_version or hub_data.version,
            "adapter_count": runtime.adapter_count,
            "has_admin_read": runtime.has_admin_read,
            "connected_nodes": hub_data.connected_nodes,
            "distinct_public_ips": hub_data.distinct_public_ips,
            "node_ids": hub_data.node_ids,
        },
        "watched_pages": watched_summary,
    }

    sanitized = _sanitize_nested_urls(raw_payload)
    return async_redact_data(sanitized, TO_REDACT)
