from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("model_router")

FIELDNAMES = [
    "timestamp_utc",
    "request_id",
    "alias",
    "backend",
    "upstream_model",
    "status_code",
    "elapsed_ms",
    "stream",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "cost_usd",
    "error",
]


class UsageLogger:
    """Append one CSV row per completion request to a local usage log.

    Narrow interface: record() hides directory creation, header-on-first-write,
    response-body parsing, and CSV append. Logging failures are caught and
    warned about — they must never break a completion.
    """

    def __init__(self, path: Path, include_cost: bool = True) -> None:
        self._path = Path(path).expanduser()
        self.include_cost = include_cost

    def record(
        self,
        *,
        request_id: str,
        alias: str,
        backend: str,
        upstream_model: str,
        status_code: int,
        elapsed_ms: int,
        stream: bool,
        content: bytes | None,
        error: str | None = None,
        usage: dict | None = None,
    ) -> None:
        try:
            self._write_row(
                request_id=request_id,
                alias=alias,
                backend=backend,
                upstream_model=upstream_model,
                status_code=status_code,
                elapsed_ms=elapsed_ms,
                stream=stream,
                content=content,
                error=error,
                usage=usage,
            )
        except Exception as exc:  # noqa: BLE001 - logging must never break a completion
            logger.warning("usage log write failed for request_id=%s: %s", request_id, exc)

    def _write_row(self, *, content: bytes | None, usage: dict | None = None, **fields) -> None:
        usage_fields = self._usage_fields(usage) if usage is not None else self._extract_usage(content)
        row = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **fields,
            **usage_fields,
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        needs_header = not self._path.exists() or self._path.stat().st_size == 0
        with self._path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
            if needs_header:
                writer.writeheader()
            writer.writerow(row)

    @staticmethod
    def _usage_fields(usage: dict | None) -> dict:
        empty = {
            "prompt_tokens": "",
            "completion_tokens": "",
            "total_tokens": "",
            "cached_tokens": "",
            "cost_usd": "",
        }
        if not isinstance(usage, dict):
            return empty
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        cost = usage.get("cost")
        return {
            "prompt_tokens": usage.get("prompt_tokens", ""),
            "completion_tokens": usage.get("completion_tokens", ""),
            "total_tokens": usage.get("total_tokens", ""),
            "cached_tokens": cached if cached is not None else "",
            "cost_usd": cost if cost is not None else "",
        }

    @classmethod
    def _extract_usage(cls, content: bytes | None) -> dict:
        if not content:
            return cls._usage_fields(None)
        try:
            body = json.loads(content)
        except (ValueError, AttributeError):
            return cls._usage_fields(None)
        if not isinstance(body, dict):
            return cls._usage_fields(None)
        return cls._usage_fields(body.get("usage"))
