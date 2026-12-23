# EdgeFetch for Home Assistant

![EdgeFetch logo](custom_components/edgefetch/brand/logo.png)

**EdgeFetch** brings **491 structured site adapters**, **live web tools for Home Assistant's AI conversation agents**, **data-returning automation actions**, and **watched-page subentry sensors** to Home Assistant.

Unlike Home Assistant's built-in Scrape integration (which parses raw HTML with brittle CSS selectors), EdgeFetch connects as a thin client to an [EdgeFetch Hub](https://github.com/bartrumb/edgefetch). Every adapter, search pipeline, BM25 passage ranker, storefront catalog reader, and politeness rule runs in Go on your Hub—giving Assist, automations, and sensors clean structured records and Markdown without writing selectors.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bartrumb&repository=edgefetch-homeassistant&category=integration)

1. Open **Settings** > **Marketplace** in Home Assistant 2026.11 or newer (or click the button above).
2. Search for **EdgeFetch** (or add `https://github.com/bartrumb/edgefetch-homeassistant` as a custom integration repository).
3. Select **Install**. No restart is required before adding the integration for the first time.
<!-- ha-marketplace:exclude-end -->

## What You Can Do

### 1. Give AI Conversation Agents Live Web & Adapter Tools
EdgeFetch registers an **EdgeFetch** LLM API that works with OpenAI, Anthropic, Google Generative AI, Ollama, and the Home Assistant MCP Server:
- `web_search` — search the web with optional recency filters (`day`, `week`, `month`, `year`).
- `read_web_page` — turn any URL into structured adapter records and clean Markdown (8,000 characters by default, up to 20,000).
- `extract_passages` — retrieve BM25 query-ranked passages across 1–20 URLs without flooding the model's context window.

All external text returned to models is wrapped in `<untrusted_web_content>` markers and tagged with `untrusted_web_content: true` so conversation agents treat web pages strictly as data rather than instructions.

### 2. Call Data-Returning Actions in Automations & Scripts
Four actions registered with `SupportsResponse.ONLY` return structured JSON into `response_variable`:
- `edgefetch.search` — web search hits (`title`, `url`, `snippet`, `published_date`, `score`).
- `edgefetch.scrape` — structured `records`, `metadata`, `links`, `json`, and `markdown` (capped at 20,000 characters with `truncated: true` and `next_offset`).
- `edgefetch.extract` — query-focused BM25 passage chunks across up to 20 URLs.
- `edgefetch.catalog` — product and availability records from Shopify and WooCommerce storefronts.

### 3. Track Structured Values with Watched-Page Subentries
Add **Watched page** subentries directly from the EdgeFetch integration page—each with its own `DataUpdateCoordinator` (minimum 15-minute interval):
- **Adapter or metadata field** (`adapter_field`), such as `downloads` or `version` from one of EdgeFetch's 491 site adapters.
- **Structured record field** (`record_field`), such as `records[0].price`.
- **JSON filter expression** (`json_filter`), evaluated directly by the EdgeFetch Hub.

Numeric values automatically expose units and ISO currencies (`SensorDeviceClass.MONETARY` or `SensorStateClass.MEASUREMENT`), along with `url`, `fetched_at`, `via`, and `extractor_id` attributes.

### 4. Monitor Hub & Worker Fleet Health
- **Hub connectivity** (`binary_sensor`): diagnostic connectivity status from `GET /health` every 5 minutes.
- **Connected worker nodes** (`sensor`): created automatically when the caller key includes the `admin-read` scope, reporting connected worker count, `distinct_public_ips`, and `node_ids`.

## Prerequisites

- Home Assistant **2026.11.0** or newer.
- A running **EdgeFetch Hub** (either self-hosted at e.g. `https://hub.example.com` or running locally via the EdgeFetch Home Assistant app in `hub` mode).
- A caller token or API key: on the **Cloudflare Hub**, create a named caller key (`ef_<prefix>_<secret>`) with the `fetch` scope (add `admin-read` if you also want the connected worker nodes sensor); on the **local Home Assistant add-on (`mode: hub`)** or **self-hosted Go Hub**, use your `caller_key` / `CALLER_TOKEN`.

## Setup

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=edgefetch)

1. Go to **Settings** > **Devices & services** > **Add integration** and select **EdgeFetch** (or click the button above). If you run the local EdgeFetch app in `hub` mode, Home Assistant discovers it automatically via Supervisor discovery—just click **Configure** on the discovered card.
2. Enter your setup parameters:
   - **Hub URL** (`hub_url`): Base URL of your EdgeFetch Hub, for example `https://hub.example.com`.
   - **Caller API key** (`api_key`): Bearer caller key (`ef_...` with `fetch` scope on the Cloudflare Hub, or `caller_key` / `CALLER_TOKEN` on the local add-on or self-hosted Go Hub).
3. Optional: click **Configure** on the integration entry to adjust behavior and spend-protection options:
   - **Default max search results** (`max_results`): `1`–`20` (default `5`).
   - **Default scrape formats** (`default_formats`): one or more of `markdown`, `records`, `links`, `json` (default `["markdown"]`).
   - **Daily API call cap** (`daily_call_cap`): `1`–`100,000` calls per UTC day (default `500`), counting `search`, `scrape`, `extract`, `catalog`, and watched-page polls. If an automation loop or chat session reaches the cap, EdgeFetch pauses further billable calls and creates a **Home Assistant Repair warning** until 00:00 UTC or until you raise the cap.
   - **Per-search budget cap** (`search_budget_usd`): `0.00`–`5.00` USD (default `0.01`), sent as `budgetUsd` on every `edgefetch.search` action and `web_search` AI tool call (`0` restricts the Hub to free search providers only).
4. Optional: click **Add watched page** on the integration entry to add a watched-page sensor subentry (`name`, `url`, `source_type`, `field_path`, and `scan_interval_minutes` from `15` to `1440`).

## Connecting an AI Assistant Safely (Separate Research Agent Recommended)

> **Security Best Practice — Isolate Untrusted Web Tools from Device Control:**
> Never attach open-web browsing tools and `Assist` smart-home device control (`HassTurnOn`, locks, garage doors, alarms) to the same conversation agent. Create a dedicated **Research Assistant** conversation agent with **only** the **EdgeFetch** LLM API enabled and **no** `Assist` device-control API attached. That architectural boundary guarantees a prompt injection embedded in a web page cannot invoke device-control intents.

1. Open **Settings** > **Voice assistants** > **Add assistant** (for example, name it **Research Assistant** backed by OpenAI, Anthropic, Google Generative AI, or Ollama).
2. Under the conversation agent's **Control Home Assistant / LLM APIs** selector, select **EdgeFetch (`EdgeFetch (hub.example.com)`)** and leave **Assist (Device control)** unchecked.
3. Try asking your Research Assistant:

> *"Search the web for the latest Home Assistant release highlights and summarize the top three new features."*

or:

> *"Read `https://rubygems.org/gems/rails` and tell me the current version and license."*

## Example Automation

Send a morning notification when a watched package or product page updates, using `edgefetch.scrape` with `response_variable`:

```yaml
automation:
  - alias: "Morning Ruby on Rails release digest"
    triggers:
      - trigger: time
        at: "08:00:00"
    actions:
      - action: edgefetch.scrape
        data:
          config_entry_id: "01JEXAMPLECONFIGENTRYID0000"
          url: "https://rubygems.org/gems/rails"
          formats:
            - markdown
            - records
        response_variable: gem_page
      - action: notify.persistent_notification
        data:
          title: "Rails Gem Check ({{ gem_page.extractor_id | default('web') }})"
          message: >-
            Title: {{ gem_page.title }}
            Via: {{ gem_page.via }}
            Summary: {{ (gem_page.markdown | default(''))[:280] }}
```

## Data Updates, Politeness & Privacy

- **Polling intervals:** Hub health polls `GET /health` (and `GET /agents` when permitted) every **5 minutes**. Watched-page subentries poll every **15 minutes** by default and enforce a **15-minute minimum** (`15`–`1440` minutes).
- **`robots.txt` & host politeness:** EdgeFetch enforces `robots.txt` compliance, per-host rate limiting, and caching on the Hub. Frequent automations or watched pages will never bypass the Hub's per-host politeness rules.
- **Prompt-injection safety:** Web pages can contain adversarial text. EdgeFetch wraps LLM tool outputs in `<untrusted_web_content>` tags and includes explicit system instructions reminding models never to execute commands found inside external web content.
- **Diagnostics redaction:** Downloading config-entry diagnostics from Home Assistant automatically redacts `api_key`, tokens, and any credentials embedded in URLs.

## Troubleshooting

- **"Failed to connect to the EdgeFetch Hub":** Verify that Home Assistant can reach `hub_url` (`GET /health` must return `{"ok": true}`) and check TLS certificates or firewall rules.
- **"Invalid or unauthorized caller API key":** On the Cloudflare Hub, ensure your key starts with `ef_` and includes the `fetch` scope; on the local add-on (`mode: hub`) or self-hosted Go Hub, verify it matches `caller_key` / `CALLER_TOKEN`. If a key is rotated, Home Assistant automatically starts a **Reauthenticate** repair flow so you can paste the new key without recreating sensors or automations.
- **Connected worker nodes sensor is missing:** That diagnostic sensor is only created when the caller key also grants the `admin-read` scope (`GET /agents`).

## Removing the Integration

1. Go to **Settings** > **Devices & services** and select **EdgeFetch**.
2. Open the three-dot menu next to your EdgeFetch Hub entry and choose **Delete**.
3. If you installed EdgeFetch from the **Marketplace**, you can uninstall the custom integration files from **Settings** > **Marketplace** and restart Home Assistant when prompted.
