import unittest

import httpx

from model_router.config import Backend
from model_router.upstream import UpstreamError, UpstreamTransport


class UpstreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_headers_body_stream_and_cleanup(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=httpx.ByteStream(b"data: ok\n\ndata: [DONE]\n\n"))

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        backend = Backend("remote", "openrouter", "https://example.test/v1", "backend-secret")
        result = await transport.forward(backend, {"stream": True}, {"authorization": "Bearer client", "host": "bad", "content-type": "application/json", "accept-encoding": "gzip"}, "id-1")
        chunks = [chunk async for chunk in result.stream]
        request = requests[0]
        assert request.headers["authorization"] == "Bearer backend-secret"
        assert request.headers["host"] == "example.test"
        assert request.url.path == "/v1/chat/completions"
        # F-01: the router always asks upstreams for uncompressed bodies,
        # regardless of what the client sent.
        assert request.headers["accept-encoding"] == "identity"
        assert b"".join(chunks).endswith(b"data: [DONE]\n\n")
        await transport.close()

    async def test_non_streaming_response(self):
        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(429, json={"error": {"message": "limited"}})))
        result = await transport.forward(Backend("local", "lmstudio", "http://local/v1"), {}, {}, "id")
        assert result.status_code == 429
        assert b"limited" in result.content
        await transport.close()

    async def test_timeout_maps_to_504(self):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with self.assertRaises(UpstreamError) as ctx:
            await transport.forward(Backend("remote", "openrouter", "https://example.test/v1", "k"), {}, {}, "id")
        assert ctx.exception.status_code == 504
        await transport.close()

    async def test_connect_failure_maps_to_502(self):
        def handler(request):
            raise httpx.ConnectError("refused", request=request)

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with self.assertRaises(UpstreamError) as ctx:
            await transport.forward(Backend("remote", "openrouter", "https://example.test/v1", "k"), {}, {}, "id")
        assert ctx.exception.status_code == 502
        await transport.close()

    async def test_stream_cleanup_closes_response(self):
        closed = []

        class TrackingStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"data: partial\n\n"

            async def aclose(self):
                closed.append(True)

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=TrackingStream())
            )
        )
        result = await transport.forward(Backend("remote", "openrouter", "https://example.test/v1", "k"), {"stream": True}, {}, "id")
        async for _ in result.stream:
            break  # client disconnects after the first chunk
        await result.stream.aclose()
        assert closed == [True]
        await transport.close()
