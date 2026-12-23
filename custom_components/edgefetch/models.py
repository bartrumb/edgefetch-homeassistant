"""Typed data models matching the EdgeFetch OpenAPI 3.1 schema."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

type SearchTimeRange = Literal["day", "week", "month", "year"]
type SearchDetail = Literal["compact", "standard", "full"]
type SearchMode = Literal["waterfall", "rrf", "serper"]
type RenderMode = Literal["off", "auto", "always", "browser"]
type VisibilityMode = Literal["public", "private"]
type CatalogPlatform = Literal["auto", "shopify", "woocommerce"]
type CatalogFields = Literal["full", "lean"]
type InteractActionType = Literal[
    "observe",
    "click",
    "fill",
    "type",
    "press",
    "wait",
    "scroll",
    "select",
    "hover",
    "navigate",
]


class InteractAction(TypedDict, total=False):
    """Browser interaction action item for `POST /v1/interact`."""

    type: InteractActionType
    selector: str
    ref: int
    value: str
    key: str
    url: str
    waitMs: int


class JsonFormatSpec(TypedDict, total=False):
    """Object-form `formats` item for `{ "type": "json", ... }` in `POST /v1/scrape`."""

    type: Literal["json"]
    prompt: str
    schema: dict[str, Any]


type ScrapeFormat = str | JsonFormatSpec


@dataclass(slots=True, frozen=True)
class HealthStatus:
    """Response from `GET /health`."""

    ok: bool
    version: str | None = None
    hub_id: str | None = None
    connected_agents: int | None = None
    pack_seq: int | None = None
    pack_expired: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class CapabilitiesStatus:
    """Response from `GET /v1/capabilities`."""

    ok: bool
    version: str | None = None
    public_origin: str | None = None
    adapter_count: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class ScrapeResult:
    """Response from `POST /v1/scrape`."""

    ok: bool
    url: str
    final_url: str
    status: int
    via: str | None = None
    cached: bool = False
    rendered: bool = False
    extractor_id: str | None = None
    content_state: str | None = None
    title: str | None = None
    description: str | None = None
    markdown: str | None = None
    records: list[dict[str, Any]] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    json_data: dict[str, Any] | list[Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    truncated: bool = False
    next_offset: int | None = None
    artifact_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class SearchHit:
    """Single search hit from `POST /v1/search`."""

    title: str
    url: str
    snippet: str = ""
    description: str | None = None
    score: float | None = None
    published_date: str | None = None
    markdown: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class SearchResult:
    """Response from `POST /v1/search`."""

    ok: bool
    query: str
    results: list[SearchHit] = field(default_factory=list)
    provider: str | None = None
    cached: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class ExtractChunk:
    """Ranked BM25 passage chunk inside an `ExtractItem`."""

    ordinal: int
    text: str
    heading: str | None = None
    score: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class ExtractItem:
    """Per-URL passage extraction item from `POST /v1/extract`."""

    url: str
    status: int
    final_url: str | None = None
    title: str | None = None
    extractor_id: str | None = None
    cached: bool = False
    no_relevant_match: bool = False
    score: float | None = None
    chunks: list[ExtractChunk] = field(default_factory=list)
    raw_content: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class ExtractResult:
    """Response from `POST /v1/extract`."""

    ok: bool
    results: list[ExtractItem] = field(default_factory=list)
    failed_results: list[dict[str, Any]] = field(default_factory=list)
    query: str | None = None
    via: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class CatalogResult:
    """Response from `POST /v1/catalog`."""

    ok: bool
    catalog_id: str | None = None
    status: str | None = None
    platform: str | None = None
    origin: str | None = None
    products: int | None = None
    variants: int | None = None
    records: list[dict[str, Any]] = field(default_factory=list)
    diff: dict[str, Any] | None = None
    has_more: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class AgentNodeInfo:
    """Connected worker node entry from `GET /agents`."""

    site_id: str
    arch: str | None = None
    version: str | None = None
    capabilities: list[str] = field(default_factory=list)
    jobs_ok: int = 0
    jobs_err: int = 0
    last_job_at: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class AgentsStatus:
    """Response from `GET /agents`."""

    connected: int
    distinct_public_ips: int = 0
    tracker_list_version: str | None = None
    agents: list[AgentNodeInfo] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class InteractResult:
    """Response from `POST /v1/interact`."""

    ok: bool
    session_id: str | None = None
    closed: bool = False
    final_url: str | None = None
    markdown: str | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    action_screenshots: list[str] = field(default_factory=list)
    pack_seq: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)
