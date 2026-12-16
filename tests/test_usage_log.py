import csv
import json
import tempfile
import unittest
from pathlib import Path

from model_router.config import Backend, Route, RouterConfig, ServerConfig
from model_router.routing import ModelRouter, RequestContext
from model_router.upstream import UpstreamError, UpstreamResponse
from model_router.usage_log import UsageLogger

USAGE_BODY = json.dumps({
    "choices": [],
    "usage": {
        "prompt_tokens": 100,
        "completion_tokens": 25,
        "total_tokens": 125,
        "prompt_tokens_details": {"cached_tokens": 40},
        "cost": 0.00042,
    },
}).encode()


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class UsageLoggerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "nested" / "usage.csv"
        self.logger = UsageLogger(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, **overrides):
        fields = dict(
            request_id="req-1", alias="Stable", backend="remote",
            upstream_model="vendor/model", status_code=200, elapsed_ms=12,
            stream=False, content=USAGE_BODY,
        )
        fields.update(overrides)
        self.logger.record(**fields)

    def test_writes_header_and_full_usage_row(self):
        self.record()
        self.record(request_id="req-2")
        rows = read_rows(self.path)
        assert len(rows) == 2
        row = rows[0]
        assert row["alias"] == "Stable"
        assert row["prompt_tokens"] == "100"
        assert row["completion_tokens"] == "25"
        assert row["total_tokens"] == "125"
        assert row["cached_tokens"] == "40"
        assert row["cost_usd"] == "0.00042"
        assert row["error"] == ""

    def test_missing_usage_leaves_token_columns_empty(self):
        self.record(content=b'{"provider_field": 1}')
        row = read_rows(self.path)[0]
        assert row["prompt_tokens"] == "" and row["cost_usd"] == ""

    def test_non_json_body_does_not_raise(self):
        self.record(content=b"not json")
        assert read_rows(self.path)[0]["prompt_tokens"] == ""

    def test_non_dict_json_body_does_not_raise(self):
        self.record(content=b'["a", "b"]')
        assert read_rows(self.path)[0]["prompt_tokens"] == ""

    def test_none_content_stream_row(self):
        self.record(content=None, stream=True)
        row = read_rows(self.path)[0]
        assert row["stream"] == "True" and row["prompt_tokens"] == ""

    def test_usage_dict_parameter_wins_over_content(self):
        self.record(content=None, stream=True,
                    usage={"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10,
                           "prompt_tokens_details": {"cached_tokens": 2}, "cost": 0.5})
        row = read_rows(self.path)[0]
        assert row["prompt_tokens"] == "7"
        assert row["cached_tokens"] == "2"
        assert row["cost_usd"] == "0.5"

    def test_error_row(self):
        self.record(content=None, status_code=502, error="Cannot reach upstream backend")
        row = read_rows(self.path)[0]
        assert row["status_code"] == "502"
        assert "upstream" in row["error"]

    def test_unwritable_path_never_raises(self):
        blocked = UsageLogger(Path("/proc/definitely/not/writable/usage.csv"))
        blocked.record(  # must not raise
            request_id="r", alias="a", backend="b", upstream_model="m",
            status_code=200, elapsed_ms=1, stream=False, content=None,
        )


class RoutingUsageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "usage.csv"
        self.backend = Backend("remote", "openrouter", "https://example.test/v1")
        route = Route("Stable", self.backend, "vendor/model")
        self.config = RouterConfig(ServerConfig("127.0.0.1", 8080), {"Stable": route})
        self.context = RequestContext("request-1", {})

    def tearDown(self):
        self.tmp.cleanup()

    def make_router(self, response=None, error=None, include_cost=True):
        logger = UsageLogger(self.path, include_cost=include_cost)

        class FakeTransport:
            def __init__(self):
                self.payloads = []

            async def forward(inner, backend, payload, headers, request_id):
                inner.payloads.append(payload)
                if error is not None:
                    raise error
                return response

        transport = FakeTransport()
        router = ModelRouter(self.config, transport, logger)
        return router, transport

    def ok_response(self):
        return UpstreamResponse(200, {"content-type": "application/json"}, USAGE_BODY)

    async def test_success_logs_row_and_injects_usage_include(self):
        router, transport = self.make_router(response=self.ok_response())
        await router.chat_completions({"model": "Stable", "messages": []}, self.context)
        assert transport.payloads[0]["usage"] == {"include": True}
        row = read_rows(self.path)[0]
        assert row["alias"] == "Stable" and row["cost_usd"] == "0.00042"

    async def test_client_usage_key_wins(self):
        router, transport = self.make_router(response=self.ok_response())
        await router.chat_completions(
            {"model": "Stable", "messages": [], "usage": {"include": False}}, self.context
        )
        assert transport.payloads[0]["usage"] == {"include": False}

    async def test_include_cost_false_skips_injection(self):
        router, transport = self.make_router(response=self.ok_response(), include_cost=False)
        await router.chat_completions({"model": "Stable", "messages": []}, self.context)
        assert "usage" not in transport.payloads[0]

    async def test_upstream_error_logs_row_and_reraises(self):
        router, _ = self.make_router(error=UpstreamError("Cannot reach upstream backend"))
        with self.assertRaises(UpstreamError):
            await router.chat_completions({"model": "Stable", "messages": []}, self.context)
        row = read_rows(self.path)[0]
        assert row["status_code"] == "502" and "upstream" in row["error"]

    async def test_no_logger_means_no_injection(self):
        class FakeTransport:
            def __init__(self):
                self.payloads = []

            async def forward(inner, backend, payload, headers, request_id):
                inner.payloads.append(payload)
                return UpstreamResponse(200, {}, b"{}")

        transport = FakeTransport()
        router = ModelRouter(self.config, transport)
        await router.chat_completions({"model": "Stable", "messages": []}, self.context)
        assert "usage" not in transport.payloads[0]
        assert not self.path.exists()


class ConfigUsageLogTests(unittest.TestCase):
    BASE = """
server: {host: 127.0.0.1, port: 8080}
backends:
  remote: {adapter: openrouter, base_url: https://example.test/v1}
aliases:
  Stable: {backend: remote, model: vendor/model}
"""

    def load(self, extra):
        from model_router.config import load_config
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "router.yaml"
            path.write_text(self.BASE + extra)
            return load_config(path)

    def test_absent_section_disables(self):
        assert self.load("").usage_log is None

    def test_section_parsed_with_defaults(self):
        cfg = self.load("usage_log: {}\n")
        assert cfg.usage_log.include_cost is True
        assert str(cfg.usage_log.path).endswith(".local/share/model-router/usage.csv")

    def test_explicit_path_and_include_cost(self):
        cfg = self.load("usage_log: {path: /tmp/custom.csv, include_cost: false}\n")
        assert str(cfg.usage_log.path) == "/tmp/custom.csv"
        assert cfg.usage_log.include_cost is False

    def test_invalid_include_cost_rejected(self):
        from model_router.config import ConfigError
        with self.assertRaises(ConfigError):
            self.load("usage_log: {include_cost: yes-please}\n")


if __name__ == "__main__":
    unittest.main()
