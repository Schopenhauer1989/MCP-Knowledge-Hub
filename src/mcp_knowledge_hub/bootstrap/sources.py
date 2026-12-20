from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode


class ConfigError(ValueError):
    def __init__(self, path: str, reason: str):
        self.path = path
        super().__init__(f"{path}: {reason}")


def _decode(loader: yaml.SafeLoader, node: Node, path: str, seen: set[Node]) -> Any:
    if node in seen:
        raise ConfigError(path, "YAML aliases are unsupported")
    seen.add(node)
    if isinstance(node, MappingNode):
        data = {}
        for key, child in node.value:
            if not isinstance(key, ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ConfigError(path or "$", "expected a string key")
            field = f"{path}.{key.value}" if path else key.value
            if key.value in data:
                raise ConfigError(field, "duplicate key")
            data[key.value] = _decode(loader, child, field, seen)
        return data
    if isinstance(node, SequenceNode):
        return [
            _decode(loader, child, f"{path}.{i}", seen)
            for i, child in enumerate(node.value)
        ]
    return loader.construct_object(node)


def _parse(text: str, path: str = "") -> Any:
    try:
        loader = yaml.SafeLoader(text)
        try:
            node = loader.get_single_node()
            return _decode(loader, node, path, set()) if node else None
        finally:
            loader.dispose()
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError) as exc:
        if isinstance(exc, ConfigError):
            raise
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
    for key in sorted(env):
        if key.startswith("MKH__"):
            parts = key[5:].lower().split("__")
            value = _parse(env[key], ".".join(parts))
            for part in reversed(parts):
                value = {part: value}
            _merge(data, value)
    _merge(data, cli)
    return data
