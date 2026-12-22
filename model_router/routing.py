from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from typing import Any, Mapping

from .adapters import get_adapter
from .config import Route, RouterConfig
from .upstream import UpstreamError, UpstreamResponse, UpstreamTransport

logger = logging.getLogger("model_router")


class RoutingError(ValueError):
    def __init__(self, message: str, status_code: int = 404):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class RequestContext:
    request_id: str
    headers: Mapping[str, str]


@dataclass(frozen=True)
class MultipartFile:
    field: str
    filename: str
    content: bytes
    content_type: str


def _latest_sse_usage(buffer: bytes) -> dict | None:
    """Return the last usage object found in buffered SSE data lines, if any."""
    usage = None
    for line in buffer.decode("utf-8", "ignore").splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("usage"), dict):
            usage = event["usage"]
    return usage


class ModelRouter:
    def __init__(self, config: RouterConfig, transport: UpstreamTransport, usage_logger=None):
        self._config = config
        self._transport = transport
        self._usage_logger = usage_logger

    def models(self) -> dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {"id": alias, "object": "model", "created": 0, "owned_by": "model-router"}
                for alias in sorted(self._config.routes)
            ],
        }

    def _resolve_route(self, alias: Any) -> tuple[str, Route]:
        if not isinstance(alias, str) or not alias.strip():
            raise RoutingError("Request must include a model alias", 400)
        if alias not in self._config.routes:
            raise RoutingError(f"Unknown model alias: {alias}")
        return alias, self._config.routes[alias]

    def _log_and_record(
        self,
        *,
        context: RequestContext,
        alias: str,
        route: Route,
        status_code: int,
        elapsed_ms: int,
        stream: bool,
        content: bytes | None,
        error: str | None = None,
    ) -> None:
        logger.info(
            "request_id=%s alias=%s backend=%s upstream_model=%s status=%d elapsed_ms=%d",
            context.request_id,
            alias,
            route.backend.name,
            route.model,
            status_code,
            elapsed_ms,
        )
        if self._usage_logger is not None:
            self._usage_logger.record(
                request_id=context.request_id,
                alias=alias,
                backend=route.backend.name,
                upstream_model=route.model,
                status_code=status_code,
                elapsed_ms=elapsed_ms,
                stream=stream,
                content=content,
                error=error,
            )

    async def chat_completions(
        self, payload: dict[str, Any], context: RequestContext
    ) -> UpstreamResponse:
        started = time.monotonic()
        alias, route = self._resolve_route(payload.get("model"))
        adapter = get_adapter(route.backend.adapter)
        normalized = adapter.normalize_chat(payload)
        normalized["model"] = route.model
        if (
            self._usage_logger is not None
            and self._usage_logger.include_cost
            and route.backend.adapter == "openrouter"
        ):
            # Ask OpenRouter for actual dollar cost; a client-supplied usage key wins.
            normalized.setdefault("usage", {"include": True})
        try:
            response = await self._transport.forward(
                route.backend, normalized, context.headers, context.request_id
            )
        except UpstreamError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self._log_and_record(
                context=context,
                alias=alias,
                route=route,
                status_code=exc.status_code,
                elapsed_ms=elapsed_ms,
                stream=bool(payload.get("stream", False)),
                content=None,
                error=str(exc),
            )
            raise
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if response.stream is not None:
            logger.info(
                "request_id=%s alias=%s backend=%s upstream_model=%s status=%d elapsed_ms=%d",
                context.request_id,
                alias,
                route.backend.name,
                route.model,
                response.status_code,
                elapsed_ms,
            )
            if self._usage_logger is not None:
                # Usage arrives in the final SSE chunk, after forward() returns;
                # tee the stream and record the row when it completes.
                return replace(
                    response,
                    stream=self._tee_stream_for_usage(
                        response, alias=alias, route=route, context=context, started=started
                    ),
                )
            return response
        self._log_and_record(
            context=context,
            alias=alias,
            route=route,
            status_code=response.status_code,
            elapsed_ms=elapsed_ms,
            stream=False,
            content=response.content,
        )
        return response

    async def audio_transcriptions(
        self,
        fields: Sequence[tuple[str, str]],
        file: MultipartFile,
        context: RequestContext,
    ) -> UpstreamResponse:
        started = time.monotonic()
        raw_alias = None
        for key, value in fields:
            if key == "model":
                raw_alias = value
        alias, route = self._resolve_route(raw_alias)
        rewritten = [(k, v) for k, v in fields if k != "model"]
        rewritten.append(("model", route.model))
        files = [(file.field, (file.filename, file.content, file.content_type))]
        try:
            response = await self._transport.forward_multipart(
                route.backend,
                "/audio/transcriptions",
                rewritten,
                files,
                context.headers,
                context.request_id,
            )
        except UpstreamError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self._log_and_record(
                context=context,
                alias=alias,
                route=route,
                status_code=exc.status_code,
                elapsed_ms=elapsed_ms,
                stream=False,
                content=None,
                error=str(exc),
            )
            raise
        elapsed_ms = int((time.monotonic() - started) * 1000)
        self._log_and_record(
            context=context,
            alias=alias,
            route=route,
            status_code=response.status_code,
            elapsed_ms=elapsed_ms,
            stream=False,
            content=response.content,
        )
        return response

    async def _tee_stream_for_usage(
        self,
        response: UpstreamResponse,
        *,
        alias: str,
        route: Route,
        context: RequestContext,
        started: float,
    ) -> AsyncIterator[bytes]:
        usage = None
        buffer = b""
        error = None
        try:
            async for chunk in response.stream:
                buffer += chunk
                if len(buffer) > 65536:
                    # Usage metadata rides in the final events; a bounded tail
                    # window is enough and keeps memory flat on long streams.
                    buffer = buffer[-32768:]
                    # Parse only on the trim and in the finally block below:
                    # per-chunk substring scans force a full-buffer re-parse on
                    # providers that emit `"usage": null` in every chunk.
                    parsed = _latest_sse_usage(buffer)
                    if parsed is not None:
                        usage = parsed
                yield chunk
        except BaseException as exc:
            # Mid-stream upstream failure: record it instead of logging a
            # clean-looking 200 row for a broken stream. BaseException covers
            # cancellation and generator exit (client disconnects), not just
            # ordinary errors.
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            # Deterministic upstream connection release; otherwise the inner
            # transport generator is abandoned to GC finalization. Guarded so
            # an aclose() failure cannot drop the usage row itself.
            try:
                await response.stream.aclose()
            except BaseException:
                logger.debug("upstream stream aclose() failed", exc_info=True)
            parsed = _latest_sse_usage(buffer)
            if parsed is not None:
                usage = parsed
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self._usage_logger.record(
                request_id=context.request_id,
                alias=alias,
                backend=route.backend.name,
                upstream_model=route.model,
                status_code=response.status_code,
                elapsed_ms=elapsed_ms,
                stream=True,
                content=None,
                error=error,
                usage=usage,
            )
