# Changelog

All notable changes to ModelRouter are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[Semantic Versioning](https://semver.org/).

## 0.1.0 — 2026-12-03

Initial public release.

- FastAPI service exposing stable, case-sensitive model aliases through
  OpenAI-compatible `GET /v1/models` and `POST /v1/chat/completions`.
- Three YAML-configured adapters: `openai_compatible` (transparent
  forwarding, used for Gemini and generic endpoints), `openrouter`
  (reasoning-field translation and actual-cost injection), and `lmstudio`
  (local-server thinking-field rejection).
- Direct `backend`/`model` aliases and optional registry-based aliases;
  strict YAML validation with duplicate-key rejection.
- Transparent streaming relay of server-sent events, `[DONE]` preserved;
  upstreams are always asked for uncompressed bodies.
- Optional per-request usage CSV: token counts, cached tokens, and
  OpenRouter actual dollar cost; streaming rows capture usage from the
  final SSE chunk when the upstream provides it.
- Optional router API key (constant-time comparison) with `/healthz`
  excluded; loopback-only by default.
- Offline pytest suite, `smoke_test.py` live alias checker, and
  `enrich_models.py` OpenRouter catalog enrichment utility.
