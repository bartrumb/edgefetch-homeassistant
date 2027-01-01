"""Unit tests for EdgeFetchClient using OpenAPI 3.1 response fixtures (no live calls)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from aresponses import ResponsesMockServer

from custom_components.edgefetch import (
    EdgeFetchAuthError,
    EdgeFetchClient,
    EdgeFetchConnectionError,
    EdgeFetchError,
    EdgeFetchRateLimitError,
)

HOST = "hub.example.com"
HUB = f"https://{HOST}"
CALLER_KEY = "ef_home_example_secret_12345"

pytestmark = pytest.mark.usefixtures("socket_enabled")


async def test_client_url_validation_and_redacted_repr() -> None:
    async with aiohttp.ClientSession() as session:
        with pytest.raises(EdgeFetchError) as exc_info:
            EdgeFetchClient("ftp://hub.example.com", CALLER_KEY, session)
        assert exc_info.value.code == "invalid_hub_url"

        with pytest.raises(EdgeFetchError):
            EdgeFetchClient("https://user:pass@hub.example.com", CALLER_KEY, session)

        client = EdgeFetchClient(f"{HUB}/", CALLER_KEY, session)
        assert client.hub_url == HUB
        assert CALLER_KEY not in repr(client)


@pytest.mark.parametrize(
    "hub_url",
    [
        f"{HUB}/?x=1",
        f"{HUB}?x=1",
        f"{HUB}/base?next=",
        f"{HUB}/?",
        f"{HUB}#frag",
        f"{HUB}/base/#",
    ],
)
async def test_client_rejects_hub_url_with_query_or_fragment(hub_url: str) -> None:
    async with aiohttp.ClientSession() as session:
        with pytest.raises(EdgeFetchError) as exc_info:
            EdgeFetchClient(hub_url, CALLER_KEY, session)
        assert exc_info.value.code == "invalid_hub_url"


async def test_client_keeps_base_path_when_building_request_urls(
    aresponses: ResponsesMockServer,
) -> None:
    aresponses.add(
        HOST,
        "/base/v1/capabilities",
        "GET",
        aresponses.Response(
            status=200,
            text=json.dumps({"ok": True}),
            headers={"Content-Type": "application/json"},
        ),
    )
    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(f"{HUB}/base/", CALLER_KEY, session)
        assert client.hub_url == f"{HUB}/base"
        await client.capabilities()
    aresponses.assert_plan_strictly_followed()


async def test_health_and_capabilities(aresponses: ResponsesMockServer) -> None:
    seen_headers: list[dict[str, str]] = []

    async def handle_health(request: web.Request) -> web.Response:
        seen_headers.append(dict(request.headers))
        return aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"ok": True, "version": "2.8.42", "hubId": "hub-main"}),
        )

    async def handle_caps(request: web.Request) -> web.Response:
        seen_headers.append(dict(request.headers))
        return aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": True,
                    "version": "2.8.42",
                    "publicOrigin": HUB,
                    "adapters": {"count": 491},
                }
            ),
        )

    aresponses.add(HOST, "/health", "GET", handle_health)
    aresponses.add(HOST, "/v1/capabilities", "GET", handle_caps)

    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        health = await client.health()
        assert health.ok is True
        assert health.version == "2.8.42"
        assert health.hub_id == "hub-main"
        assert "Authorization" not in seen_headers[0]
        assert seen_headers[0]["User-Agent"] == "edgefetch-homeassistant/0.1.0"

        caps = await client.capabilities()
        assert caps.ok is True
        assert caps.public_origin == HUB
        assert caps.adapter_count == 491
        assert seen_headers[1]["Authorization"] == f"Bearer {CALLER_KEY}"


async def test_scrape_markdown_records_links_and_json_formats(
    aresponses: ResponsesMockServer,
) -> None:
    captured_body: dict[str, Any] = {}

    async def handle_scrape(request: web.Request) -> web.Response:
        captured_body.update(await request.json())
        return aresponses.Response(
            status=200,
            headers={
                "Content-Type": "application/json",
                "X-Crawler-Via": "agent:site-arm64",
            },
            text=json.dumps(
                {
                    "ok": True,
                    "url": "https://shop.example.com/collections/shoes",
                    "finalUrl": "https://shop.example.com/collections/shoes",
                    "status": 200,
                    "cached": False,
                    "rendered": False,
                    "extractorId": "shopify",
                    "contentState": "active",
                    "title": "Running Shoes",
                    "description": "Lightweight daily trainers",
                    "markdown": "# Running Shoes\n\n- Wool Strider ($110)",
                    "records": [
                        {
                            "title": "Wool Strider",
                            "price": "$110",
                            "fields": {"color": "Natural Black"},
                        }
                    ],
                    "links": ["https://shop.example.com/products/wool-strider"],
                    "json": {"featured": "Wool Strider"},
                    "metadata": {"title": "Running Shoes", "wordCount": 12},
                    "truncated": True,
                    "nextOffset": 20000,
                    "markdownArtifactId": "sha256_abc",
                }
            ),
        )

    aresponses.add(HOST, "/v1/scrape", "POST", handle_scrape)

    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        res = await client.scrape(
            "https://shop.example.com/collections/shoes",
            formats=["markdown", "records", "links", "json"],
            json_filter='price="$110"',
            query="wool strider",
            json_schema={"type": "object", "properties": {"featured": {"type": "string"}}},
            json_prompt="Pick featured shoe",
            render_mode="auto",
            max_chars=20000,
            max_age_ms=60000,
            only_main_content=True,
            include_images=False,
            visibility="private",
        )

        assert res.ok is True
        assert res.via == "agent:site-arm64"
        assert res.extractor_id == "shopify"
        assert res.title == "Running Shoes"
        assert res.records[0]["fields"]["color"] == "Natural Black"
        assert res.links == ["https://shop.example.com/products/wool-strider"]
        assert res.json_data == {"featured": "Wool Strider"}
        assert res.truncated is True
        assert res.next_offset == 20000
        assert res.artifact_id == "sha256_abc"

        assert captured_body["formats"] == [
            "markdown",
            "records",
            "links",
            {
                "type": "json",
                "prompt": "Pick featured shoe",
                "schema": {"type": "object", "properties": {"featured": {"type": "string"}}},
            },
        ]
        assert captured_body["jsonFilter"] == 'price="$110"'
        assert captured_body["query"] == "wool strider"
        assert captured_body["maxChars"] == 20000


async def test_scrape_plain_json_string_and_schema_shortcut(
    aresponses: ResponsesMockServer,
) -> None:
    sent_bodies: list[dict[str, Any]] = []

    async def handle_scrape(request: web.Request) -> web.Response:
        sent_bodies.append(await request.json())
        return aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {"ok": True, "url": "https://a.example.com", "status": 200, "json": {}}
            ),
        )

    aresponses.add(HOST, "/v1/scrape", "POST", handle_scrape)
    aresponses.add(HOST, "/v1/scrape", "POST", handle_scrape)

    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        await client.scrape("https://a.example.com", formats=["json"])
        assert sent_bodies[0]["formats"] == [{"type": "json"}]

        await client.scrape(
            "https://a.example.com",
            json_prompt="Extract price",
            json_schema={"type": "object"},
        )
        assert sent_bodies[1]["formats"] == [
            "markdown",
            {"type": "json", "prompt": "Extract price", "schema": {"type": "object"}},
        ]


async def test_search_extract_catalog_and_agents(aresponses: ResponsesMockServer) -> None:
    aresponses.add(
        HOST,
        "/v1/search",
        "POST",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": True,
                    "query": "matter bridge",
                    "provider": "rrf",
                    "results": [
                        {
                            "title": "Matter Integration Docs",
                            "url": "https://docs.example.com/matter",
                            "snippet": "Connect Matter devices locally.",
                            "score": 0.94,
                        }
                    ],
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/extract",
        "POST",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json", "X-Crawler-Via": "agent:site-x86"},
            text=json.dumps(
                {
                    "ok": True,
                    "query": "thread border router",
                    "results": [
                        {
                            "url": "https://docs.example.com/matter",
                            "status": 200,
                            "title": "Matter Docs",
                            "score": 4.2,
                            "chunks": [
                                {
                                    "ordinal": 0,
                                    "heading": "Thread Border Router",
                                    "text": "Use an OpenThread border router.",
                                    "score": 4.2,
                                }
                            ],
                        }
                    ],
                    "failedResults": [],
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/catalog",
        "POST",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": True,
                    "catalogId": "cat_123",
                    "status": "completed",
                    "platform": "shopify",
                    "origin": "https://shop.example.com",
                    "products": 42.0,
                    "variants": 120,
                    "records": [{"title": "Kettle", "priceMin": 29.0}],
                    "diff": {"added": 1, "changed": 0, "removed": 0},
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/agents",
        "GET",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "distinctPublicIps": 2,
                    "trackerListVersion": "2026.12",
                    "agents": [
                        {
                            "siteId": "site-arm64",
                            "arch": "arm64",
                            "version": "v2.8.42",
                            "capabilities": ["artifacts-v1", "browser-v1", "pdf-v1"],
                            "jobsOk": 15,
                            "jobsErr": 0,
                        },
                        {
                            "siteId": "site-x86",
                            "arch": "amd64",
                            "version": "v2.8.42",
                            "capabilities": ["artifacts-v1", "browser-v1"],
                            "jobsOk": 14,
                            "jobsErr": 1,
                        },
                    ],
                }
            ),
        ),
    )

    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)

        sr = await client.search(
            "matter bridge",
            max_results=5,
            time_range="month",
            detail="compact",
            budget_usd=0.005,
            include_domains=["docs.example.com"],
            exclude_domains=["spam.example.com"],
            include_raw_content=False,
            mode="rrf",
            visibility="private",
        )
        assert len(sr.results) == 1
        assert sr.results[0].title == "Matter Integration Docs"
        assert sr.results[0].score == 0.94

        ex = await client.extract(
            ["https://docs.example.com/matter"],
            query="thread border router",
            chunks_per_source=2,
            json_filter="score>1",
            include_raw_content=False,
            render_mode="off",
            max_age_ms=30000,
            visibility="private",
        )
        assert ex.ok is True
        assert ex.via == "agent:site-x86"
        assert ex.results[0].chunks[0].heading == "Thread Border Router"

        cat = await client.catalog(
            "https://shop.example.com",
            catalog_id="cat_123",
            platform="shopify",
            collection="featured",
            fields="lean",
            max_pages=2,
            pause_ms=1000,
            sync=True,
            offset=0,
            limit=25,
            vendor=["Acme"],
            product_type="Hardware",
            available_only=True,
            query="kettle",
        )
        assert cat.catalog_id == "cat_123"
        assert cat.products == 42
        assert cat.diff == {"added": 1, "changed": 0, "removed": 0}

        ag = await client.agents()
        assert ag.connected == 2
        assert ag.distinct_public_ips == 2
        assert ag.agents[0].site_id == "site-arm64"
        assert "browser-v1" in ag.agents[0].capabilities


async def test_error_mapping_for_hub_codes_and_transport_failures(
    aresponses: ResponsesMockServer,
) -> None:
    aresponses.add(
        HOST,
        "/v1/capabilities",
        "GET",
        aresponses.Response(
            status=401,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"ok": False, "error": "unauthorized", "message": "Invalid token"}),
        ),
    )
    aresponses.add(
        HOST,
        "/agents",
        "GET",
        aresponses.Response(
            status=403,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": False,
                    "error": "insufficient_scope",
                    "required": "admin-read",
                    "message": "Caller key lacks admin-read scope",
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/scrape",
        "POST",
        aresponses.Response(
            status=400,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": False,
                    "error": "invalid_url",
                    "message": "Target must be public https://",
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/scrape",
        "POST",
        aresponses.Response(
            status=422,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"ok": False, "outcome": "empty_spa_shell", "problem": "Unrendered"}),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/scrape",
        "POST",
        aresponses.Response(
            status=503,
            headers={"Content-Type": "text/plain"},
            text=json.dumps({"ok": False, "error": "hub_unavailable", "retryable": True}),
        ),
    )
    aresponses.add(
        HOST,
        "/health",
        "GET",
        aresponses.Response(status=502, headers={"Content-Type": "text/plain"}, text="Bad Gateway"),
    )
    aresponses.add(
        HOST,
        "/v1/search",
        "POST",
        aresponses.Response(
            status=429,
            headers={"Content-Type": "application/json", "Retry-After": "12"},
            text=json.dumps({"ok": False, "error": "rate_limited", "message": "Slow down"}),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/search",
        "POST",
        aresponses.Response(
            status=429,
            headers={"Content-Type": "application/json", "Retry-After": "not-a-float"},
            text=json.dumps({"ok": False, "error": "rate_limited", "retryAfter": "7.5"}),
        ),
    )

    async with aiohttp.ClientSession() as session:
        empty_key_client = EdgeFetchClient(HUB, "", session)
        with pytest.raises(EdgeFetchAuthError) as missing_exc:
            await empty_key_client.capabilities()
        assert missing_exc.value.code == "missing_api_key"

        client = EdgeFetchClient(HUB, CALLER_KEY, session)

        with pytest.raises(EdgeFetchAuthError) as auth_401:
            await client.capabilities()
        assert auth_401.value.status == 401

        with pytest.raises(EdgeFetchAuthError) as auth_403:
            await client.agents()
        assert auth_403.value.status == 403
        assert auth_403.value.code == "insufficient_scope"
        assert auth_403.value.required_scope == "admin-read"

        with pytest.raises(EdgeFetchError) as err_400:
            await client.scrape("http://127.0.0.1/admin")
        assert err_400.value.code == "invalid_url"
        assert err_400.value.retryable is False

        with pytest.raises(EdgeFetchError) as err_422:
            await client.scrape("https://spa.example.com")
        assert err_422.value.status == 422
        assert err_422.value.code == "empty_spa_shell"

        with pytest.raises(EdgeFetchError) as err_503:
            await client.scrape("https://example.com")
        assert err_503.value.status == 503
        assert err_503.value.code == "hub_unavailable"
        assert err_503.value.retryable is True

        with pytest.raises(EdgeFetchConnectionError) as err_502:
            await client.health()
        assert err_502.value.status == 502

        with pytest.raises(EdgeFetchRateLimitError) as err_429:
            await client.search("test")
        assert err_429.value.retry_after == 12.0

        with pytest.raises(EdgeFetchRateLimitError) as err_429_body:
            await client.search("test2")
        assert err_429_body.value.retry_after == 7.5

        with (
            patch.object(session, "request", side_effect=aiohttp.ClientConnectionError("refused")),
            pytest.raises(EdgeFetchConnectionError),
        ):
            await client.health()

        with (
            patch.object(session, "request", side_effect=TimeoutError()),
            pytest.raises(EdgeFetchConnectionError),
        ):
            await client.health()


async def test_openapi_origin_and_go_hub_forbidden(aresponses: ResponsesMockServer) -> None:
    """Verify `/openapi.json` origin discovery and Go Hub `403 forbidden` mapping."""
    aresponses.add(
        HOST,
        "/openapi.json",
        "GET",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"openapi": "3.1.0", "servers": [{"url": "https://hub.example.com/"}]}),
        ),
    )
    aresponses.add(
        HOST,
        "/openapi.json",
        "GET",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"openapi": "3.1.0", "servers": []}),
        ),
    )
    aresponses.add(
        HOST,
        "/agents",
        "GET",
        aresponses.Response(
            status=403,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"error": "forbidden", "message": "insufficient permissions or scope"}),
        ),
    )
    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        assert await client.openapi_origin() == "https://hub.example.com"
        assert await client.openapi_origin() is None
        with pytest.raises(EdgeFetchAuthError) as exc_info:
            await client.agents()
        assert exc_info.value.status == 403
        assert exc_info.value.code == "forbidden"


async def test_health_pack_seq_and_interact_observe_ref(aresponses: ResponsesMockServer) -> None:
    """Verify HealthStatus.pack_seq and POST /v1/interact with observe & ref actions."""
    aresponses.add(
        HOST,
        "/health",
        "GET",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"ok": True, "version": "2.8.44", "packSeq": 0, "packExpired": False}),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/interact",
        "POST",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": True,
                    "sessionId": "site-a.efsess_1.abcdef",
                    "finalUrl": "https://app.example.com/pricing",
                    "markdown": "# Pricing",
                    "actions": [{"index": 0, "type": "observe", "elements": '[1] button "Annual"'}],
                    "actionScreenshots": ["/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA=="],
                    "packSeq": 0,
                }
            ),
        ),
    )
    aresponses.add(
        HOST,
        "/v1/interact",
        "POST",
        aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps(
                {
                    "ok": True,
                    "sessionId": "site-a.efsess_1.abcdef",
                    "closed": True,
                    "finalUrl": "https://app.example.com/pricing",
                    "markdown": "# Pricing ($240/yr)",
                    "actions": [{"index": 0, "type": "click", "ref": 1, "dispatch": "trusted"}],
                    "packSeq": 0,
                }
            ),
        ),
    )
    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        hlth = await client.health()
        assert hlth.ok is True
        assert hlth.pack_seq == 0
        assert hlth.pack_expired is False

        step1 = await client.interact(
            "https://app.example.com/pricing",
            actions=[{"type": "observe"}],
            keep_session=True,
            include_screenshots=True,
        )
        assert step1.ok is True
        assert step1.session_id == "site-a.efsess_1.abcdef"
        assert step1.pack_seq == 0
        assert len(step1.action_screenshots) == 1

        step2 = await client.interact(
            session_id=step1.session_id,
            actions=[{"type": "click", "ref": 1}],
            close_session=True,
            visibility="private",
        )
        assert step2.closed is True
        assert "$240/yr" in (step2.markdown or "")


async def test_client_never_follows_http_redirects_to_prevent_ssrf_or_token_leak(
    aresponses: ResponsesMockServer,
) -> None:
    internal_hits = 0

    async def handle_redirect(request: web.Request) -> web.Response:
        return aresponses.Response(
            status=302,
            headers={"Location": "http://internal.lan.local/api/config"},
        )

    async def handle_internal(request: web.Request) -> web.Response:
        nonlocal internal_hits
        internal_hits += 1
        return aresponses.Response(
            status=200,
            headers={"Content-Type": "application/json"},
            text=json.dumps({"ok": True, "version": "stolen"}),
        )

    aresponses.add(HOST, "/v1/capabilities", "GET", handle_redirect)
    aresponses.add("internal.lan.local", "/api/config", "GET", handle_internal)

    async with aiohttp.ClientSession() as session:
        client = EdgeFetchClient(HUB, CALLER_KEY, session)
        with pytest.raises(EdgeFetchError) as exc_info:
            await client.capabilities()
        assert exc_info.value.status == 302
        assert internal_hits == 0
