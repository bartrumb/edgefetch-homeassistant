"""Shared pytest fixtures for EdgeFetch Home Assistant tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.edgefetch import (
    AgentNodeInfo,
    AgentsStatus,
    CapabilitiesStatus,
    CatalogResult,
    EdgeFetchError,
    ExtractChunk,
    ExtractItem,
    ExtractResult,
    HealthStatus,
    ScrapeResult,
    SearchHit,
    SearchResult,
)

TEST_HUB_URL = "https://hub.example.com"
TEST_API_KEY = "ef_test_secret_key_0123456789"
TEST_HUB_ID = "hub-example-001"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    enable_custom_integrations: None,
) -> None:
    """Enable loading custom_components in Home Assistant tests."""


def build_mock_client(hub_url: str = TEST_HUB_URL) -> MagicMock:
    """Construct a MagicMock EdgeFetchClient with realistic async methods."""
    client = MagicMock()
    client.hub_url = hub_url.rstrip("/")
    client.health = AsyncMock(
        return_value=HealthStatus(
            ok=True,
            version="2.9.0",
            hub_id=TEST_HUB_ID,
            connected_agents=2,
        )
    )
    client.openapi_origin = AsyncMock(return_value=TEST_HUB_URL)
    client.capabilities = AsyncMock(
        return_value=CapabilitiesStatus(
            ok=True,
            version="2.9.0",
            public_origin=TEST_HUB_URL,
            adapter_count=491,
        )
    )
    client.agents = AsyncMock(
        return_value=AgentsStatus(
            connected=2,
            distinct_public_ips=2,
            agents=[
                AgentNodeInfo(site_id="node-alpha", arch="amd64", version="2.9.0"),
                AgentNodeInfo(site_id="node-beta", arch="arm64", version="2.9.0"),
            ],
        )
    )
    client.search = AsyncMock(
        return_value=SearchResult(
            ok=True,
            query="home assistant matter",
            provider="waterfall",
            cached=False,
            results=[
                SearchHit(
                    title="Matter Integration Guide",
                    url="https://docs.example.com/matter",
                    snippet="Matter local control overview.",
                    description="Matter documentation",
                    score=0.94,
                    published_date="2026-11-15",
                    markdown="# Matter Guide",
                )
            ],
        )
    )
    client.scrape = AsyncMock(
        return_value=ScrapeResult(
            ok=True,
            url="https://rubygems.org/gems/rails",
            final_url="https://rubygems.org/gems/rails",
            status=200,
            via="hub-direct",
            cached=False,
            rendered=False,
            extractor_id="rubygems",
            title="rails | RubyGems.org",
            description="Full-stack web application framework.",
            markdown="# rails 8.1.0\nFull-stack framework.",
            records=[{"name": "rails", "version": "8.1.0", "price": "$19.99"}],
            links=["https://rubyonrails.org"],
            json_data={"downloads": 550000000},
            metadata={"downloads": 550000000, "version": "8.1.0"},
            truncated=False,
            next_offset=None,
        )
    )
    client.extract = AsyncMock(
        return_value=ExtractResult(
            ok=True,
            query="framework license",
            via="hub-direct",
            results=[
                ExtractItem(
                    url="https://rubygems.org/gems/rails",
                    final_url="https://rubygems.org/gems/rails",
                    status=200,
                    title="rails | RubyGems.org",
                    extractor_id="rubygems",
                    cached=True,
                    no_relevant_match=False,
                    score=4.25,
                    chunks=[
                        ExtractChunk(
                            ordinal=0,
                            heading="License",
                            score=4.25,
                            text="Released under the MIT License.",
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
            catalog_id="cat_example_1",
            status="ready",
            platform="shopify",
            origin="https://store.example.com",
            products=2,
            variants=3,
            records=[
                {"id": "prod_1", "title": "Zigbee Coordinator", "price": 39.0},
                {"id": "prod_2", "title": "Thread Border Router", "price": 49.0},
            ],
            diff={"added": 1, "removed": 0},
            has_more=False,
        )
    )
    return client


@pytest.fixture
def mock_client() -> Generator[MagicMock]:
    """Patch EdgeFetchClient across `__init__` and `config_flow`."""
    client = build_mock_client()

    def _factory(hub_url: str, api_key: str, session: object, **kwargs: object) -> MagicMock:
        cleaned = hub_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")) or "://" not in cleaned:
            raise EdgeFetchError("Invalid hub_url", code="invalid_hub_url")
        if "@" in cleaned.split("://", 1)[1].split("/", 1)[0]:
            raise EdgeFetchError("Embedded credentials", code="invalid_hub_url")
        client.hub_url = cleaned
        return client

    with (
        patch("custom_components.edgefetch.EdgeFetchClient", side_effect=_factory),
        patch(
            "custom_components.edgefetch.config_flow.EdgeFetchClient",
            side_effect=_factory,
        ),
    ):
        yield client
