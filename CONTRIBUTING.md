# Contributing

Thanks for your interest in ModelRouter.

## Development setup

```bash
git clone https://github.com/SKelliher/ModelRouter.git
cd ModelRouter
python -m venv .venv && source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
```

The offline test suite makes no network calls and needs no credentials.
Live provider calls are never part of the test suite.

## Design constraints

ModelRouter follows a "deep modules, narrow interfaces" design rule:

- `config.py` owns the entire configuration lifecycle (YAML loading,
  duplicate-key rejection, registry resolution, credential lookup) behind
  one function, `load_config()`.
- `ModelRouter` (routing.py) owns the complete
  resolve-normalize-forward lifecycle for a request.
- `UpstreamTransport` (upstream.py) owns HTTP pooling, credential
  injection, header filtering, streaming, and cleanup; no other module
  touches httpx.
- `app.py` composes lifespan and thin HTTP handlers; `__main__.py` only
  starts Uvicorn.

The router deliberately does **not** have: prompt-based selection,
automatic fallback, retries, load balancing, configuration hot reload,
or prompt/completion logging. Please don't propose adding them casually —
each would change the router's security and data-destination guarantees.

Add a backend entirely in YAML when an existing adapter fits; add adapter
behavior only for real provider mappings, never one class per model.

## Pull requests

- Keep the public contracts (`load_config`, `ModelRouter`,
  `UpstreamTransport.forward`, the HTTP API, and the usage-log schema)
  stable unless the PR explicitly documents compatibility impact,
  migration, and rollback.
- Add or update tests for behavior changes; a bug fix should include a
  test that fails before the fix.
- Run `python -m pytest -q` before submitting; CI runs the same suite on
  Python 3.11–3.14 and builds the sdist/wheel.
- Never commit credentials, runtime YAML, usage CSVs, or machine-specific
  paths; `.gitignore` covers the common cases as defense in depth.

## Reporting issues

For bugs, include the router version, the failing request shape (without
prompt or completion content), and the relevant log lines. For security
issues, see [SECURITY.md](SECURITY.md) — do not open a public issue.
