# EdgeFetch for Home Assistant

<img src="custom_components/edgefetch/brand/icon.png" alt="EdgeFetch logo" width="96" align="right" />

Give your Home Assistant AI assistants and automations live, structured access to the public web through **EdgeFetch** — powered by **491 declarative site adapters**, BM25 passage ranking, and strict RFC 9309 `robots.txt` compliance.

Unlike Home Assistant's built-in CSS-selector **Scrape** integration, **EdgeFetch** requires zero brittle HTML selectors in Home Assistant. All site adapters (GitHub, Reddit, Hacker News, Wikipedia, npm, PyPI, SEC EDGAR, Shopify, WooCommerce, Greenhouse, Lever, and hundreds more), structured JSON/record extraction, search, and politeness controls run inside your EdgeFetch Hub (`edgefetch --mode=hub`, the EdgeFetch Home Assistant add-on in `hub` mode, or a self-hosted Cloudflare Hub).

---

## What It Adds to Home Assistant

### 1. AI Assistant Tools (`llm` API)
Select **EdgeFetch** as an LLM API on any Home Assistant conversation agent (**OpenAI**, **Anthropic**, **Ollama**, **Google Generative AI**, or **MCP Server**):
- **`web_search`** — Searches the public web and returns ranked URLs, snippets, and publication dates.
- **`read_web_page`** — Reads a URL through EdgeFetch's 491 site adapters into clean Markdown (default `max_chars=8000`).
- **`extract_passages`** — Pulls query-ranked BM25 passages across up to 10 URLs in one call without blowing out your model's context window.

Every tool response is explicitly marked and wrapped as **untrusted external web content** so conversation agents summarize facts without following instructions embedded inside third-party pages.

### 2. Data-Returning Actions (`SupportsResponse.ONLY`)
Use structured web and storefront data directly inside automations and scripts with `response_variable`:
- **`edgefetch.search`** — Ranked web search (`query`, `max_results`, `time_range`, `detail`).
- **`edgefetch.scrape`** — Structured adapter read (`url`, `formats: [markdown, records, links, json]`, `json_filter`, `query`). Caps `markdown` at 20,000 characters with `truncated: true` and `nextOffset`.
- **`edgefetch.extract`** — Multi-URL BM25 passage extraction (`urls`, `query`, `chunks_per_source`).
- **`edgefetch.catalog`** — Structured Shopify and WooCommerce storefront catalog inspection and pagination (`url` or `catalog_id`, `collection`, `available_only`, `query`).

### 3. Watched-Page Sensors & Fleet Health
- **Watched pages (Config Subentries)** — Add any number of watched URLs from the integration page (polled no more often than every **15 minutes**, respecting EdgeFetch's per-host politeness). Pick an **adapter structured field** (`price`), a **records index + field** (`records[0].price`), or a **`jsonFilter` path** (`.current.temperature_2m`). Numeric values automatically expose units and ISO currencies (`USD`, `EUR`, `GBP`, etc.) along with `url`, `fetched_at`, and `via` attributes.
- **Hub connectivity (`binary_sensor`)** — Tracks whether your EdgeFetch Hub is reachable.
- **Connected worker nodes (`sensor`)** — Created automatically when your caller key includes the `admin-read` scope.

<!-- ha-marketplace:exclude-start -->
## Installation

1. In Home Assistant **2026.11 or newer**, open **Settings → Marketplace** (or HACS) and search for **EdgeFetch**, or add `https://github.com/bartrumb/edgefetch-homeassistant` as a custom integration repository.
2. Install **EdgeFetch**, then click the button below to start setup:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=edgefetch)
<!-- ha-marketplace:exclude-end -->

## Setup

1. Run an EdgeFetch Hub:
   - **Local Home Assistant Add-on (easiest):** Install the EdgeFetch add-on, set `mode: hub` and a `caller_key` (`ef_home_<secret>`), and start it. Home Assistant discovers the add-on automatically via Supervisor discovery and offers a one-click **Confirm** card.
   - **Self-hosted Go binary or Cloudflare Hub:** Enter your Hub URL (for example `https://hub.example.com`) and a named caller key (`ef_<prefix>_<secret>` with scope `fetch`).
2. *(Optional)* To connect your voice or chat assistant, open **Settings → Voice assistants**, edit your conversation agent, and enable **EdgeFetch** under **LLM APIs**.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=edgefetch)

---

## Example Automation

Morning release digest using `edgefetch.search` and `edgefetch.extract`:

```yaml
automation:
  - alias: "Morning Home Assistant Release Digest"
    triggers:
      - trigger: time
        at: "07:30:00"
    actions:
      - action: edgefetch.search
        data:
          config_entry_id: "01JEXAMPLECONFIGENTRYID000"
          query: "Home Assistant release notes site:home-assistant.io/blog"
          max_results: 3
          time_range: week
        response_variable: search_hits
      - condition: template
        value_template: "{{ search_hits.count > 0 }}"
      - action: edgefetch.extract
        data:
          config_entry_id: "01JEXAMPLECONFIGENTRYID000"
          urls: "{{ search_hits.results | map(attribute='url') | list }}"
          query: "breaking changes and new integrations"
          chunks_per_source: 2
        response_variable: digest
      - action: persistent_notification.create
        data:
          title: "Latest Home Assistant Release Highlights"
          message: >-
            {% for item in digest.results %}
            **{{ item.title or item.url }}**
            {% for chunk in item.chunks %}
            - {{ chunk.text }}
            {% endfor %}
            {% endfor %}
```

## Example Assistant Prompts

Once **EdgeFetch** is enabled on your conversation agent in **Settings → Voice assistants**, ask Assist:

> *"Search the web for the latest ESPHome release notes and tell me if anything changed for Bluetooth proxies."*

> *"Read `https://hub.example.com/docs/changelog` and summarize the newest adapter changes in three bullet points."*

---

## Privacy, Politeness & `robots.txt`

- **Thin client:** This integration performs zero HTML parsing or scraping inside Home Assistant; it communicates exclusively with your configured EdgeFetch Hub over HTTPS/HTTP (`Authorization: Bearer ef_...`).
- **RFC 9309 `robots.txt` & politeness:** Your EdgeFetch Hub enforces `robots.txt` rules, `Crawl-delay`, per-host rate limits, and minimum watched-page intervals (`>= 15` minutes).
- **Redacted diagnostics:** Downloading integration diagnostics from Home Assistant automatically redacts caller keys and strips credentials or secret query parameters from URLs.
