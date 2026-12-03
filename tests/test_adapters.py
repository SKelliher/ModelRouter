import pytest

from model_router.adapters import RequestError, get_adapter


def test_openrouter_translates_and_preserves_fields():
    payload = {"model": "Alias", "messages": [], "tools": [{"type": "function"}], "thinking_effort": "low", "thinking_exclude": True}
    result = get_adapter("openrouter").normalize_chat(payload)
    assert result["reasoning"] == {"effort": "low", "exclude": True}
    assert result["tools"] == payload["tools"]
    assert "thinking_effort" not in result and "thinking_exclude" not in result


def test_native_reasoning_passes_through():
    payload = {"reasoning": {"effort": "high", "enabled": True}}
    assert get_adapter("openrouter").normalize_chat(payload) == payload


@pytest.mark.parametrize("payload", [
    {"reasoning": {}, "thinking_effort": "low"},
    {"thinking_exclude": False},
    {"reasoning": {"effort": "low"}},
])
def test_lmstudio_rejects_thinking(payload):
    with pytest.raises(RequestError):
        get_adapter("lmstudio").normalize_chat(payload)


def test_invalid_generic_values_fail():
    with pytest.raises(RequestError):
        get_adapter("openrouter").normalize_chat({"thinking_exclude": "yes"})
