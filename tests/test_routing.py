import unittest

from model_router.config import Backend, Route, RouterConfig, ServerConfig
from model_router.routing import ModelRouter, RequestContext, RoutingError
from model_router.upstream import UpstreamResponse


class FakeTransport:
    def __init__(self, response=None):
        self.calls = []
        self.response = response or UpstreamResponse(200, {"content-type": "application/json"}, b'{"provider_field": 1}')

    async def forward(self, backend, payload, headers, request_id):
        self.calls.append((backend, payload, headers, request_id))
        return self.response


class FakeUsageLogger:
    include_cost = False

    def __init__(self):
        self.rows = []

    def record(self, **fields):
        self.rows.append(fields)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        route = Route("Stable", backend, "vendor/model")
        self.transport = FakeTransport()
        self.router = ModelRouter(RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": route}), self.transport)
        self.context = RequestContext("request-1", {})

    async def test_rewrites_alias_and_forwards(self):
        result = await self.router.chat_completions({"model": "Stable", "messages": []}, self.context)
        assert result.content == b'{"provider_field": 1}'
        assert self.transport.calls[0][1]["model"] == "vendor/model"

    async def test_unknown_alias_never_dispatches(self):
        with self.assertRaises(RoutingError):
            await self.router.chat_completions({"model": "Missing"}, self.context)
        assert not self.transport.calls

    async def test_missing_model_is_400_not_404(self):
        with self.assertRaises(RoutingError) as ctx:
            await self.router.chat_completions({"messages": []}, self.context)
        assert ctx.exception.status_code == 400
        assert not self.transport.calls

    def test_lists_only_aliases(self):
        assert self.router.models()["data"][0]["id"] == "Stable"


class StreamingUsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_tee_records_usage_from_final_chunk(self):
        sse = (
            b'data: {"choices": [{"delta": {"content": "OK"}}]}\n\n'
            b'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6, "cost": 0.0001}}\n\n'
            b"data: [DONE]\n\n"
        )
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter(sse)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-9", {}))
        chunks = [chunk async for chunk in result.stream]
        assert b"".join(chunks) == sse  # stream content is unchanged by the tee
        assert len(usage_logger.rows) == 1
        row = usage_logger.rows[0]
        assert row["stream"] is True
        assert row["usage"]["prompt_tokens"] == 5
        assert row["usage"]["cost"] == 0.0001

    async def test_stream_without_usage_records_empty_usage(self):
        sse = b'data: {"choices": [{"delta": {"content": "OK"}}]}\n\ndata: [DONE]\n\n'
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter(sse)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-10", {}))
        [chunk async for chunk in result.stream]
        assert usage_logger.rows[0]["usage"] is None

    async def test_stream_tee_handles_usage_split_across_chunks(self):
        event = b'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}}\n\n'
        parts = [event[:20], event[20:45], event[45:], b"data: [DONE]\n\n"]  # splits the "usage" key itself
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter_many(parts)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-11", {}))
        chunks = [chunk async for chunk in result.stream]
        assert b"".join(chunks) == b"".join(parts)
        assert usage_logger.rows[0]["usage"]["prompt_tokens"] == 5

    async def test_client_disconnect_still_records_row(self):
        sse = b'data: {"choices": [{"delta": {"content": "OK"}}]}\n\ndata: [DONE]\n\n'
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter(sse)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-12", {}))
        async for _ in result.stream:
            break  # client goes away after the first chunk
        await result.stream.aclose()
        assert len(usage_logger.rows) == 1

    async def test_midstream_failure_records_error_row(self):
        async def failing():
            yield b'data: {"choices": [{"delta": {"content": "OK"}}]}\n\n'
            raise RuntimeError("upstream dropped")

        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=failing()))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-13", {}))
        with self.assertRaises(RuntimeError):
            [chunk async for chunk in result.stream]
        assert len(usage_logger.rows) == 1
        assert "dropped" in usage_logger.rows[0]["error"]

    async def test_multi_usage_stream_uses_last_usage(self):
        # A provider that emits usage in every chunk (with `"usage": null` in
        # most) must not re-parse the buffer per chunk, and the final non-null
        # usage wins (B-3).
        null_chunk = b'data: {"choices": [{"delta": {"content": "x"}}], "usage": null}\n\n'
        final = b'data: {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11, "cost": 0.01}}\n\n'
        parts = [null_chunk] * 50 + [final, b"data: [DONE]\n\n"]
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter_many(parts)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-14", {}))
        chunks = [chunk async for chunk in result.stream]
        assert b"".join(chunks) == b"".join(parts)
        assert usage_logger.rows[0]["usage"]["prompt_tokens"] == 9
        assert usage_logger.rows[0]["usage"]["cost"] == 0.01

    async def test_usage_null_only_stream_records_empty_usage(self):
        # `"usage": null` in every chunk: the tee must record an empty usage
        # rather than re-scanning or raising (B-3).
        parts = [b'data: {"choices": [{"delta": {"content": "x"}}], "usage": null}\n\n'] * 3
        parts.append(b"data: [DONE]\n\n")
        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=_aiter_many(parts)))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-15", {}))
        [chunk async for chunk in result.stream]
        assert usage_logger.rows[0]["usage"] is None

    async def test_client_disconnect_records_error_row(self):
        # A CancelledError/GeneratorExit (client disconnect) is not a clean
        # 200: it must be recorded as an error row (S-2).
        import asyncio

        async def cancelling():
            yield b'data: {"choices": [{"delta": {"content": "OK"}}]}\n\n'
            raise asyncio.CancelledError()

        transport = FakeTransport(UpstreamResponse(200, {"content-type": "text/event-stream"}, stream=cancelling()))
        usage_logger = FakeUsageLogger()
        backend = Backend("remote", "openrouter", "https://example.test/v1")
        router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": Route("Stable", backend, "vendor/model")}),
            transport,
            usage_logger,
        )
        result = await router.chat_completions({"model": "Stable", "stream": True}, RequestContext("req-16", {}))
        with self.assertRaises(asyncio.CancelledError):
            [chunk async for chunk in result.stream]
        await result.stream.aclose()
        assert len(usage_logger.rows) == 1
        assert "CancelledError" in usage_logger.rows[0]["error"]


async def _aiter(data: bytes):
    yield data


async def _aiter_many(parts):
    for part in parts:
        yield part
