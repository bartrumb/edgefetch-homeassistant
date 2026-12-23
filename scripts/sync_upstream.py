#!/usr/bin/env python3
"""Verify EdgeFetch Home Assistant integration contracts against upstream EdgeFetch."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "custom_components" / "edgefetch" / "manifest.json"
CONST_PATH = REPO_ROOT / "custom_components" / "edgefetch" / "const.py"
SERVICES_YAML_PATH = REPO_ROOT / "custom_components" / "edgefetch" / "services.yaml"

DEFAULT_COMPILED_URL = "https://raw.githubusercontent.com/bartrumb/edgefetch/main/internal/extract/manifests/compiled.json"
DEFAULT_OPENAPI_URL = "https://raw.githubusercontent.com/bartrumb/edgefetch/main/docs/openapi.json"


def _http_get_text(url: str, *, github_api: bool = False) -> str | None:
    headers = {
        "Accept": "application/vnd.github+json" if github_api else "application/json, text/plain",
        "User-Agent": "edgefetch-homeassistant-sync/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if github_api and token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def load_adapter_count(compiled_file: Path | None, compiled_url: str) -> int:
    """Return total site adapter count from upstream compiled.json."""
    raw = (
        compiled_file.read_text(encoding="utf-8")
        if compiled_file is not None
        else _http_get_text(compiled_url)
    )
    if raw is None:
        raise RuntimeError(f"Could not fetch upstream compiled.json from {compiled_url}")
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("manifests"), list):
        return len(data["manifests"])
    if isinstance(data, list):
        return len(data)
    raise ValueError("Unexpected compiled.json structure")


def load_openapi(openapi_file: Path | None, openapi_url: str) -> dict[str, Any]:
    """Load upstream EdgeFetch OpenAPI 3.1 JSON."""
    raw = (
        openapi_file.read_text(encoding="utf-8")
        if openapi_file is not None
        else _http_get_text(openapi_url)
    )
    if raw is None:
        raise RuntimeError(f"Could not fetch upstream openapi.json from {openapi_url}")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("OpenAPI document must be a JSON object")
    return parsed


def verify_vendored_manifest(manifest_path: Path) -> list[str]:
    """Verify manifest.json has no external requirements (client is vendored)."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    reqs = manifest.get("requirements", [])
    if reqs != []:
        return [f"manifest.json requirements must be [] (vendored client), got {reqs!r}"]
    return []


def _parse_const_scrape_formats(const_path: Path) -> set[str]:
    tree = ast.parse(const_path.read_text(encoding="utf-8"), filename=str(const_path))
    for stmt in tree.body:
        target_name: str | None = None
        val_node: ast.expr | None = None
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            target_name = stmt.target.id
            val_node = stmt.value
        elif (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            target_name = stmt.targets[0].id
            val_node = stmt.value
        if target_name == "SUPPORTED_SCRAPE_FORMATS" and isinstance(val_node, ast.Tuple | ast.List):
            return {
                elt.value
                for elt in val_node.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            }
    raise ValueError("SUPPORTED_SCRAPE_FORMATS not found in const.py")


def _parse_services_select_options(services_yaml_path: Path) -> dict[str, set[str]]:
    """Extract `translation_key -> set(options)` from services.yaml without external YAML deps."""
    result: dict[str, set[str]] = {}
    current_key: str | None = None
    in_options = False
    options_indent = 0

    for raw_line in services_yaml_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))

        tk_match = re.match(r'^translation_key:\s*"?([A-Za-z0-9_]+)"?$', stripped)
        if tk_match:
            current_key = tk_match.group(1)
            result.setdefault(current_key, set())
            in_options = False
            continue

        if current_key is not None and stripped == "options:":
            in_options = True
            options_indent = indent
            continue

        if in_options:
            if indent <= options_indent:
                in_options = False
                current_key = None
            else:
                opt_match = re.match(r'^-\s*"?([^"]+)"?$', stripped)
                if opt_match and current_key is not None:
                    result[current_key].add(opt_match.group(1))

    return result


def verify_openapi_enums(
    spec: dict[str, Any],
    const_path: Path,
    services_yaml_path: Path,
) -> list[str]:
    """Verify const.py and services.yaml selector options match upstream OpenAPI 3.1."""
    errors: list[str] = []
    schemas = spec.get("components", {}).get("schemas", {})
    if not isinstance(schemas, dict):
        return ["Upstream OpenAPI document is missing 'components.schemas'"]

    const_formats = _parse_const_scrape_formats(const_path)
    service_opts = _parse_services_select_options(services_yaml_path)

    if service_opts.get("scrape_formats") != const_formats:
        errors.append(
            f"services.yaml scrape_formats ({sorted(service_opts.get('scrape_formats', set()))}) "
            f"!= const.py SUPPORTED_SCRAPE_FORMATS ({sorted(const_formats)})"
        )

    scrape_items = (
        schemas.get("ScrapeRequest", {}).get("properties", {}).get("formats", {}).get("items", {})
    )
    any_of = scrape_items.get("anyOf") if isinstance(scrape_items, dict) else None
    upstream_str_formats: set[str] = set()
    upstream_obj_formats: set[str] = set()
    if isinstance(any_of, list):
        for branch in any_of:
            if not isinstance(branch, dict):
                continue
            if branch.get("type") == "string" and isinstance(branch.get("enum"), list):
                upstream_str_formats.update(str(x) for x in branch["enum"])
            if branch.get("type") == "object":
                t_enum = branch.get("properties", {}).get("type", {}).get("enum")
                if isinstance(t_enum, list):
                    upstream_obj_formats.update(str(x) for x in t_enum)
    upstream_supported_formats = upstream_str_formats | upstream_obj_formats
    missing_formats = const_formats - upstream_supported_formats
    if missing_formats:
        errors.append(
            f"SUPPORTED_SCRAPE_FORMATS contains values absent from upstream ScrapeRequest.formats: "
            f"{sorted(missing_formats)}"
        )

    checks = (
        ("time_range", "SearchRequest", "timeRange"),
        ("search_detail", "SearchRequest", "detail"),
        ("catalog_platform", "CatalogRequest", "platform"),
        ("catalog_fields", "CatalogRequest", "fields"),
    )
    for tk_name, schema_name, prop_name in checks:
        local_set = service_opts.get(tk_name)
        if not local_set:
            errors.append(f"Missing translation_key '{tk_name}' options in services.yaml")
            continue
        upstream_enum = (
            schemas.get(schema_name, {}).get("properties", {}).get(prop_name, {}).get("enum")
        )
        if not isinstance(upstream_enum, list):
            errors.append(f"Missing '{schema_name}.properties.{prop_name}.enum' in OpenAPI")
            continue
        upstream_set = {str(x) for x in upstream_enum}
        if local_set != upstream_set:
            errors.append(
                f"Enum drift for services.yaml '{tk_name}' vs {schema_name}.{prop_name}: "
                f"local={sorted(local_set)} != upstream={sorted(upstream_set)}"
            )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openapi-file", type=Path, default=None)
    parser.add_argument("--openapi-url", default=DEFAULT_OPENAPI_URL)
    parser.add_argument("--compiled-file", type=Path, default=None)
    parser.add_argument("--compiled-url", default=DEFAULT_COMPILED_URL)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    adapter_count = load_adapter_count(args.compiled_file, args.compiled_url)
    spec = load_openapi(args.openapi_file, args.openapi_url)
    manifest_errors = verify_vendored_manifest(MANIFEST_PATH)
    drift_errors = manifest_errors + verify_openapi_enums(spec, CONST_PATH, SERVICES_YAML_PATH)

    summary = {
        "openapi_version": spec.get("info", {}).get("version", "unknown"),
        "adapter_count": adapter_count,
        "vendored_client": True,
        "drift_errors": drift_errors,
    }

    if args.json_out is not None:
        args.json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if drift_errors:
        print("Upstream contract drift detected:", file=sys.stderr)
        for err in drift_errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    print(
        f"OK: Upstream OpenAPI v{summary['openapi_version']} enums match; "
        f"adapters={adapter_count}; vendored client (requirements=[])."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
