from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

ENV_PREFIX = "MKH__"


class ConfigError(ValueError):
    def __init__(self, path: str, reason: str):
        self.path = path
        super().__init__(f"{path}: {reason}")

    @classmethod
    def from_validation(cls, exc: ValidationError, prefix: str = "") -> "ConfigError":
        error = exc.errors(include_input=False, include_context=False)[0]
        path = ".".join(map(str, error["loc"]))
        return cls(".".join(filter(None, (prefix, path))), error["type"])


def _decode(loader: yaml.SafeLoader, node: Node, path: str, seen: set[Node]) -> Any:
    if node in seen:
        raise ConfigError(path, "YAML aliases are unsupported")
    seen.add(node)
    if isinstance(node, MappingNode):
        data = {}
        for key, child in node.value:
            if not isinstance(key, ScalarNode) or key.tag != loader.DEFAULT_SCALAR_TAG:
                raise ConfigError(path or "$", "expected a string key")
            name = _decode(loader, key, path, seen)
            field = f"{path}.{name}" if path else name
            if name in data:
                raise ConfigError(field, "duplicate key")
            data[name] = _decode(loader, child, field, seen)
        return data
    if isinstance(node, SequenceNode):
        return [
            _decode(loader, child, f"{path}.{i}", seen)
            for i, child in enumerate(node.value)
        ]
    if node.tag != loader.DEFAULT_SCALAR_TAG and node.tag != loader.resolve(
        ScalarNode, node.value, (True, False)
    ):
        raise ConfigError(path or "$", "invalid YAML tag")
    try:
        return loader.construct_object(node)
    except (yaml.YAMLError, ValueError, OverflowError):
        raise ConfigError(path or "$", "invalid YAML scalar") from None


def _parse(text: str, path: str = "") -> Any:
    try:
        loader = yaml.SafeLoader(text)
        try:
            node = loader.get_single_node()
            return _decode(loader, node, path, set()) if node else None
        finally:
            loader.dispose()
    except ConfigError:
        raise
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError):
        raise ConfigError(path or "$", "invalid YAML") from None


def _merge(base: dict[str, Any], layer: Mapping[str, Any]) -> None:
    for key, value in layer.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value


def load_layers(
    sources: Sequence[Path], env: Mapping[str, str], cli: Mapping[str, Any]
) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for source in sources:
        layer = _parse(source.read_text(encoding="utf-8"))
        if not isinstance(layer, dict):
            raise ConfigError("$", "expected a mapping")
        _merge(data, layer)
    overrides: set[str] = set()
    for key in sorted(env):
        if key.startswith(ENV_PREFIX):
            parts = key.removeprefix(ENV_PREFIX).lower().split("__")
            path = ".".join(parts)
            if path in overrides:
                raise ConfigError(path, "duplicate environment override")
            overrides.add(path)
            value = _parse(env[key], path)
            for part in reversed(parts):
                value = {part: value}
            _merge(data, value)
    _merge(data, cli)
    return data
