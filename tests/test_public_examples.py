import re
from pathlib import Path

import pytest

from model_router.config import ConfigError, load_config

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "model_router.example.yaml"


def test_shipped_example_loads_without_credentials_or_registry():
    """The public example must load on a clean machine: no env vars set
    beyond the ambient ones, no registry file, no secrets."""
    config = load_config(EXAMPLE, require_credentials=False)
    assert config.server.host == "127.0.0.1"
    assert config.server.port == 8080
    assert "LocalTest" in config.routes
    assert config.routes["LocalTest"].model == "exact-upstream-model-id"
    assert config.routes["LocalTest"].backend.adapter == "openai_compatible"
    # No credential configured in the active example.
    assert config.routes["LocalTest"].backend.api_key is None
    assert config.server.api_key is None
    # The commented registry_path is inactive; nothing is loaded.
    assert config.usage_log is not None


def test_gemini_example_block_resolves_with_dummy_key(tmp_path, monkeypatch):
    """The Gemini backend/alias example (uncommented) must resolve against
    a dummy environment value — proving the documented YAML shape is valid
    and that `GEMINI_API` is the expected variable name."""
    text = EXAMPLE.read_text(encoding="utf-8")
    text = _uncomment(text, "gemini:", ("adapter:", "base_url:", "api_key_env:"))
    text = _uncomment(text, "GeminiLite:", ("backend:", "model:"))
    path = tmp_path / "gemini_example.yaml"
    path.write_text(text)
    monkeypatch.setenv("GEMINI_API", "dummy-not-a-real-key")
    config = load_config(path, require_credentials=True)
    route = config.routes["GeminiLite"]
    assert route.backend.name == "gemini"
    assert route.backend.adapter == "openai_compatible"
    assert route.backend.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert route.model == "gemini-2.0-flash"


def test_openrouter_example_block_resolves_with_dummy_key(tmp_path, monkeypatch):
    text = EXAMPLE.read_text(encoding="utf-8")
    text = _uncomment(text, "openrouter:", ("adapter:", "base_url:", "api_key_env:"))
    text = _uncomment(text, "OpenTest:", ("backend:", "model:"))
    path = tmp_path / "openrouter_example.yaml"
    path.write_text(text)
    monkeypatch.setenv("OPENROUTER_API", "dummy-not-a-real-key")
    config = load_config(path, require_credentials=True)
    route = config.routes["OpenTest"]
    assert route.backend.adapter == "openrouter"
    assert route.model == "vendor/model-id"


def test_registry_alias_example_requires_a_registry_file(tmp_path, monkeypatch):
    """Uncommenting the registry alias without registry_path must fail
    loudly rather than silently dropping the alias."""
    text = EXAMPLE.read_text(encoding="utf-8")
    text = _uncomment(text, "FastTest:", ("registry_label:",))
    path = tmp_path / "bad.yaml"
    path.write_text(text)
    with pytest.raises(ConfigError, match="registry"):
        load_config(path, require_credentials=False)


def test_no_private_paths_or_secrets_in_example():
    text = EXAMPLE.read_text(encoding="utf-8")
    # No LAN addresses or personal paths; credential *variable names* are
    # expected, but no credential values or private file references.
    assert "192.168." not in text
    assert "skelliher" not in text
    assert "Code/Python" not in text
    assert "=" not in "".join(
        line for line in text.splitlines()
        if re.match(r"^\s*\w*API\w*\s*:", line)
    )
    assert "GEMINI_API" in text and "OPENROUTER_API" in text


def _uncomment(text: str, header: str, body_lines: tuple[str, ...]) -> str:
    """Uncomment one indented `# name:` block plus its body lines.

    Handles blocks that sit under a parent key, e.g. a backend block inside
    `backends:` written as `  # gemini:` with `  #   adapter: ...` children.
    """
    out = []
    in_block = False
    for line in text.splitlines():
        header_match = re.match(r"^(\s*)#\s*" + re.escape(header) + r"\s*$", line)
        if header_match and not in_block:
            in_block = True
            header_indent = header_match.group(1)
            out.append(f"{header_indent}{header}")
            continue
        if in_block:
            body_match = re.match(rf"{re.escape(header_indent)}\s*#\s*(\S.*)$", line)
            if body_match and any(
                body_match.group(1).startswith(b) for b in body_lines
            ):
                # Body keys sit one indent level below the header.
                out.append(f"{header_indent}  {body_match.group(1)}")
                continue
            in_block = False
        out.append(line)
    return "\n".join(out) + "\n"
