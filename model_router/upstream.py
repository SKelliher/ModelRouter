from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Backend

logger = logging.getLogger("model_router")


class UpstreamError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class UpstreamResponse:
    status_code: int
    headers: Mapping[str, str]
    content: bytes | None = None
    stream: AsyncIterator[bytes] | None = None


class UpstreamTransport:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            timeout=httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0),
            verify=True,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def forward(
        self,
        backend: Backend,
        payload: dict[str, Any],
        incoming_headers: Mapping[str, str],
        request_id: str,
    ) -> UpstreamResponse:
        headers = {
            key: value
            for key, value in incoming_headers.items()
            if key.lower() in {"accept", "user-agent"}
        }
        # Ask upstreams for uncompressed bodies: some providers (Gemini) send
        # gzip bodies WITHOUT a Content-Encoding header, which neither httpx
        # nor downstream clients can detect or decode.
        headers["Accept-Encoding"] = "identity"
        headers["X-Request-ID"] = request_id
        if backend.api_key:
            headers["Authorization"] = f"Bearer {backend.api_key}"
        request = self._client.build_request(
            "POST", f"{backend.base_url}/chat/completions", json=payload, headers=headers
        )
        try:
            response = await self._client.send(request, stream=True)
            response_headers = {
                key: value
                for key, value in response.headers.items()
                if key.lower() in {"content-type", "cache-control", "x-request-id"}
            }
            if not payload.get("stream", False):
                # send(stream=True) returns at headers; reading the body can
                # still fail, so this read must share the error mapping above.
                try:
                    content = await response.aread()
                finally:
                    await response.aclose()
                return UpstreamResponse(
                    response.status_code, response_headers, content=content
                )
        except httpx.TimeoutException as exc:
            raise UpstreamError("Upstream request timed out", 504) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Cannot reach upstream backend: {exc}") from exc

        async def chunks() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()

        return UpstreamResponse(response.status_code, response_headers, stream=chunks())
