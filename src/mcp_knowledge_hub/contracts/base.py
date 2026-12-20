import json
from typing import Any

from pydantic import BaseModel, ConfigDict
from typing_extensions import Self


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
