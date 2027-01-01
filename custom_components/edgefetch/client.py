"""Async HTTP client for the EdgeFetch Hub API."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .exceptions import (
    EdgeFetchAuthError,
    EdgeFetchConnectionError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
)
from .models import (
    AgentNodeInfo,
    AgentsStatus,
    CapabilitiesStatus,
    CatalogFields,
    CatalogPlatform,
    CatalogResult,
    ExtractChunk,
    ExtractItem,
    ExtractResult,
    HealthStatus,
    InteractAction,
    InteractResult,
    RenderMode,
    ScrapeFormat,
    ScrapeResult,
    SearchDetail,
    SearchHit,
    SearchMode,
    SearchResult,
    SearchTimeRange,
    VisibilityMode,
)

DEFAULT_TIMEOUT_SECONDS = 45.0


def _normalize_hub_url(hub_url: str) -> str:
    cleaned = hub_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise EdgeFetchError(
            "hub_url must be a valid http:// or https:// base URL",
            code="invalid_hub_url",
        )
    if parsed.username or parsed.password:
        raise EdgeFetchError(
            "hub_url must not embed credentials; pass api_key instead",
            code="invalid_hub_url",
        )
    # Request paths are appended to the base, so a query or fragment would swallow them.
    if "?" in cleaned or "#" in cleaned:
        raise EdgeFetchError(
            "hub_url must not carry a query string or fragment",
            code="invalid_hub_url",
        )
    return cleaned


def _parse_retry_after(headers: Mapping[str, str], body: dict[str, Any]) -> float | None:
    raw_hdr = headers.get("Retry-After") or headers.get("retry-after")
    if raw_hdr:
        try:
            val = float(raw_hdr.strip())
            if val >= 0:
                return val
        except ValueError:
            pass
    body_ra = body.get("retryAfter") or body.get("retry_after")
    if isinstance(body_ra, int | float) and not isinstance(body_ra, bool):
        return float(body_ra)
    if isinstance(body_ra, str):
        try:
            return float(body_ra.strip())
        except ValueError:
            return None
    return None


def _as_str(val: Any) -> str | None:
    return val if isinstance(val, str) and val != "" else None


def _as_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return None


def _as_float(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int | float):
        return float(val)
    return None


class EdgeFetchClient:
    """Thin async client for an EdgeFetch Hub (`aiohttp.ClientSession` injected by caller)."""

    def __init__(
        self,
        hub_url: str,
        api_key: str,
        session: aiohttp.ClientSession,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = "edgefetch-homeassistant/0.1.0",
    ) -> None:
        self._hub_url = _normalize_hub_url(hub_url)
        self._api_key = api_key.strip()
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._user_agent = user_agent

    @property
    def hub_url(self) -> str:
        """Normalized base URL of the EdgeFetch Hub."""
        return self._hub_url

    def __repr__(self) -> str:
        return f"EdgeFetchClient(hub_url={self._hub_url!r})"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], Mapping[str, str], int]:
        url = f"{self._hub_url}{path}"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": self._user_agent,
        }
        if authenticated:
            if not self._api_key:
                raise EdgeFetchAuthError(
                    "Caller API key is required for authenticated EdgeFetch endpoints",
                    status=401,
                    code="missing_api_key",
                )
            headers["Authorization"] = f"Bearer {self._api_key}"

        try:
            async with self._session.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=self._timeout,
                allow_redirects=False,
            ) as resp:
                status = resp.status
                resp_headers = resp.headers
                try:
                    data = await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    text = await resp.text()
                    data = {"ok": False, "message": text[:500]} if text else {}
        except TimeoutError as exc:
            raise EdgeFetchConnectionError(
                f"Timed out connecting to EdgeFetch Hub at {self._hub_url}"
            ) from exc
        except aiohttp.ClientError as exc:
            raise EdgeFetchConnectionError(
                f"Failed to connect to EdgeFetch Hub at {self._hub_url}"
            ) from exc
        except asyncio.CancelledError:
            raise

        body: dict[str, Any] = data if isinstance(data, dict) else {"data": data}
        if 200 <= status < 300:
            return body, resp_headers, status

        self._raise_for_error(status, body, resp_headers)
        raise AssertionError("unreachable")  # pragma: no cover

    def _raise_for_error(
        self,
        status: int,
        body: dict[str, Any],
        headers: Mapping[str, str],
    ) -> None:
        code = _as_str(body.get("error")) or _as_str(body.get("outcome")) or f"http_{status}"
        message = (
            _as_str(body.get("message"))
            or _as_str(body.get("problem"))
            or f"EdgeFetch Hub returned HTTP {status} ({code})"
        )
        retryable = bool(body.get("retryable", status in {429, 502, 503, 504}))

        if status in {401, 403} or code in {"unauthorized", "insufficient_scope", "forbidden"}:
            req_scope = _as_str(body.get("required")) or _as_str(body.get("requiredScope"))
            raise EdgeFetchAuthError(
                message,
                status=status,
                code=code,
                required_scope=req_scope,
                details=body,
            )

        if status == 429 or code == "rate_limited":
            raise EdgeFetchRateLimitError(
                message,
                retry_after=_parse_retry_after(headers, body),
                code=code,
                details=body,
            )

        if status in {502, 504}:
            raise EdgeFetchConnectionError(
                message,
                status=status,
                code=code,
                details=body,
            )

        raise EdgeFetchError(
            message,
            status=status,
            code=code,
            retryable=retryable,
            details=body,
        )

    async def health(self) -> HealthStatus:
        """Check Hub liveness via `GET /health` (unauthenticated)."""
        body, _, _ = await self._request("GET", "/health", authenticated=False)
        return HealthStatus(
            ok=bool(body.get("ok", False)),
            version=_as_str(body.get("version")),
            hub_id=_as_str(body.get("hubId")) or _as_str(body.get("id")),
            connected_agents=_as_int(body.get("connectedAgents")),
            pack_seq=_as_int(body.get("packSeq")),
            pack_expired=bool(body.get("packExpired", False)),
            raw=body,
        )

    async def openapi_origin(self) -> str | None:
        """Return the canonical Hub server origin from `GET /openapi.json` if advertised."""
        body, _, _ = await self._request("GET", "/openapi.json", authenticated=False)
        servers = body.get("servers")
        if isinstance(servers, list):
            for srv in servers:
                if isinstance(srv, dict):
                    url = _as_str(srv.get("url"))
                    if url:
                        return url.rstrip("/")
        return None

    async def capabilities(self) -> CapabilitiesStatus:
        """Validate authentication and read Hub capabilities via `GET /v1/capabilities`."""
        body, _, _ = await self._request("GET", "/v1/capabilities", authenticated=True)
        adapters_val = body.get("adapters")
        adapter_count = _as_int(body.get("adapterCount"))
        if adapter_count is None and isinstance(adapters_val, dict):
            adapter_count = _as_int(adapters_val.get("count")) or _as_int(adapters_val.get("total"))
        return CapabilitiesStatus(
            ok=bool(body.get("ok", True)),
            version=_as_str(body.get("version")),
            public_origin=_as_str(body.get("publicOrigin")) or _as_str(body.get("origin")),
            adapter_count=adapter_count,
            raw=body,
        )

    async def scrape(
        self,
        url: str,
        formats: Sequence[ScrapeFormat] | None = None,
        json_filter: str | None = None,
        query: str | None = None,
        *,
        json_schema: dict[str, Any] | None = None,
        json_prompt: str | None = None,
        render_mode: RenderMode | None = None,
        max_chars: int | None = None,
        max_age_ms: int | None = None,
        only_main_content: bool | None = None,
        include_images: bool | None = None,
        visibility: VisibilityMode | None = None,
    ) -> ScrapeResult:
        """Scrape a public HTTPS URL via `POST /v1/scrape`."""
        payload: dict[str, Any] = {"url": url}
        if formats is not None:
            normalized_formats: list[Any] = []
            for item in formats:
                if item == "json" and (json_schema is not None or json_prompt is not None):
                    spec: dict[str, Any] = {"type": "json"}
                    if json_schema is not None:
                        spec["schema"] = json_schema
                    if json_prompt is not None:
                        spec["prompt"] = json_prompt
                    normalized_formats.append(spec)
                elif item == "json":
                    normalized_formats.append({"type": "json"})
                else:
                    normalized_formats.append(item)
            payload["formats"] = normalized_formats
        elif json_schema is not None or json_prompt is not None:
            spec = {"type": "json"}
            if json_schema is not None:
                spec["schema"] = json_schema
            if json_prompt is not None:
                spec["prompt"] = json_prompt
            payload["formats"] = ["markdown", spec]

        if json_filter is not None:
            payload["jsonFilter"] = json_filter
        if query is not None:
            payload["query"] = query
        if render_mode is not None:
            payload["renderMode"] = render_mode
        if max_chars is not None:
            payload["maxChars"] = max_chars
        if max_age_ms is not None:
            payload["maxAgeMs"] = max_age_ms
        if only_main_content is not None:
            payload["onlyMainContent"] = only_main_content
        if include_images is not None:
            payload["includeImages"] = include_images
        if visibility is not None:
            payload["visibility"] = visibility

        body, resp_headers, status = await self._request("POST", "/v1/scrape", json_body=payload)
        raw_records = body.get("records")
        records = (
            [r for r in raw_records if isinstance(r, dict)] if isinstance(raw_records, list) else []
        )
        raw_links = body.get("links")
        links = [x for x in raw_links if isinstance(x, str)] if isinstance(raw_links, list) else []
        raw_meta = body.get("metadata")
        metadata = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        json_val = body.get("json")
        json_data: dict[str, Any] | list[Any] | None = (
            json_val if isinstance(json_val, dict | list) else None
        )
        via = _as_str(body.get("via")) or _as_str(resp_headers.get("X-Crawler-Via"))

        return ScrapeResult(
            ok=bool(body.get("ok", True)),
            url=_as_str(body.get("url")) or url,
            final_url=_as_str(body.get("finalUrl")) or _as_str(body.get("url")) or url,
            status=_as_int(body.get("status")) or status,
            via=via,
            cached=bool(body.get("cached", False)),
            rendered=bool(body.get("rendered", False)),
            extractor_id=_as_str(body.get("extractorId")),
            content_state=_as_str(body.get("contentState")),
            title=_as_str(body.get("title")) or _as_str(metadata.get("title")),
            description=_as_str(body.get("description")) or _as_str(metadata.get("description")),
            markdown=body.get("markdown") if isinstance(body.get("markdown"), str) else None,
            records=records,
            links=links,
            json_data=json_data,
            metadata=metadata,
            truncated=bool(body.get("truncated", False)),
            next_offset=_as_int(body.get("nextOffset")),
            artifact_id=_as_str(body.get("markdownArtifactId")) or _as_str(body.get("artifactId")),
            raw=body,
        )

    async def search(
        self,
        query: str,
        max_results: int = 5,
        time_range: SearchTimeRange | None = None,
        detail: SearchDetail = "standard",
        *,
        budget_usd: float | None = None,
        include_domains: Sequence[str] | None = None,
        exclude_domains: Sequence[str] | None = None,
        include_raw_content: bool | None = None,
        mode: SearchMode | None = None,
        visibility: VisibilityMode | None = None,
    ) -> SearchResult:
        """Search the web and optional collections via `POST /v1/search`."""
        payload: dict[str, Any] = {
            "query": query,
            "maxResults": max_results,
            "detail": detail,
        }
        if time_range is not None:
            payload["timeRange"] = time_range
        if budget_usd is not None:
            payload["budgetUsd"] = float(budget_usd)
        if include_domains is not None:
            payload["includeDomains"] = list(include_domains)
        if exclude_domains is not None:
            payload["excludeDomains"] = list(exclude_domains)
        if include_raw_content is not None:
            payload["includeRawContent"] = include_raw_content
        if mode is not None:
            payload["mode"] = mode
        if visibility is not None:
            payload["visibility"] = visibility

        body, _, _ = await self._request("POST", "/v1/search", json_body=payload)
        hits: list[SearchHit] = []
        raw_results = body.get("results")
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                snippet = _as_str(item.get("snippet")) or _as_str(item.get("description")) or ""
                hits.append(
                    SearchHit(
                        title=_as_str(item.get("title")) or (_as_str(item.get("url")) or ""),
                        url=_as_str(item.get("url")) or "",
                        snippet=snippet,
                        description=_as_str(item.get("description")),
                        score=_as_float(item.get("score")),
                        published_date=_as_str(item.get("publishedDate"))
                        or _as_str(item.get("date")),
                        markdown=_as_str(item.get("markdown")),
                        raw=item,
                    )
                )

        return SearchResult(
            ok=bool(body.get("ok", True)),
            query=_as_str(body.get("query")) or query,
            results=hits,
            provider=_as_str(body.get("provider")),
            cached=bool(body.get("cached", False)),
            raw=body,
        )

    async def extract(
        self,
        urls: Sequence[str],
        query: str | None = None,
        *,
        chunks_per_source: int | None = None,
        json_filter: str | None = None,
        include_raw_content: bool | None = None,
        render_mode: RenderMode | None = None,
        max_age_ms: int | None = None,
        visibility: VisibilityMode | None = None,
    ) -> ExtractResult:
        """Extract BM25 query-ranked passages from 1..20 URLs via `POST /v1/extract`."""
        payload: dict[str, Any] = {"urls": list(urls)}
        if query is not None:
            payload["query"] = query
        if chunks_per_source is not None:
            payload["chunksPerSource"] = chunks_per_source
        if json_filter is not None:
            payload["jsonFilter"] = json_filter
        if include_raw_content is not None:
            payload["includeRawContent"] = include_raw_content
        if render_mode is not None:
            payload["renderMode"] = render_mode
        if max_age_ms is not None:
            payload["maxAgeMs"] = max_age_ms
        if visibility is not None:
            payload["visibility"] = visibility

        body, resp_headers, _ = await self._request("POST", "/v1/extract", json_body=payload)
        items: list[ExtractItem] = []
        raw_results = body.get("results")
        if isinstance(raw_results, list):
            for entry in raw_results:
                if not isinstance(entry, dict):
                    continue
                chunks: list[ExtractChunk] = []
                raw_chunks = entry.get("chunks")
                if isinstance(raw_chunks, list):
                    for idx, ch in enumerate(raw_chunks):
                        if not isinstance(ch, dict):
                            continue
                        chunks.append(
                            ExtractChunk(
                                ordinal=_as_int(ch.get("ordinal")) or idx,
                                text=_as_str(ch.get("text")) or "",
                                heading=_as_str(ch.get("heading")),
                                score=_as_float(ch.get("score")),
                                raw=ch,
                            )
                        )
                items.append(
                    ExtractItem(
                        url=_as_str(entry.get("url")) or "",
                        status=_as_int(entry.get("status")) or 200,
                        final_url=_as_str(entry.get("finalUrl")),
                        title=_as_str(entry.get("title")),
                        extractor_id=_as_str(entry.get("extractorId")),
                        cached=bool(entry.get("cached", False)),
                        no_relevant_match=bool(entry.get("noRelevantMatch", False)),
                        score=_as_float(entry.get("score")),
                        chunks=chunks,
                        raw_content=_as_str(entry.get("rawContent")),
                        raw=entry,
                    )
                )

        raw_failed = body.get("failedResults")
        failed = (
            [f for f in raw_failed if isinstance(f, dict)] if isinstance(raw_failed, list) else []
        )
        return ExtractResult(
            ok=bool(body.get("ok", True)),
            results=items,
            failed_results=failed,
            query=_as_str(body.get("query")) or query,
            via=_as_str(resp_headers.get("X-Crawler-Via")),
            raw=body,
        )

    async def catalog(
        self,
        url: str | None = None,
        *,
        catalog_id: str | None = None,
        platform: CatalogPlatform | None = None,
        collection: str | None = None,
        fields: CatalogFields | None = None,
        max_pages: int | None = None,
        pause_ms: int | None = None,
        sync: bool | None = None,
        offset: int | None = None,
        limit: int | None = None,
        vendor: str | Sequence[str] | None = None,
        product_type: str | Sequence[str] | None = None,
        available_only: bool | None = None,
        query: str | None = None,
    ) -> CatalogResult:
        """Extract or page a Shopify / WooCommerce storefront catalog via `POST /v1/catalog`."""
        payload: dict[str, Any] = {}
        if url is not None:
            payload["url"] = url
        if catalog_id is not None:
            payload["catalogId"] = catalog_id
        if platform is not None:
            payload["platform"] = platform
        if collection is not None:
            payload["collection"] = collection
        if fields is not None:
            payload["fields"] = fields
        if max_pages is not None:
            payload["maxPages"] = max_pages
        if pause_ms is not None:
            payload["pauseMs"] = pause_ms
        if sync is not None:
            payload["sync"] = sync
        if offset is not None:
            payload["offset"] = offset
        if limit is not None:
            payload["limit"] = limit
        if vendor is not None:
            payload["vendor"] = vendor if isinstance(vendor, str) else list(vendor)
        if product_type is not None:
            payload["productType"] = (
                product_type if isinstance(product_type, str) else list(product_type)
            )
        if available_only is not None:
            payload["availableOnly"] = available_only
        if query is not None:
            payload["query"] = query

        body, _, _ = await self._request("POST", "/v1/catalog", json_body=payload)
        raw_records = body.get("records")
        records = (
            [r for r in raw_records if isinstance(r, dict)] if isinstance(raw_records, list) else []
        )
        raw_diff = body.get("diff")
        diff = dict(raw_diff) if isinstance(raw_diff, dict) else None
        return CatalogResult(
            ok=bool(body.get("ok", True)),
            catalog_id=_as_str(body.get("catalogId")),
            status=_as_str(body.get("status")),
            platform=_as_str(body.get("platform")),
            origin=_as_str(body.get("origin")),
            products=_as_int(body.get("products")) or _as_int(body.get("totalProducts")),
            variants=_as_int(body.get("variants")),
            records=records,
            diff=diff,
            has_more=bool(body.get("hasMore", False)),
            raw=body,
        )

    async def agents(self) -> AgentsStatus:
        """List connected worker nodes via `GET /agents` (requires `admin-read` scope)."""
        body, _, _ = await self._request("GET", "/agents", authenticated=True)
        nodes: list[AgentNodeInfo] = []
        raw_agents = body.get("agents")
        if isinstance(raw_agents, list):
            for entry in raw_agents:
                if not isinstance(entry, dict):
                    continue
                raw_caps = entry.get("capabilities")
                caps = (
                    [c for c in raw_caps if isinstance(c, str)]
                    if isinstance(raw_caps, list)
                    else []
                )
                nodes.append(
                    AgentNodeInfo(
                        site_id=_as_str(entry.get("siteId")) or _as_str(entry.get("id")) or "",
                        arch=_as_str(entry.get("arch")),
                        version=_as_str(entry.get("version")),
                        capabilities=caps,
                        jobs_ok=_as_int(entry.get("jobsOk")) or 0,
                        jobs_err=_as_int(entry.get("jobsErr")) or 0,
                        last_job_at=_as_int(entry.get("lastJobAt")),
                        raw=entry,
                    )
                )

        connected = _as_int(body.get("connected"))
        if connected is None:
            connected = len(nodes)
        return AgentsStatus(
            connected=connected,
            distinct_public_ips=_as_int(body.get("distinctPublicIps")) or 0,
            tracker_list_version=_as_str(body.get("trackerListVersion")),
            agents=nodes,
            raw=body,
        )

    async def interact(
        self,
        url: str | None = None,
        *,
        actions: Sequence[InteractAction | Mapping[str, Any]] | None = None,
        session_id: str | None = None,
        keep_session: bool | None = None,
        close_session: bool | None = None,
        include_screenshots: bool | None = None,
        visibility: VisibilityMode | None = None,
    ) -> InteractResult:
        """Drive a sandboxed headless browser session via `POST /v1/interact`."""
        payload: dict[str, Any] = {}
        if url is not None:
            payload["url"] = url
        if actions is not None:
            payload["actions"] = [dict(a) for a in actions]
        if session_id is not None:
            payload["sessionId"] = session_id
        if keep_session is not None:
            payload["keepSession"] = keep_session
        if close_session is not None:
            payload["closeSession"] = close_session
        if include_screenshots is not None:
            payload["includeScreenshots"] = include_screenshots
        if visibility is not None:
            payload["visibility"] = visibility

        body, _, _ = await self._request("POST", "/v1/interact", json_body=payload)
        raw_actions = body.get("actions")
        act_list = (
            [a for a in raw_actions if isinstance(a, dict)] if isinstance(raw_actions, list) else []
        )
        raw_shots = body.get("actionScreenshots")
        shots = [s for s in raw_shots if isinstance(s, str)] if isinstance(raw_shots, list) else []
        return InteractResult(
            ok=bool(body.get("ok", True)),
            session_id=_as_str(body.get("sessionId")),
            closed=bool(body.get("closed", False)),
            final_url=_as_str(body.get("finalUrl")),
            markdown=body.get("markdown") if isinstance(body.get("markdown"), str) else None,
            actions=act_list,
            action_screenshots=shots,
            pack_seq=_as_int(body.get("packSeq")),
            raw=body,
        )
