# ModelRouter

ModelRouter is a small FastAPI service that exposes stable model aliases
through OpenAI-compatible endpoints: `GET /v1/models`,
`POST /v1/chat/completions`, and `POST /v1/audio/transcriptions`. Clients select an alias such as `FastTest`;
the router resolves it to an exact upstream model and forwards the request
transparently to the configured backend (OpenRouter, Google Gemini,
LM Studio, or any OpenAI-compatible server).

It deliberately does **not** do prompt-based selection, automatic
fallback, retries, load balancing, or prompt/completion logging. The
destination of your data is always exactly the backend configured for the
alias — no silent redirection.

## Features

- Stable, case-sensitive aliases with exact upstream model IDs; clients
  never need to know the underlying model.
- Three adapters: `openai_compatible` (transparent pass-through — covers
  Gemini and generic endpoints), `openrouter` (reasoning-field
  translation plus actual-dollar-cost injection), and `lmstudio` (local
  server with thinking-field rejection).
- YAML configuration with strict validation: duplicate keys are rejected,
  unknown backends/adapters fail at startup, credentials are read only
  from environment variables.
- Transparent streaming relay (server-sent events, `[DONE]` preserved).
- Optional per-request usage CSV: tokens, cached tokens, and OpenRouter
  actual cost; streaming rows capture usage from the final SSE chunk when
  the upstream provides it.
- Optional router API key (constant-time comparison); loopback-only by
  default.

## Non-goals

Prompt-based routing, automatic fallback/retries, load balancing,
configuration hot reload, Gemini native API translation, and prompt or
completion logging are out of scope by design.

## Installation (clean clone)

```bash
git clone https://github.com/SKelliher/ModelRouter.git
cd ModelRouter
python -m venv .venv && source .venv/bin/activate   # optional but recommended
python -m pip install .
```

If `python -m venv` fails with `ModuleNotFoundError: No module named
'ensurepip'` (common on minimal Debian/Ubuntu installs), install the OS
package (`sudo apt install python3-venv`), or create the venv without pip
and bootstrap it:

```bash
python3 -m venv --without-pip .venv && source .venv/bin/activate
curl -fsSL https://bootstrap.pypa.io/get-pip.py | python -
```

Or for development:

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

Python 3.11 or newer is required. The offline test suite needs no
credentials and makes no network calls.

## Quickstart

1. Create the configuration directory — the path is
   `~/.config/model-router` (hyphenated) — and copy the example:

   ```bash
   install -d -m 700 ~/.config/model-router
   cp model_router.example.yaml ~/.config/model-router/model_router.yaml
   chmod 600 ~/.config/model-router/model_router.yaml
   ```

2. Point the example's `LocalTest` alias at a real model ID from any
   OpenAI-compatible server, or add an OpenRouter/Gemini backend using the
   commented blocks in the example.

3. For authenticated backends, create `~/.config/model-router/secrets.env`
   with user-only permissions:

   ```bash
   OPENROUTER_API=your-real-key
   # and/or
   GEMINI_API=your-real-key
   chmod 600 ~/.config/model-router/secrets.env
   ```

   For interactive shells, source the same file instead of storing keys in
   `.bashrc`:

   ```bash
   set -a; source ~/.config/model-router/secrets.env; set +a
   ```

4. Start the router. Every configured `api_key_env` variable must be set
   at startup, even for backends no request will use — source
   `secrets.env` first when any authenticated backend is configured:

   ```bash
   set -a; source ~/.config/model-router/secrets.env; set +a
   model-router --config ~/.config/model-router/model_router.yaml
   ```

   The default address is `http://127.0.0.1:8080/v1`. Check
   `curl -fsS http://127.0.0.1:8080/healthz` and
   `curl -fsS http://127.0.0.1:8080/v1/models`.

## Configuration

The service reads `~/.config/model-router/model_router.yaml` once at
startup. Keep the runtime file and `secrets.env` outside the repository;
they are machine-local. A minimal runtime file:

```yaml
server:
  host: 127.0.0.1
  port: 8080
  # Omit api_key_env for loopback-only use.

backends:
  openrouter:
    adapter: openrouter
    base_url: https://openrouter.ai/api/v1
    api_key_env: OPENROUTER_API

aliases:
  FastTest:
    backend: openrouter
    model: vendor/exact-model-id
```

All names are case-sensitive. Backend names and aliases are local labels;
`model` values must exactly match IDs accepted by the upstream provider.
Duplicate YAML keys are rejected rather than silently overwritten.

### Alias forms

Use a **direct alias** for any model:

```yaml
aliases:
  LocalTest:
    backend: local
    model: exact-upstream-model-id
```

Optionally, a **registry-based alias** references a shared YAML catalog
via `registry_path`. The registry entry must define `id` and `provider`
(the backend name); generation defaults in the registry are ignored:

```yaml
registry_path: ~/code/model_registry.yaml

aliases:
  FastTest:
    registry_label: Model_T3_Text
```

Do not combine `registry_label` with `backend`/`model` in one alias.
Set `registry_path` **only** if at least one alias uses `registry_label` —
if no alias does, omit the key entirely; a stale `registry_path` pointing
at a missing file prevents startup. Relative registry paths anchor to the
configuration file's directory, not the process working directory.

### Backends

```yaml
backends:
  another_provider:
    adapter: openai_compatible
    base_url: https://provider.example.com/v1
    api_key_env: ANOTHER_PROVIDER_API_KEY
```

- `openai_compatible`: transparent forwarding. Use this for Google
  Gemini's OpenAI-compatible endpoint
  (`https://generativelanguage.googleapis.com/v1beta/openai`, credential
  variable `GEMINI_API`) and for any generic OpenAI-compatible server.
- `openrouter`: enables the native `reasoning` object translation,
  generic thinking controls, and actual-cost usage injection.
- `lmstudio`: local LM Studio; generic thinking controls are rejected
  with HTTP 400 rather than forwarded.

`base_url` must use HTTP or HTTPS and normally includes `/v1` when the
upstream does. Omit `api_key_env` for an unauthenticated backend. Every
configured `api_key_env` must be present when the service starts, even if
no request currently uses that alias. Restart after changing backends or
credentials.

### OpenAI-compatible backend example (LM Studio, llama.cpp, vLLM, Ollama)

```yaml
backends:
  local:
    adapter: openai_compatible
    base_url: http://127.0.0.1:1234/v1

aliases:
  LocalTest:
    backend: local
    model: exact-model-id-from-the-server
```

### Google Gemini example

```yaml
backends:
  gemini:
    adapter: openai_compatible
    base_url: https://generativelanguage.googleapis.com/v1beta/openai
    api_key_env: GEMINI_API

aliases:
  GeminiLite:
    backend: gemini
    model: gemini-2.0-flash
```

Gemini notes:

- Ordinary OpenAI-compatible chat fields, multimodal bodies, and
  streaming are forwarded transparently by the generic adapter. Multimodal
  pass-through is implemented but not certified against every model; test
  a model's actual capability before relying on it.
- Google-native `reasoning_effort` is passed through, subject to the
  model's own validation.
- OpenRouter-style `reasoning` objects and generic
  `thinking_effort`/`thinking_exclude` controls are **rejected locally
  with HTTP 400** on `openai_compatible` backends; they are not silently
  mapped to Gemini controls.
- The router always requests uncompressed bodies (`Accept-Encoding:
  identity`) because Gemini has been observed serving gzip-encoded
  streaming responses without a `Content-Encoding` header.
- No automatic fallback to other backends occurs if Gemini fails.
- Streaming usage rows may have empty token columns because Gemini does
  not send a usage object in its SSE stream.

## Environment file and permissions

Credentials are read from environment variables only. The service unit
loads `~/.config/model-router/secrets.env` via `EnvironmentFile`; keep
that file mode `600` and the directory mode `700`. Never put credentials
in YAML, examples, or Git.

## Running as a systemd user service

```bash
install -m 644 deploy/model-router.service.example ~/.config/systemd/user/model-router.service
systemctl --user daemon-reload
systemctl --user enable --now model-router
systemctl --user status model-router
journalctl --user -u model-router -n 50 --no-pager
```

Use `systemctl --user restart model-router` after code, YAML, registry, or
credential changes; `daemon-reload` after changing the unit file. Startup
requires valid local configuration but not upstream reachability. A
SIGKILL crash is restarted after five seconds; a clean SIGTERM stop is
intentionally not treated as a failure.

## Request/response behavior

`GET /v1/models` lists configured aliases only. `POST /v1/chat/completions`
resolves an exact, case-sensitive alias, replaces the model ID, and
forwards the remaining JSON fields. `POST /v1/audio/transcriptions`
accepts `multipart/form-data` with an uploaded `file` and a `model` alias,
rewrites `model` to the configured upstream ID, and forwards all other
form fields (such as `language`, `prompt`, `response_format`, `temperature`,
and `timestamp_granularities[]`) unchanged to `{backend.base_url}/audio/transcriptions`.
Responses, response extensions, upstream errors, and streaming SSE bytes
are relayed without imposing a lossy common schema; `[DONE]` is preserved.

### Thinking controls per adapter

| Generic field    | OpenRouter mapping      | LM Studio / openai_compatible |
| ---------------- | ----------------------- | ----------------------------- |
| `thinking_effort`   | `reasoning.effort`   | HTTP 400                      |
| `thinking_exclude`  | `reasoning.exclude`  | HTTP 400                      |
| Native `reasoning`  | forwarded unchanged  | HTTP 400 (openai_compatible: forward as-is)* |

\* On `openai_compatible` (Gemini and generic), a native `reasoning`
field alone is forwarded unchanged; only generic thinking fields are
rejected. Combining native `reasoning` with generic thinking fields
returns HTTP 400 before dispatch on every adapter. Unsupported controls
are never silently ignored.

### Streaming and errors

Streaming requests relay the upstream's `text/event-stream` bytes as
they arrive; long streams have no read deadline by design (a stalled
upstream holds a bounded pool slot; the pool is capped at 50
connections). Timeouts map to HTTP 504, connection failures to 502, and
a missing/blank `model` field is a 400; an unknown alias is 404. Error
bodies follow the OpenAI `{"error": {...}}` shape with an
`X-Request-ID` header.

### Authentication and network boundaries

- Default binding is `127.0.0.1:8080`; no router key is required on
  loopback. Clients that insist on an API-key field can use a non-secret
  placeholder.
- For LAN access, deliberately set `server.host` to the LAN address or
  `0.0.0.0`, set `server.api_key_env: MODEL_ROUTER_API_KEY`, add that key
  to `secrets.env`, and restrict the firewall to trusted clients. Never
  expose the router directly to the internet.
- Incoming authorization is replaced with the selected backend
  credential; transport headers such as `Host`, `Connection`, and
  incoming `Content-Length` are not forwarded. TLS verification to
  upstreams is always enabled.
- Logs contain request IDs and routing metadata — never prompts,
  completions, or credentials.

### Multimodal requests

OpenAI-style content parts (e.g. `{"type": "image_url", "image_url":
{"url": "data:image/jpeg;base64,..."}}`) pass through unchanged. The
router performs no image validation or fetching; the body is buffered
whole in memory and there is no request-size limit. Whether a model
accepts images is not validated locally; a vision-incapable model fails
upstream with the provider's error relayed.

## Usage log

An optional `usage_log` section appends one CSV row per completion
request (including upstream errors) to a local file:

```yaml
usage_log:
  path: ~/.local/share/model-router/usage.csv   # default
  include_cost: true                            # default
```

Section absent = disabled. Columns:
`timestamp_utc, request_id, alias, backend, upstream_model, status_code,
elapsed_ms, stream, prompt_tokens, completion_tokens, total_tokens,
cached_tokens, cost_usd, error`.

- `cached_tokens` comes from `prompt_tokens_details.cached_tokens` when
  the upstream provides it.
- With `include_cost: true`, the router injects
  `usage: {"include": true}` into **openrouter-backend** requests so
  `cost_usd` carries OpenRouter's actual dollar cost. A client-supplied
  `usage` key is preserved. Other backends are never modified; their
  `cost_usd` column stays empty.
- Streaming requests are logged with `stream=true`; when the upstream
  includes a `usage` object in the final SSE chunk (OpenRouter does when
  `usage.include` is set), token/cost columns are captured from it,
  otherwise they are empty.
- Rows are appended with the header written once; a write failure logs a
  warning and never affects the completion. Rotation is out of scope
  (~200 bytes per call).
- Prompts and completions are never written to the log — metadata only.

## Smoke test

`smoke_test.py` verifies every configured alias against a **running**
router: each alias must appear in `GET /v1/models`, and a one-token chat
completion must return the configured upstream model.

```bash
python smoke_test.py                                   # all aliases, default config
python smoke_test.py --only FastTest --expect FastTest=vendor/model
python smoke_test.py --config ~/.config/model-router/model_router.yaml \
    --url http://127.0.0.1:8080/v1
```

Remote-backend failures are hard failures; unreachable local (LM Studio)
backends degrade to warnings. Live calls cost fractions of a cent on
paid providers (`max_tokens=1`).

## enrich_models.py

A standalone utility that enriches an OpenRouter model-catalog CSV
(flattened `/api/v1/models` dump with columns `id`, `prompt_per_M`,
`completion_per_M`, `intelligence_index`, `coding_index`,
`agentic_index`) with cost and ranking columns:

```bash
python enrich_models.py --input or_all_models.csv --output enriched.csv \
    [--wp 0.75] [--wc 0.25] [--cap 10]
```

Appended columns:

- `combined_cost` = `wp * prompt_per_M + wc * completion_per_M`;
  free ($0), missing-price, and over-`cap` rows are left blank.
- `intelligence_norm`, `coding_norm`, `agentic_norm`: min-max normalized
  indices over all rows (blank if missing or degenerate).
- `cost_norm`: min-max normalized `combined_cost`, inverted (cheaper is
  higher); blank where `combined_cost` is blank.
- `rank_norm` = `cost_norm * max(intelligence_norm, coding_norm)`;
  blank if any ingredient is missing.
- `rank`: integer ordinal (1 = best) over rows with `Int_Cost_Ratio`,
  descending, ties broken by `id`.
- `Int_Cost_Ratio` = `max(intelligence_norm, coding_norm,
  agentic_norm)^2 / combined_cost` (raw dollars).
- `Coding_Cost_Ratio`, `Agentic_Cost_Ratio`, `Intel_Cost_Ratio`:
  per-role variants (`norm^2 / combined_cost`) so each router role ranks
  on its own benchmark axis.

Excluded rows remain in the file with blank new columns. No reordering,
no dedup. The utility is offline and stdlib-only.

## Tests and package build

```bash
python -m pytest -q            # offline, free
python -m pip install -e ".[dev]"
python -m build                # sdist + wheel into dist/
```

CI (GitHub Actions) runs the same offline suite on Python 3.11–3.14 and
builds the distributions. No provider credentials are used in CI.

## Upgrades, rollback, and troubleshooting

- Before updates, retain a known-good code revision and a protected
  backup of local configuration. Roll back project files, leave runtime
  configuration intact, and restart the service.
- Configuration is read once at startup; it is not hot-reloaded, and old
  requests do not automatically move to a new model. Removing or renaming
  an alias removes that ID from `/v1/models` and requires clients using
  it to be updated.
- If startup fails, `journalctl --user -u model-router -n 50 --no-pager`
  shows the validation error (duplicate key, unknown backend/adapter,
  missing credential variable, malformed port, etc.). The router
  validates local references at startup but does not query upstream
  catalogs or guarantee that a model is loaded or supports every
  requested feature.
- If the service must run before login:
  `loginctl enable-linger <user>`.

## Architecture

The binding design rule is deep modules with narrow interfaces, not more
files:

- `model_router/config.py` — `load_config(path)` owns YAML loading,
  duplicate-key rejection, registry resolution, environment credential
  lookup, and immutable validated configuration objects.
- `model_router/routing.py` — `ModelRouter` owns model listing and the
  complete resolve-normalize-forward lifecycle, including streaming
  usage capture.
- `model_router/adapters.py` — `get_adapter` owns thinking/reasoning
  field translation and per-adapter rejection rules.
- `model_router/upstream.py` — `UpstreamTransport` owns HTTP pooling,
  credentials, header filtering, framing, streaming, cancellation, and
  cleanup. No other module touches httpx.
- `model_router/app.py` — lifespan, authentication middleware, and thin
  HTTP handlers. `model_router/__main__.py` — CLI entry point only.

Dependency direction: HTTP/CLI → routing → adapters/config/transport.
Raw YAML and httpx internals do not cross those public contracts.

## Known limitations

- No request-size limit; large bodies are buffered in memory.
- Usage-log token/cost capture for streaming requests depends on the
  upstream sending a final SSE usage object (OpenRouter does when
  `usage.include` is set; Gemini does not).
- Configuration is not hot-reloaded.
- Some providers return HTTP 404 for a valid model ID when the account is
  excluded from it (e.g. zero-data-retention or regional policy rules).
  The router relays that 404 unchanged; a listing in `/v1/models`
  confirms configuration, not account-level upstream access.
- Single-process; no clustering or horizontal scaling story.
- Windows is not tested; the systemd example assumes a Linux host.

## License

MIT — see [LICENSE](LICENSE).
