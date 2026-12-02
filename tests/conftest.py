"""Shared pytest fixtures for EdgeFetch Home Assistant integration tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from edgefetch import (
    AgentNodeInfo,
    AgentsStatus,
    CapabilitiesStatus,
    CatalogResult,
    ExtractChunk,
    ExtractItem,
    ExtractResult,
    HealthStatus,
    ScrapeResult,
    SearchHit,
    SearchResult,
)

HUB_URL = "https://hub.example.com"
API_KEY = "ef_home_secret_123456"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom_components/edgefetch in all tests."""


def build_mock_edgefetch_client(hub_url: str = HUB_URL) -> MagicMock:
    """Construct a MagicMock EdgeFetchClient with realistic async methods."""
    client = MagicMock()
    client.hub_url = hub_url.rstrip("/")

    client.health = AsyncMock(
        return_value=HealthStatus(
            ok=True,
            version="v2.8.43",
            hub_id=None,
            connected_agents=2,
            raw={"ok": True, "version": "v2.8.43", "connectedAgents": 2},
        )
    )
    client.capabilities = AsyncMock(
        return_value=CapabilitiesStatus(
            ok=True,
            version="v2.8.43",
            public_origin=hub_url.rstrip("/"),
            adapter_count=491,
            raw={"ok": True, "version": "v2.8.43", "adapterCount": 491},
        )
    )
    client.openapi_origin = AsyncMock(return_value=hub_url.rstrip("/"))
    client.agents = AsyncMock(
        return_value=AgentsStatus(
            connected=2,
            distinct_public_ips=2,
            tracker_list_version="2026.12",
            agents=[
                AgentNodeInfo(site_id="site-arm64", arch="arm64", version="v2.8.43"),
                AgentNodeInfo(site_id="site-x86", arch="amd64", version="v2.8.43"),
            ],
        )
    )
    client.search = AsyncMock(
        return_value=SearchResult(
            ok=True,
            query="matter bridge",
            provider="searxng",
            cached=False,
            results=[
                SearchHit(
                    title="Matter Bridge Guide",
                    url="https://docs.example.com/matter",
                    snippet="How to pair a Matter bridge.",
                    published_date="2026-11-30",
                    score=0.95,
                )
            ],
        )
    )
    client.scrape = AsyncMock(
        return_value=ScrapeResult(
            ok=True,
            url="https://shop.example.com/products/sensor",
            final_url="https://shop.example.com/products/sensor",
            status=200,
            via="agent:site-arm64",
            cached=False,
            rendered=False,
            extractor_id="shopify-product",
            title="Smart Temp Sensor",
            description="Zigbee temperature sensor",
            markdown="# Smart Temp Sensor\n\nPrice: $29.99",
            records=[
                {
                    "title": "Smart Temp Sensor",
                    "price": "$29.99",
                    "currency": "USD",
                    "fields": {"color": "White"},
                }
            ],
            links=["https://shop.example.com/collections/all"],
            metadata={"price": "$29.99", "currency": "USD"},
        )
    )
    client.extract = AsyncMock(
        return_value=ExtractResult(
            ok=True,
            query="battery life",
            via="agent:site-x86",
            results=[
                ExtractItem(
                    url="https://docs.example.com/sensor",
                    status=200,
                    title="Sensor Manual",
                    extractor_id="docs-article",
                    score=4.5,
                    chunks=[
                        ExtractChunk(
                            ordinal=0,
                            heading="Battery",
                            text="CR2450 cell lasts up to 24 months.",
                            score=4.5,
                        )
                    ],
                )
            ],
            failed_results=[],
        )
    )
    client.catalog = AsyncMock(
        return_value=CatalogResult(
            ok=True,
            catalog_id="cat_example_01",
            status="completed",
            platform="shopify",
            origin="https://shop.example.com",
            products=12,
            variants=24,
            records=[{"title": "Smart Temp Sensor", "priceMin": 29.99}],
            diff={"added": 1, "changed": 0, "removed": 0},
            has_more=False,
        )
    )
    return client


@pytest.fixture
def mock_client() -> Generator[MagicMock]:
    """Patch EdgeFetchClient in both __init__ and config_flow."""
    client = build_mock_edgefetch_client()

    def _factory(hub_url: str, api_key: str, session: object, **_: object) -> MagicMock:
        client.hub_url = hub_url.strip().rstrip("/")
        return client

    with (
        patch("custom_components.edgefetch.EdgeFetchClient", side_effect=_factory),
        patch(
            "custom_components.edgefetch.config_flow.EdgeFetchClient",
            side_effect=_factory,
        ),
    ):
        yield client
