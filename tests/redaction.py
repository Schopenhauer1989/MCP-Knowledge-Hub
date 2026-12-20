from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Set
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from mcp_knowledge_hub.bootstrap.schema import Config

SENTINEL = "SECRET-SENTINEL"


def assert_redacted(
    output: object, *others: object, sentinels: tuple[str, ...] = (SENTINEL,)
) -> None:
    for index, value in enumerate((output, *others)):
        views = {"str": str(value), "repr": repr(value)}
        if isinstance(value, BaseModel):
            views["json"] = value.model_dump_json()
        for view, text in views.items():
            if any(secret in text for secret in sentinels):
                raise AssertionError(f"secret in output {index} ({view})")


def assert_credential_rotation(resolve: Callable[[str], Config]) -> None:
    secrets = (SENTINEL, "ROTATED-CREDENTIAL")
    before, after = (resolve(secret) for secret in secrets)
    for config in (before, after):
        assert_redacted(config, json.dumps(config.summary), sentinels=secrets)
    assert before.fingerprint == after.fingerprint


class GuardedEnvironment(Mapping[str, str]):
    def __init__(self, values: Mapping[str, str], *, inactive: Set[str]):
        self._values = dict(values)
        self._inactive = frozenset(inactive)

    def __getitem__(self, key: str) -> str:
        if key in self._inactive:
            raise AssertionError(f"read inactive credential {key}")
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values.keys() | self._inactive)

    def __len__(self) -> int:
        return len(self._values.keys() | self._inactive)
