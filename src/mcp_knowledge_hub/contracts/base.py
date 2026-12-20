import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    StrictBool,
    StrictFloat,
    StrictInt,
    WrapSerializer,
)
from typing_extensions import Self, TypeAliasType

T = TypeVar("T")
FrozenMap = Annotated[
    Mapping[str, T],
    AfterValidator(MappingProxyType),
    WrapSerializer(lambda value, serialize: serialize(dict(value))),
]
FrozenJson = TypeAliasType(
    "FrozenJson",
    StrictBool
    | StrictInt
    | StrictFloat
    | str
    | None
    | tuple["FrozenJson", ...]
    | FrozenMap["FrozenJson"],
)


def _check_unique_fields(pairs: list[tuple[str, object]]) -> None:
    fields: set[str] = set()
    for name, _ in pairs:
        if name in fields:
            raise ValueError(f"duplicate field: {name}")
        fields.add(name)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    @classmethod
    def model_validate_json(
        cls, json_data: str | bytes | bytearray, **kwargs: Any
    ) -> Self:
        json.loads(json_data, object_pairs_hook=_check_unique_fields)
        return super().model_validate_json(json_data, **kwargs)
