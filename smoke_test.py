#!/usr/bin/env python3
"""ModelRouter alias smoke test.

For every alias in the runtime config: verify it appears in GET /v1/models,
send a one-token chat completion, and check the upstream model in the response
matches the configured model. Remote-backend failures are hard failures;
unreachable LM Studio (local) backends warn and skip instead of failing the run.

Alias resolution is delegated to model_router.config.load_config so this tool
shares the router's own parsing (duplicate-key detection, registry anchoring)
and cannot drift from it. Credentials are not required: the tool only reads
routing metadata, so load_config is called with require_credentials=False.
When the router itself requires an API key (server.api_key_env set and the
environment variable populated), the key is sent as a Bearer token.

Usage:
    python smoke_test.py                          # all aliases, default config
    python smoke_test.py --expect Text=vendor/model   # pin an alias after a model switch
    python smoke_test.py --only Text Verification     # subset

Live calls cost fractions of a cent on OpenRouter (max_tokens=1). LM Studio
calls are free but require the local LM Studio host reachable with the model
loaded.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

from model_router.config import load_config

DEFAULT_CONFIG = "~/.config/model-router/model_router.yaml"
DEFAULT_URL = "http://127.0.0.1:8080/v1"
PROMPT = [{"role": "user", "content": "Hi"}]


def resolve_config(config_path):
    """Return (aliases, router_api_key).

    aliases maps alias -> (backend_name, adapter, base_url, upstream_model).
    router_api_key is the server key to present as a Bearer token, or None.
    """
    config = load_config(Path(config_path).expanduser(), require_credentials=False)
    aliases = {
        alias: (route.backend.name, route.backend.adapter, route.backend.base_url, route.model)
        for alias, route in config.routes.items()
    }
    return aliases, config.server.api_key


def check_alias(client, base_url, alias, expected_model, timeout):
    """Return (status, detail) where status is 'pass', 'fail', or 'warn'."""
    payload = {"model": alias, "messages": PROMPT, "max_tokens": 1}
    try:
        response = client.post(f"{base_url}/chat/completions", json=payload, timeout=timeout)
    except httpx.ConnectError as exc:
        return "warn", f"router unreachable: {exc}"
    except httpx.RequestError as exc:
        return "fail", f"request error: {exc}"
    if response.status_code != 200:
        return "fail", f"HTTP {response.status_code}: {response.text[:200]}"
    try:
        body = response.json()
    except ValueError:
        return "fail", "response was not JSON"
    if not isinstance(body, dict):
        return "fail", "response was not a JSON object"
    actual = body.get("model")
    if expected_model is not None and actual != expected_model:
        return "fail", f"upstream model mismatch: expected {expected_model}, got {actual}"
    return "pass", f"upstream model: {actual}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--url", default=DEFAULT_URL, help="router base URL (default: %(default)s)")
    parser.add_argument("--expect", action="append", default=[], metavar="ALIAS=MODEL",
                        help="pin an alias to an expected upstream model (repeatable)")
    parser.add_argument("--only", nargs="+", metavar="ALIAS", help="check only these aliases")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args(argv)

    try:
        aliases, router_api_key = resolve_config(args.config)
    except Exception as exc:
        print(f"FATAL: cannot load config {args.config}: {exc}")
        return 2
    if args.only:
        unknown = set(args.only) - set(aliases)
        if unknown:
            parser.error(f"unknown aliases: {', '.join(sorted(unknown))}")
        aliases = {a: v for a, v in aliases.items() if a in args.only}
    expectations = {}
    for item in args.expect:
        alias, _, model = item.partition("=")
        if not model:
            parser.error(f"--expect must be ALIAS=MODEL, got: {item}")
        expectations[alias] = model
    headers = {"Authorization": f"Bearer {router_api_key}"} if router_api_key else {}

    failures, warnings = [], []
    with httpx.Client(headers=headers) as client:
        try:
            listed_response = client.get(f"{args.url}/models", timeout=10)
            listed_response.raise_for_status()
            listed = {m["id"] for m in listed_response.json()["data"]}
        except Exception as exc:
            print(f"FATAL: cannot list models from {args.url}: {exc}")
            return 2

        for alias, (backend_name, adapter, base_url, model) in sorted(aliases.items()):
            expected = expectations.get(alias, model)
            if alias not in listed:
                status, detail = "fail", "alias not listed by GET /v1/models"
            else:
                status, detail = check_alias(client, args.url, alias, expected, args.timeout)
                # Local (LM Studio) backends that are unreachable degrade to a
                # warning — timeout (504) or gateway failure (502) alike.
                if status == "fail" and adapter == "lmstudio" and (
                    "HTTP 502" in detail or "HTTP 504" in detail
                ):
                    status = "warn"
            line = f"{status.upper():4}  {alias:14} [{backend_name}] {detail}"
            print(line)
            if status == "fail":
                failures.append(alias)
            elif status == "warn":
                warnings.append(alias)

    print(f"\n{len(aliases) - len(failures) - len(warnings)} passed, "
          f"{len(warnings)} warnings, {len(failures)} failed")
    if failures:
        print("FAILED aliases: " + ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
