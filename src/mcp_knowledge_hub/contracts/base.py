import json
from typing import Any

from pydantic import BaseModel, ConfigDict
from typing_extensions import Self


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"duplicate field: {name}")
        fields[name] = value
    return fields


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    @classmethod
    def model_validate_json(
        cls, json_data: str | bytes | bytearray, **kwargs: Any
    ) -> Self:
        data = json.loads(json_data, object_pairs_hook=_unique_fields)
        return cls.model_validate(data, **kwargs)
