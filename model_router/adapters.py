from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


class RequestError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Adapter:
    name: str
    thinking: bool
    native_reasoning: bool

    def normalize_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = deepcopy(payload)
        generic = [key for key in ("thinking_effort", "thinking_exclude") if key in result]
        if "reasoning" in result and (generic or not self.native_reasoning):
            message = (
                "Use either native reasoning or generic thinking fields, not both"
                if generic
                else f"{self.name} does not support the native reasoning field"
            )
            raise RequestError(message)
        if generic and not self.thinking:
            raise RequestError(f"{self.name} does not support generic thinking controls")
        effort = result.pop("thinking_effort", None)
        exclude = result.pop("thinking_exclude", None)
        if effort is not None:
            if not isinstance(effort, str) or not effort:
                raise RequestError("thinking_effort must be a nonempty string")
            result.setdefault("reasoning", {})["effort"] = effort
        if exclude is not None:
            if not isinstance(exclude, bool):
                raise RequestError("thinking_exclude must be a boolean")
            result.setdefault("reasoning", {})["exclude"] = exclude
        return result


_ADAPTERS = {
    "openai_compatible": Adapter("openai_compatible", thinking=False, native_reasoning=False),
    "openrouter": Adapter("openrouter", thinking=True, native_reasoning=True),
    "lmstudio": Adapter("lmstudio", thinking=False, native_reasoning=False),
}


def get_adapter(name: str) -> Adapter:
    try:
        return _ADAPTERS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown adapter: {name}") from exc
