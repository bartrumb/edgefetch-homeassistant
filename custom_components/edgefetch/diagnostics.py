"""Diagnostics support for EdgeFetch with secret and URL credential redaction."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_PASSWORD, CONF_TOKEN
from homeassistant.core import HomeAssistant

from . import EdgeFetchConfigEntry
from .const import SUBENTRY_TYPE_WATCHED_PAGE

REDACTED = "**REDACTED**"

TO_REDACT: frozenset[str] = frozenset(
    {
        CONF_API_KEY,
        CONF_PASSWORD,
        CONF_TOKEN,
        "access_token",
        "authorization",
        "bearer",
        "caller_key",
        "secret",
    }
)


def redact_url_credentials(raw_url: str) -> str:
    """Strip embedded `user:pass@` credentials from any HTTP(S) URL string."""
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return raw_url
    if not parsed.username and not parsed.password:
        return raw_url
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{REDACTED}@{host}"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _sanitize_urls_recursive(value: Any) -> Any:
    """Recursively scrub credentials from URL-like strings inside diagnostics."""
    if isinstance(value, str):
        if "://" in value and "@" in value:
            return redact_url_credentials(value)
        return value
    if isinstance(value, Mapping):
        return {k: _sanitize_urls_recursive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_urls_recursive(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_urls_recursive(item) for item in value]
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: EdgeFetchConfigEntry,
) -> dict[str, Any]:
    """Return redacted diagnostics for an EdgeFetch config entry."""
    runtime = entry.runtime_data
    hub_snap = runtime.hub_coordinator.data

    watched_summary: list[dict[str, Any]] = []
    for subentry in entry.get_subentries_of_type(SUBENTRY_TYPE_WATCHED_PAGE):
        coord = runtime.watched_coordinators.get(subentry.subentry_id)
        snap = coord.data if coord is not None else None
        watched_summary.append(
            {
                "subentry_id": subentry.subentry_id,
                "title": subentry.title,
                "config": dict(subentry.data),
                "last_update_success": coord.last_update_success if coord else None,
                "snapshot": (
                    {
                        "is_numeric": snap.is_numeric,
                        "unit": snap.unit,
                        "currency": snap.currency,
                        "url": snap.url,
                        "fetched_at": snap.fetched_at.isoformat(),
                        "via": snap.via,
                        "extractor_id": snap.extractor_id,
                    }
                    if snap is not None
                    else None
                ),
            }
        )

    raw_payload: dict[str, Any] = {
        "entry": {
            "title": entry.title,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "hub": {
            "hub_url": runtime.client.hub_url,
            "hub_version": runtime.hub_version,
            "adapter_count": runtime.adapter_count,
            "has_admin_read": runtime.has_admin_read,
            "connected": hub_snap.connected if hub_snap else False,
            "connected_nodes": hub_snap.connected_nodes if hub_snap else None,
            "distinct_public_ips": hub_snap.distinct_public_ips if hub_snap else 0,
            "node_ids": list(hub_snap.node_ids) if hub_snap else [],
            "daily_calls_used": runtime.call_tracker.calls_today,
            "daily_call_cap": runtime.call_tracker.daily_cap,
        },
        "watched_pages": watched_summary,
    }

    url_scrubbed = _sanitize_urls_recursive(raw_payload)
    return async_redact_data(url_scrubbed, TO_REDACT)
