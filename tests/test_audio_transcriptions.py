import unittest

import httpx
from fastapi.testclient import TestClient

from model_router.app import create_app
from model_router.config import Backend, Route, RouterConfig, ServerConfig
from model_router.routing import ModelRouter, MultipartFile, RequestContext, RoutingError
from model_router.upstream import UpstreamError, UpstreamResponse, UpstreamTransport
from model_router.usage_log import UsageLogger


class FakeMultipartTransport:
    def __init__(self, response=None, exc=None):
        self.calls = []
        self.response = response or UpstreamResponse(
            200, {"content-type": "application/json"}, b'{"text": "hello world"}'
        )
        self.exc = exc

    async def forward_multipart(self, backend, path, data, files, headers, request_id):
        self.calls.append((backend, path, list(data), list(files), headers, request_id))
        if self.exc is not None:
            raise self.exc
        return self.response


class FakeUsageLogger:
    include_cost = False

    def __init__(self):
        self.rows = []

    def record(self, **fields):
        self.rows.append(fields)


class AudioRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = Backend("whisper", "openai_compatible", "https://audio.test/v1", "secret-key")
        self.route = Route("Transcribe", self.backend, "whisper-large-v3")
        self.transport = FakeMultipartTransport()
        self.usage_logger = FakeUsageLogger()
        self.router = ModelRouter(
            RouterConfig(ServerConfig("127.0.0.1", 8080), {"Transcribe": self.route}),
            self.transport,
            self.usage_logger,
        )
        self.context = RequestContext("req-audio-1", {"user-agent": "test-client"})
        self.file = MultipartFile("file", "clip.mp3", b"ID3fake-mp3-bytes", "audio/mpeg")

    async def test_rewrites_alias_preserves_fields_and_records_usage(self):
        fields = [
            ("model", "Transcribe"),
            ("language", "en"),
            ("prompt", "verbatim"),
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
        ]
        result = await self.router.audio_transcriptions(fields, self.file, self.context)
        assert result.status_code == 200
        assert result.content == b'{"text": "hello world"}'
        assert len(self.transport.calls) == 1
        backend, path, data, files, _headers, req_id = self.transport.calls[0]
        assert backend is self.backend
        assert path == "/audio/transcriptions"
        assert req_id == "req-audio-1"
        assert ("model", "whisper-large-v3") in data
        assert ("model", "Transcribe") not in data
        assert ("language", "en") in data
        assert ("timestamp_granularities[]", "word") in data
        assert ("timestamp_granularities[]", "segment") in data
        assert files == [("file", ("clip.mp3", b"ID3fake-mp3-bytes", "audio/mpeg"))]
        assert len(self.usage_logger.rows) == 1
        row = self.usage_logger.rows[0]
        assert row["alias"] == "Transcribe"
        assert row["upstream_model"] == "whisper-large-v3"
        assert row["status_code"] == 200
        assert row["stream"] is False

    async def test_missing_model_is_400_and_never_dispatches(self):
        with self.assertRaises(RoutingError) as ctx:
            await self.router.audio_transcriptions([("language", "en")], self.file, self.context)
        assert ctx.exception.status_code == 400
        assert not self.transport.calls

    async def test_unknown_alias_is_404_and_never_dispatches(self):
        with self.assertRaises(RoutingError) as ctx:
            await self.router.audio_transcriptions([("model", "Nope")], self.file, self.context)
        assert ctx.exception.status_code == 404
        assert not self.transport.calls

    async def test_upstream_error_is_logged_and_reraised(self):
        self.transport.exc = UpstreamError("Upstream request timed out", 504)
        with self.assertRaises(UpstreamError) as ctx:
            await self.router.audio_transcriptions([("model", "Transcribe")], self.file, self.context)
        assert ctx.exception.status_code == 504
        assert len(self.usage_logger.rows) == 1
        assert self.usage_logger.rows[0]["status_code"] == 504
        assert "timed out" in self.usage_logger.rows[0]["error"]


class AudioUpstreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_forward_multipart_sets_headers_path_and_body(self):
        captured = []

        def handler(request):
            captured.append(request)
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"plain transcript")

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        backend = Backend("whisper", "openai_compatible", "https://audio.test/v1", "backend-secret")
        result = await transport.forward_multipart(
            backend,
            "/audio/transcriptions",
            [
                ("model", "whisper-1"),
                ("response_format", "text"),
                ("timestamp_granularities[]", "word"),
                ("timestamp_granularities[]", "segment"),
            ],
            [("file", ("sample.mp3", b"AUDIOBYTES", "audio/mpeg"))],
            {"authorization": "Bearer client", "host": "evil", "user-agent": "ua"},
            "req-42",
        )
        assert result.status_code == 200
        assert result.content == b"plain transcript"
        assert result.headers["content-type"] == "text/plain"
        req = captured[0]
        assert req.url.path == "/v1/audio/transcriptions"
        assert req.headers["authorization"] == "Bearer backend-secret"
        assert req.headers["accept-encoding"] == "identity"
        assert req.headers["x-request-id"] == "req-42"
        assert req.headers["content-type"].startswith("multipart/form-data; boundary=")
        assert b"AUDIOBYTES" in req.content
        assert b"whisper-1" in req.content
        assert b"word" in req.content
        assert b"segment" in req.content
        await transport.close()

    async def test_forward_multipart_timeout_maps_to_504(self):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        transport = UpstreamTransport()
        await transport.close()
        transport._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        backend = Backend("whisper", "openai_compatible", "https://audio.test/v1", "k")
        with self.assertRaises(UpstreamError) as ctx:
            await transport.forward_multipart(
                backend, "/audio/transcriptions", [("model", "m")], [("file", ("a.mp3", b"x", "audio/mpeg"))], {}, "id"
            )
        assert ctx.exception.status_code == 504
        await transport.close()


def _app_config(key=None):
    backend = Backend("whisper", "openai_compatible", "https://audio.test/v1")
    return RouterConfig(
        ServerConfig("127.0.0.1", 8080, key),
        {"Transcribe": Route("Transcribe", backend, "whisper-large-v3")},
    )


def test_audio_endpoint_relays_multipart_and_plain_text(tmp_path):
    usage_csv = tmp_path / "usage.csv"
    app = create_app(_app_config())
    with TestClient(app) as client:
        fake = FakeMultipartTransport(
            UpstreamResponse(200, {"content-type": "text/plain; charset=utf-8"}, b"hello transcript")
        )
        app.state.router._transport = fake
        app.state.router._usage_logger = UsageLogger(usage_csv, include_cost=False)
        resp = client.post(
            "/v1/audio/transcriptions",
            data={"model": "Transcribe", "response_format": "text", "language": "en"},
            files={"file": ("clip.mp3", b"MP3DATA", "audio/mpeg")},
        )
    assert resp.status_code == 200
    assert resp.text == "hello transcript"
    assert resp.headers["x-request-id"]
    assert fake.calls[0][1] == "/audio/transcriptions"
    assert ("model", "whisper-large-v3") in fake.calls[0][2]
    assert usage_csv.exists()
    csv_text = usage_csv.read_text(encoding="utf-8")
    assert "Transcribe,whisper,whisper-large-v3,200" in csv_text


def test_audio_endpoint_validation_errors():
    with TestClient(create_app(_app_config())) as client:
        # Non-multipart body -> 400
        bad_ct = client.post("/v1/audio/transcriptions", json={"model": "Transcribe"})
        assert bad_ct.status_code == 400
        assert bad_ct.json()["error"]["type"] == "model_router_error"

        # Missing file -> 400
        no_file = client.post(
            "/v1/audio/transcriptions",
            files={"other": ("note.txt", b"hi", "text/plain")},
            data={"model": "Transcribe"},
        )
        assert no_file.status_code == 400

        # Unknown alias -> 404
        unknown = client.post(
            "/v1/audio/transcriptions",
            data={"model": "Missing"},
            files={"file": ("clip.mp3", b"MP3DATA", "audio/mpeg")},
        )
        assert unknown.status_code == 404


def test_audio_endpoint_enforces_router_api_key():
    with TestClient(create_app(_app_config("router-secret"))) as client:
        unauth = client.post(
            "/v1/audio/transcriptions",
            data={"model": "Transcribe"},
            files={"file": ("clip.mp3", b"MP3DATA", "audio/mpeg")},
        )
        assert unauth.status_code == 401
