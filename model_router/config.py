from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Backend:
    name: str
    adapter: str
    base_url: str
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Route:
    alias: str
    backend: Backend
    model: str


@dataclass(frozen=True)
class UsageLogConfig:
    path: Path
    include_cost: bool = True


@dataclass(frozen=True)
class RouterConfig:
    server: ServerConfig
    routes: dict[str, Route]
    usage_log: UsageLogConfig | None = None


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.Node, deep: bool = False) -> dict:
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConfigError(f"Duplicate YAML key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            value = yaml.load(handle, Loader=_UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Cannot load {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")
    return value


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a mapping")
    return value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be a nonempty string")
    return value.strip()


def _credential(env_name: Any, owner: str, required: bool = True) -> str | None:
    if env_name is None:
        return None
    name = _text(env_name, f"{owner}.api_key_env")
    value = os.environ.get(name)
    if value is not None and value != value.strip():
        raise ConfigError(
            f"Credential {name} for {owner} must not have leading or trailing whitespace"
        )
    if not value:
        if not required:
            return None
        raise ConfigError(f"Required credential {name} for {owner} is not set")
    return value


def load_config(path: str | Path, *, require_credentials: bool = True) -> RouterConfig:
    config_path = Path(path).expanduser()
    raw = _load_yaml(config_path)
    server_raw = _mapping(raw.get("server", {}), "server")
    host = _text(server_raw.get("host", "127.0.0.1"), "server.host")
    port = server_raw.get("port", 8080)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError("server.port must be an integer from 1 to 65535")
    server = ServerConfig(
        host=host,
        port=port,
        api_key=_credential(server_raw.get("api_key_env"), "server", require_credentials),
    )

    backends: dict[str, Backend] = {}
    for name, value in _mapping(raw.get("backends"), "backends").items():
        name = _text(name, "backend name")
        item = _mapping(value, f"backends.{name}")
        base_url = _text(item.get("base_url"), f"backends.{name}.base_url").rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            raise ConfigError(f"backends.{name}.base_url must use HTTP or HTTPS")
        backends[name] = Backend(
            name=name,
            adapter=_text(item.get("adapter"), f"backends.{name}.adapter"),
            base_url=base_url,
            api_key=_credential(item.get("api_key_env"), f"backend {name}", require_credentials),
        )

    registry_path = raw.get("registry_path")
    registry: dict[str, Any] = {}
    if registry_path is not None:
        expanded = Path(_text(registry_path, "registry_path")).expanduser()
        if not expanded.is_absolute():
            # Anchor relative registry paths to the config file (resolved, so
            # a symlinked config anchors to its target's directory), not the
            # process working directory.
            expanded = config_path.resolve().parent / expanded
        registry = _mapping(_load_yaml(expanded).get("models"), f"{expanded} models")

    routes: dict[str, Route] = {}
    for alias, value in _mapping(raw.get("aliases"), "aliases").items():
        alias = _text(alias, "alias name")
        item = _mapping(value, f"aliases.{alias}")
        if "registry_label" in item:
            if "backend" in item or "model" in item:
                raise ConfigError(f"aliases.{alias} cannot mix registry_label with backend/model")
            label = _text(item["registry_label"], f"aliases.{alias}.registry_label")
            entry = _mapping(registry.get(label), f"registry model {label}")
            backend_name = _text(entry.get("provider"), f"registry model {label}.provider")
            model = _text(entry.get("id"), f"registry model {label}.id")
        else:
            backend_name = _text(item.get("backend"), f"aliases.{alias}.backend")
            model = _text(item.get("model"), f"aliases.{alias}.model")
        try:
            backend = backends[backend_name]
        except KeyError as exc:
            raise ConfigError(f"aliases.{alias} references unknown backend {backend_name}") from exc
        from .adapters import get_adapter

        try:
            get_adapter(backend.adapter)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        routes[alias] = Route(alias=alias, backend=backend, model=model)
    if not routes:
        raise ConfigError("At least one alias is required")

    usage_log = None
    if "usage_log" in raw:
        item = _mapping(raw["usage_log"], "usage_log")
        path = Path(
            _text(item.get("path", "~/.local/share/model-router/usage.csv"), "usage_log.path")
        ).expanduser()
        if not path.is_absolute():
            # Anchor relative usage-log paths to the config directory, same as
            # registry_path — never the process working directory.
            path = config_path.resolve().parent / path
        include_cost = item.get("include_cost", True)
        if not isinstance(include_cost, bool):
            raise ConfigError("usage_log.include_cost must be a boolean")
        usage_log = UsageLogConfig(path=path, include_cost=include_cost)

    return RouterConfig(server=server, routes=routes, usage_log=usage_log)
