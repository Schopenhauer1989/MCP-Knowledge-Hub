import pytest
from pydantic import BaseModel, Field

from .redaction import SENTINEL, GuardedEnvironment, assert_redacted


class Event(BaseModel):
    payload: str = Field(repr=False)


@pytest.mark.parametrize(
    "output",
    [
        Event(payload=SENTINEL),
        {"events": [{"token": SENTINEL}]},
        ValueError(SENTINEL),
        SENTINEL.encode(),
    ],
)
def test_redaction_check_detects_leaks_without_echoing_the_value(output):
    with pytest.raises(AssertionError) as caught:
        assert_redacted(output)
    assert SENTINEL not in str(caught.value)


def test_credential_guard_exposes_names_but_blocks_reads_of_inactive_values():
    env = GuardedEnvironment({"ACTIVE": SENTINEL}, inactive={"DISABLED"})
    assert set(env) == {"ACTIVE", "DISABLED"}
    assert env.get("ACTIVE") == SENTINEL
    assert env.get("ABSENT") is None
    with pytest.raises(AssertionError, match="DISABLED"):
        env.get("DISABLED")
    with pytest.raises(AssertionError, match="DISABLED"):
        dict(env)
