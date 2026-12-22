# Changelog

All notable changes to ModelRouter are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[Semantic Versioning](https://semver.org/).

## 0.2.0 — 2026-12-22

### Added

- `POST /v1/audio/transcriptions` OpenAI-compatible multipart pass-through
  endpoint: resolves a case-sensitive `model` alias, rewrites it to the
  configured upstream model ID, and relays the uploaded `file` plus all
  other form fields (including repeated fields such as
  `timestamp_granularities[]`) to `{backend.base_url}/audio/transcriptions`.
- Usage logging support for `/v1/audio/transcriptions` requests (both JSON
  and plain-text/SRT/VTT upstream responses).
- `python-multipart>=0.0.9` runtime dependency for multipart form parsing.

### Changed

- Increased upstream HTTP write timeout from 30s to 60s to better accommodate
  multipart audio uploads while keeping the 300s read timeout unchanged.
- Factored shared header-preparation, HTTP dispatch, route-resolution, and
  request/usage-logging helpers inside `UpstreamTransport` and `ModelRouter`.

## 0.1.0 — 2026-12-03

Initial public release. (Artifacts rebuilt 2026-12-16 after a pre-publication
review; nothing was ever published, so the version is unchanged.)

### Fixed

- A non-ASCII Bearer Authorization header is rejected with 401 instead of
  raising an unhandled TypeError (the API-key comparison now encodes both
  sides to bytes).
- Failures while reading a non-streaming upstream response body are mapped to
  502/504 error envelopes instead of surfacing as raw server errors.
- Streaming usage capture no longer re-parses the SSE buffer per chunk;
  providers that emit a null usage object in every chunk no longer cause
  repeated full-buffer parsing, and the final non-null usage object wins.
- pyproject.toml declares setuptools>=77.0.3, the floor the PEP 639
  license expression actually requires.

### Security

- Credentials are excluded from dataclass repr output (tracebacks, logs).
- Credential values with leading/trailing whitespace are rejected at config
  load instead of being sent to the upstream.
- Relative usage_log.path values are anchored to the config file's
  directory, matching the existing registry_path behavior.

### Changed

- The forwarding allowlist no longer forwards the client's content-type
  header (httpx sets the correct one for the JSON body it builds).
- Upstream read timeout is bounded at 300 seconds instead of unlimited.
- Streaming upstreams are read with content decoding (aiter_bytes), so a
  compressed response from an intermediate proxy is decoded correctly.
- Client disconnects / cancellations during streaming are recorded as error
  rows in the usage log rather than clean 200 rows.
- smoke_test.py authenticates with the router API key when one is
  configured, classifies upstream 504s on LM Studio backends as warnings
  like 502s, and handles non-object JSON responses without crashing.

### Known limitations (deferred intentionally)

- YAML validation covers the shapes ModelRouter uses; unusual YAML features
  (merge keys, non-UTF-8 encodings) are not separately diagnosed.
- The usage CSV is designed for a single worker process; multi-worker
  deployments need external file locking.

### Features

- FastAPI service exposing stable, case-sensitive model aliases through
  OpenAI-compatible GET /v1/models and POST /v1/chat/completions.
- Three YAML-configured adapters: openai_compatible (transparent
  forwarding, used for Gemini and generic endpoints), openrouter
  (reasoning-field translation and actual-cost injection), and lmstudio
  (local-server thinking-field rejection).
- Direct backend/model aliases and optional registry-based aliases;
  strict YAML validation with duplicate-key rejection.
- Transparent streaming relay of server-sent events, [DONE] preserved;
  upstreams are always asked for uncompressed bodies.
- Optional per-request usage CSV: token counts, cached tokens, and
  OpenRouter actual dollar cost; streaming rows capture usage from the
  final SSE chunk when the upstream provides it.
- Optional router API key (constant-time comparison) with /healthz
  excluded; loopback-only by default.
- Offline pytest suite, smoke_test.py live alias checker, and
  enrich_models.py OpenRouter catalog enrichment utility.
