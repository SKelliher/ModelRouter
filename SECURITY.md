# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | yes       |

## Reporting a vulnerability

Report privately by email to the maintainer rather than opening a public
issue. Include a description, reproduction steps, and any relevant logs
(with secrets redacted). You can expect an initial response within a week;
coordinated disclosure timelines are negotiated case by case.

## Security model and secret handling

- The router binds to `127.0.0.1` by default and must not be exposed
  directly to the internet. LAN exposure is a deliberate configuration
  choice that requires `server.api_key_env` and a restricted firewall.
- Credentials live only in environment variables referenced by
  `api_key_env`. They are never written to YAML, logs, the usage CSV, or
  error messages. The router API key is compared with a constant-time
  HMAC comparison; `/healthz` is the only unauthenticated endpoint.
- Incoming `Authorization` headers are replaced, never forwarded. Only an
  explicit allowlist of transport headers is sent upstream, and only
  `content-type`, `cache-control`, and `x-request-id` come back.
- Prompts and completions are never logged or persisted. The usage CSV
  contains request metadata and token/cost counts only.
- TLS verification to upstreams is always enabled.
- When reporting, never include real API keys; redact them even in
  private reports where practical.
