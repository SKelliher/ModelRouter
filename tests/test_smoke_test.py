import unittest
from unittest.mock import MagicMock, patch

import httpx

import smoke_test


class ResolveTests(unittest.TestCase):
    def test_resolve_config_uses_load_config(self):
        route = MagicMock()
        route.backend.name = "openrouter"
        route.backend.adapter = "openrouter"
        route.backend.base_url = "https://openrouter.ai/api/v1"
        route.model = "vendor/text"
        config = MagicMock()
        config.routes = {"Text": route}
        config.server.api_key = None
        with patch.object(smoke_test, "load_config", return_value=config) as loader:
            aliases, key = smoke_test.resolve_config("/fake/router.yaml")
        assert aliases == {"Text": ("openrouter", "openrouter", "https://openrouter.ai/api/v1", "vendor/text")}
        assert key is None
        # Credentials are not required for a read-only smoke tool.
        assert loader.call_args[1]["require_credentials"] is False

    def test_resolve_config_returns_router_key(self):
        config = MagicMock()
        config.routes = {}
        config.server.api_key = "router-secret"
        with patch.object(smoke_test, "load_config", return_value=config):
            _, key = smoke_test.resolve_config("/fake/router.yaml")
        assert key == "router-secret"


def response(status=200, body=None):
    r = MagicMock()
    r.status_code = status
    r.text = str(body)
    r.json.return_value = body or {}
    return r


class CheckAliasTests(unittest.TestCase):
    def test_pass(self):
        s = MagicMock()
        s.post.return_value = response(body={"model": "vendor/text"})
        status, detail = smoke_test.check_alias(s, "http://x/v1", "Text", "vendor/text", 5)
        assert status == "pass"
        assert s.post.call_args[1]["json"]["max_tokens"] == 1

    def test_mismatch_fails(self):
        s = MagicMock()
        s.post.return_value = response(body={"model": "vendor/other"})
        status, detail = smoke_test.check_alias(s, "http://x/v1", "Text", "vendor/text", 5)
        assert status == "fail" and "mismatch" in detail

    def test_http_error_fails(self):
        s = MagicMock()
        s.post.return_value = response(status=502, body="bad gateway")
        status, _ = smoke_test.check_alias(s, "http://x/v1", "Text", "vendor/text", 5)
        assert status == "fail"

    def test_unreachable_router_warns(self):
        s = MagicMock()
        s.post.side_effect = httpx.ConnectError("refused")
        status, _ = smoke_test.check_alias(s, "http://x/v1", "Text", "vendor/text", 5)
        assert status == "warn"

    def test_non_dict_json_fails_cleanly(self):
        s = MagicMock()
        s.post.return_value = response(body=["not", "a", "dict"])
        status, detail = smoke_test.check_alias(s, "http://x/v1", "Text", "vendor/text", 5)
        assert status == "fail" and "JSON object" in detail


class MainTests(unittest.TestCase):
    CONFIG = {"Text": ("openrouter", "openrouter", "https://openrouter.ai/api/v1", "vendor/text"),
              "Local": ("lmstudio_local", "lmstudio", "http://127.0.0.1:1234/v1", "local-model")}

    def run_main(self, argv, session, router_key=None):
        with patch.object(smoke_test, "resolve_config",
                          return_value=(dict(self.CONFIG), router_key)), \
             patch.object(smoke_test.httpx, "Client") as cls:
            cls.return_value.__enter__.return_value = session
            return smoke_test.main(argv), cls.call_args

    def session(self, post_behavior):
        s = MagicMock()
        s.get.return_value = response(body={"data": [{"id": "Text"}, {"id": "Local"}]})
        s.post.side_effect = post_behavior
        return s

    def test_all_pass(self):
        s = self.session(lambda url, json=None, timeout=None: response(
            body={"model": "vendor/text" if json["model"] == "Text" else "local-model"}))
        assert self.run_main([], s)[0] == 0

    def test_failure_returns_1(self):
        s = self.session(lambda *a, **k: response(body={"model": "wrong/model"}))
        assert self.run_main(["--only", "Text"], s)[0] == 1

    def test_lmstudio_502_degrades_to_warning(self):
        def behavior(url, json=None, timeout=None):
            if json["model"] == "Local":
                return response(status=502, body="Cannot reach upstream backend")
            return response(body={"model": "vendor/text"})
        assert self.run_main([], self.session(behavior))[0] == 0

    def test_lmstudio_504_degrades_to_warning(self):
        def behavior(url, json=None, timeout=None):
            if json["model"] == "Local":
                return response(status=504, body="Upstream request timed out")
            return response(body={"model": "vendor/text"})
        assert self.run_main([], self.session(behavior))[0] == 0

    def test_expect_override(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/new"}))
        assert self.run_main(["--only", "Text", "--expect", "Text=vendor/new"], s)[0] == 0

    def test_alias_not_listed_fails_without_call(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/text"}))
        s.get.return_value = response(body={"data": []})
        run, _ = self.run_main(["--only", "Text"], s)
        assert run == 1
        s.post.assert_not_called()

    def test_config_load_failure_returns_2(self):
        with patch.object(smoke_test, "resolve_config", side_effect=ValueError("bad yaml")):
            assert smoke_test.main([]) == 2

    def test_main_sends_bearer_when_router_key_configured(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/text"}))
        _, call_args = self.run_main([], s, router_key="router-secret")
        assert call_args[1]["headers"] == {"Authorization": "Bearer router-secret"}

    def test_main_no_headers_without_router_key(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/text"}))
        _, call_args = self.run_main([], s, router_key=None)
        assert call_args[1]["headers"] == {}


if __name__ == "__main__":
    unittest.main()
