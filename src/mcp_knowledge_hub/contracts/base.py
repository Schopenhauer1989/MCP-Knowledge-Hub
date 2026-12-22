import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, Self, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    StrictBool,
    StrictFloat,
    StrictInt,
    WrapSerializer,
)

T = TypeVar("T")
FrozenMap = Annotated[
    Mapping[str, T],
    AfterValidator(MappingProxyType),
    WrapSerializer(lambda value, serialize: serialize(dict(value))),
]
type FrozenJson = (
    StrictBool
    | StrictInt
    | StrictFloat
    | str
    | None
    | tuple[FrozenJson, ...]
    | FrozenMap[FrozenJson]
)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"duplicate field: {name}")
        fields[name] = value
    return fields


def decode_json(data: str | bytes | bytearray) -> object:
    return json.loads(data, object_pairs_hook=_unique_fields)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    @classmethod
    def model_validate_json(
        cls, json_data: str | bytes | bytearray, **kwargs: Any
    ) -> Self:
        decode_json(json_data)
        return super().model_validate_json(json_data, **kwargs)
