from pathlib import Path

import pytest

from model_router.config import ConfigError, load_config


def write_config(tmp_path: Path, extra: str = "") -> Path:
    registry = tmp_path / "registry.yaml"
    registry.write_text("models:\n  Entry:\n    id: vendor/model\n    provider: remote\n")
    config = tmp_path / "router.yaml"
    config.write_text(
        f"""server: {{host: 127.0.0.1, port: 8080}}
registry_path: {registry}
backends:
  remote: {{adapter: openrouter, base_url: https://example.test/v1}}
  local: {{adapter: lmstudio, base_url: http://localhost:1234/v1}}
aliases:
  Stable: {{registry_label: Entry}}
  Direct: {{backend: local, model: exact-model}}
{extra}"""
    )
    return config


def test_resolves_registry_and_direct_aliases(tmp_path):
    config = load_config(write_config(tmp_path))
    assert config.routes["Stable"].model == "vendor/model"
    assert config.routes["Direct"].backend.name == "local"
    assert config.server.host == "127.0.0.1"


def test_rejects_duplicate_keys(tmp_path):
    path = write_config(tmp_path, "  Stable: {backend: local, model: another}\n")
    with pytest.raises(ConfigError, match="Duplicate YAML key"):
        load_config(path)


def test_rejects_unknown_adapter(tmp_path):
    path = write_config(tmp_path)
    path.write_text(path.read_text().replace("adapter: lmstudio", "adapter: missing"))
    with pytest.raises(ConfigError, match="Unknown adapter"):
        load_config(path)


def test_requires_configured_credential(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    path.write_text(path.read_text().replace("base_url: https://example.test/v1", "base_url: https://example.test/v1, api_key_env: TEST_MISSING_KEY"))
    monkeypatch.delenv("TEST_MISSING_KEY", raising=False)
    with pytest.raises(ConfigError, match="TEST_MISSING_KEY"):
        load_config(path)


def test_require_credentials_false_allows_missing_keys(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    path.write_text(path.read_text().replace("base_url: https://example.test/v1", "base_url: https://example.test/v1, api_key_env: TEST_MISSING_KEY"))
    monkeypatch.delenv("TEST_MISSING_KEY", raising=False)
    config = load_config(path, require_credentials=False)
    assert config.routes["Stable"].backend.api_key is None


def test_relative_registry_path_anchors_to_config_dir(tmp_path, monkeypatch):
    registry = tmp_path / "sub" / "registry.yaml"
    registry.parent.mkdir()
    registry.write_text("models:\n  Entry:\n    id: vendor/model\n    provider: remote\n")
    config = tmp_path / "router.yaml"
    config.write_text(
        """server: {host: 127.0.0.1, port: 8080}
registry_path: sub/registry.yaml
backends:
  remote: {adapter: openrouter, base_url: https://example.test/v1}
aliases:
  Stable: {registry_label: Entry}
"""
    )
    monkeypatch.chdir("/")  # CWD must not matter (F-07)
    assert load_config(config).routes["Stable"].model == "vendor/model"
