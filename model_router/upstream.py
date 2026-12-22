from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping, Sequence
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
            timeout=httpx.Timeout(connect=10.0, read=300.0, write=60.0, pool=10.0),
            verify=True,
        )

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _prepare_headers(
        backend: Backend,
        incoming_headers: Mapping[str, str],
        request_id: str,
    ) -> dict[str, str]:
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
        return headers

    async def _send(self, request: httpx.Request, *, stream: bool) -> UpstreamResponse:
        try:
            response = await self._client.send(request, stream=True)
            response_headers = {
                key: value
                for key, value in response.headers.items()
                if key.lower() in {"content-type", "cache-control", "x-request-id"}
            }
            if not stream:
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

    async def forward(
        self,
        backend: Backend,
        payload: dict[str, Any],
        incoming_headers: Mapping[str, str],
        request_id: str,
    ) -> UpstreamResponse:
        headers = self._prepare_headers(backend, incoming_headers, request_id)
        request = self._client.build_request(
            "POST", f"{backend.base_url}/chat/completions", json=payload, headers=headers
        )
        return await self._send(request, stream=bool(payload.get("stream", False)))

    async def forward_multipart(
        self,
        backend: Backend,
        path: str,
        data: Sequence[tuple[str, str]],
        files: Sequence[tuple[str, tuple[str, bytes, str]]],
        incoming_headers: Mapping[str, str],
        request_id: str,
    ) -> UpstreamResponse:
        headers = self._prepare_headers(backend, incoming_headers, request_id)
        # httpx requires form data as a mapping (repeated keys as list[str]);
        # passing a list of tuples falls into the deprecated raw-content path.
        form_data: dict[str, str | list[str]] = {}
        for key, value in data:
            existing = form_data.get(key)
            if existing is None:
                form_data[key] = value
            elif isinstance(existing, list):
                existing.append(value)
            else:
                form_data[key] = [existing, value]
        request = self._client.build_request(
            "POST", f"{backend.base_url}{path}", data=form_data, files=files, headers=headers
        )
        return await self._send(request, stream=False)
