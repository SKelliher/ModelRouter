import unittest
from unittest.mock import MagicMock, patch

import httpx

import smoke_test


class ResolveTests(unittest.TestCase):
    def test_resolve_aliases_uses_load_config(self):
        route = MagicMock()
        route.backend.name = "openrouter"
        route.backend.adapter = "openrouter"
        route.backend.base_url = "https://openrouter.ai/api/v1"
        route.model = "vendor/text"
        config = MagicMock()
        config.routes = {"Text": route}
        with patch.object(smoke_test, "load_config", return_value=config) as loader:
            resolved = smoke_test.resolve_aliases("/fake/router.yaml")
        assert resolved == {"Text": ("openrouter", "openrouter", "https://openrouter.ai/api/v1", "vendor/text")}
        # Credentials are not required for a read-only smoke tool.
        assert loader.call_args[1]["require_credentials"] is False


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


class MainTests(unittest.TestCase):
    CONFIG = {"Text": ("openrouter", "openrouter", "https://openrouter.ai/api/v1", "vendor/text"),
              "Local": ("lmstudio_local", "lmstudio", "http://127.0.0.1:1234/v1", "local-model")}

    def run_main(self, argv, session):
        with patch.object(smoke_test, "resolve_aliases", return_value=dict(self.CONFIG)), \
             patch.object(smoke_test.httpx, "Client") as cls:
            cls.return_value.__enter__.return_value = session
            return smoke_test.main(argv)

    def session(self, post_behavior):
        s = MagicMock()
        s.get.return_value = response(body={"data": [{"id": "Text"}, {"id": "Local"}]})
        s.post.side_effect = post_behavior
        return s

    def test_all_pass(self):
        s = self.session(lambda url, json=None, timeout=None: response(
            body={"model": "vendor/text" if json["model"] == "Text" else "local-model"}))
        assert self.run_main([], s) == 0

    def test_failure_returns_1(self):
        s = self.session(lambda *a, **k: response(body={"model": "wrong/model"}))
        assert self.run_main(["--only", "Text"], s) == 1

    def test_lmstudio_502_degrades_to_warning(self):
        def behavior(url, json=None, timeout=None):
            if json["model"] == "Local":
                return response(status=502, body="Cannot reach upstream backend")
            return response(body={"model": "vendor/text"})
        assert self.run_main([], self.session(behavior)) == 0

    def test_expect_override(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/new"}))
        assert self.run_main(["--only", "Text", "--expect", "Text=vendor/new"], s) == 0

    def test_alias_not_listed_fails_without_call(self):
        s = self.session(lambda *a, **k: response(body={"model": "vendor/text"}))
        s.get.return_value = response(body={"data": []})
        assert self.run_main(["--only", "Text"], s) == 1
        s.post.assert_not_called()

    def test_config_load_failure_returns_2(self):
        with patch.object(smoke_test, "resolve_aliases", side_effect=ValueError("bad yaml")):
            assert smoke_test.main([]) == 2


if __name__ == "__main__":
    unittest.main()
