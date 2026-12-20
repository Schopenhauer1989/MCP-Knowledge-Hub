import json
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext, StageData

from .redaction import assert_redacted

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_external_stage_runs_from_trusted_local_yaml():
    config = resolve_config(
        EXAMPLES / "config/test.yaml",
        modules=[EXAMPLES / "stage_fixture/plugins.yaml"],
        environ={},
    )
    runner = Registry(config).runner(input_fields={"text"})
    result = runner.run(
        StageData(fields={"text": "abc"}), ExecutionContext(trace_id="t")
    )
    assert result == StageData(fields={"text": "abc!"})


def plugin(name="append", suffix="!", **overrides):
    return {
        "category": "transform",
        "name": name,
        "version": "1.0",
        "implementation": "hub_stage_fixture.Append",
        "enabled": True,
        "params": {"suffix": suffix},
        **overrides,
    }


def registry(*plugins):
    return Registry(
        resolve_config(
            EXAMPLES / "config/test.yaml", environ={}, cli={"plugins": list(plugins)}
        )
    )


def test_local_list_orders_enabled_stages_and_ignores_uninstalled_disabled_plugin():
    first = plugin("a", "A")
    second = plugin("b", "B")
    off = plugin("c", "C", enabled=False, implementation="uninstalled.Plugin")
    for stages, expected in [
        ([first, off, second], "xAB"),
        ([second, first], "xBA"),
        ([second, plugin("c", "C"), first], "xBCA"),
        ([off], "x"),
    ]:
        runner = registry(*stages).runner(input_fields={"text"})
        result = runner.run(
            StageData(fields={"text": "x"}), ExecutionContext(trace_id="t")
        )
        assert result == StageData(fields={"text": expected})


def test_registration_key_includes_category_name_and_version():
    entries = [plugin(), plugin(version="2.0"), plugin(category="format")]
    registry(*entries)
    with pytest.raises(ConfigError, match="duplicate") as error:
        registry(*entries, plugin())
    assert error.value.path == "plugins.3.name"


@pytest.mark.parametrize(
    "changes, field",
    [
        ({"implementation": "hub_stage_fixture.Incomplete"}, "implementation"),
        ({"implementation": "hub_stage_fixture.MissingRun"}, "implementation"),
        ({"implementation": "hub_stage_fixture.ShortRun"}, "implementation"),
        ({"implementation": "hub_stage_fixture.AsyncRun"}, "implementation"),
        ({"implementation": "absent.Plugin"}, "implementation"),
        ({"implementation": "builtins.str"}, "implementation"),
        ({"params": {"suffix": 1}}, "params.suffix"),
        ({"params": {"suffix": object()}}, "params.suffix"),
        ({"params": {"suffix": "!", "limit": 2}}, "params.limit"),
    ],
)
def test_invalid_plugin_diagnostics_precede_execution(changes, field):
    with pytest.raises(ConfigError) as error:
        registry(plugin(**changes))
    assert error.value.path == f"plugins.0.{field}"


def test_description_exposes_instance_metadata_and_schemas_as_json():
    (item,) = registry(plugin()).descriptions
    description = json.loads(item.model_dump_json())
    assert (description["category"], description["name"], description["version"]) == (
        "transform",
        "append",
        "1.0",
    )
    assert description["params_schema"]["properties"]["suffix"]["type"] == "string"
    assert description["display_schema"]["properties"]["text"]["type"] == "string"
    assert description["requires"] == description["produces"] == ["text"]


def test_disabling_a_producer_blocks_assembly_before_any_call():
    from hub_stage_fixture import Append

    before = Append.calls
    seed = plugin("seed", implementation="hub_stage_fixture.Seed", params={})
    with pytest.raises(ConfigError, match="text") as error:
        registry({**seed, "enabled": False}, plugin()).runner(input_fields={"query"})
    assert error.value.path == "plugins.1.implementation"
    assert Append.calls == before
    runner = registry(seed, plugin()).runner(input_fields={"query"})
    assert runner.run(
        StageData(fields={"query": "x"}), ExecutionContext(trace_id="t")
    ) == StageData(fields={"query": "x", "text": "x!"})


def test_required_capabilities_are_checked_for_each_instance_before_calls():
    from hub_stage_fixture import Append

    before = Append.calls
    rich = plugin(
        "rich",
        params={"suffix": "a", "model": "upper"},
        required_capabilities=["uppercase"],
    )
    basic = plugin(required_capabilities=["uppercase"])
    with pytest.raises(ConfigError, match="uppercase") as error:
        registry(rich, basic).runner(input_fields={"text"})
    assert error.value.path == "plugins.1.required_capabilities.0"
    assert Append.calls == before
    assert registry(rich).descriptions[0].capabilities == ("uppercase",)


def test_optional_capability_needs_explicit_fallback_and_records_why(caplog):
    with pytest.raises(ConfigError) as error:
        registry(plugin(optional_capabilities={"uppercase": "fail"}))
    assert error.value.path == "plugins.0.optional_capabilities.uppercase"
    item = plugin(optional_capabilities={"uppercase": "skip"})
    selected = registry(item)
    assert "plugins.0.optional_capabilities.uppercase" in caplog.text
    assert "unsupported" in selected.degradations[0]
    result = selected.runner(input_fields={"text"}).run(
        StageData(fields={"text": "a"}), ExecutionContext(trace_id="t")
    )
    assert result == StageData(fields={"text": "a!"})
    with pytest.raises(ConfigError) as required:
        registry({**item, "required_capabilities": ["uppercase"]})
    assert required.value.path == "plugins.0.required_capabilities.0"


def test_missing_runtime_field_reports_the_stage_and_never_calls_it():
    from hub_stage_fixture import Append

    before = Append.calls
    runner = registry(plugin()).runner(input_fields={"text"})
    result = runner.run(StageData(fields={}), ExecutionContext(trace_id="t"))
    assert isinstance(result, ContractError)
    assert (result.code, result.stage, result.trace_id) == (
        "MISSING_INPUT",
        "append",
        "t",
    )
    assert "text" in result.safe_message
    assert Append.calls == before


@pytest.mark.parametrize(
    "fault, code",
    [
        ("missing", "MISSING_OUTPUT"),
        ("sdk", "INVALID_OUTPUT"),
        ("nested", "INVALID_OUTPUT"),
        ("undeclared", "INVALID_OUTPUT"),
        ("failure", "STAGE_FAILED"),
    ],
)
def test_broken_stage_returns_safe_contract_error_without_sdk_values(fault, code):
    item = plugin("broken", fault, implementation="hub_stage_fixture.Broken")
    runner = registry(item).runner(input_fields={"text"})
    result = runner.run(
        StageData(fields={"text": "before"}), ExecutionContext(trace_id="t")
    )
    assert isinstance(result, ContractError)
    assert_redacted(result)
    assert (result.code, result.stage, result.trace_id) == (code, "broken", "t")
    assert (
        ContractError.model_validate_json(result.model_dump_json(), strict=True)
        == result
    )
    if code == "STAGE_FAILED":
        assert result.safe_message == "stage execution failed"
    assert not result.retryable


@pytest.mark.parametrize("when", ["before", "during", "raise", "cancelled_error"])
def test_cancellation_stops_execution_even_at_the_last_stage(when):
    from hub_stage_fixture import Append

    before = Append.calls
    context = ExecutionContext(trace_id="t")
    if when == "before":
        context.cancellation.set()
    runner = registry(
        plugin(suffix=when, implementation="hub_stage_fixture.Cancel")
    ).runner(input_fields={"text"})
    result = runner.run(StageData(fields={"text": "x"}), context)
    assert isinstance(result, ContractError)
    assert (result.code, result.stage, result.trace_id) == ("CANCELLED", "append", "t")
    assert Append.calls - before == (1 if when == "during" else 0)


@pytest.mark.parametrize("fields", [None, {"text": object()}])
def test_forged_stage_input_cannot_smuggle_invalid_values(fields):
    runner = registry(plugin()).runner(input_fields={"text"})
    result = runner.run(
        StageData.model_construct(fields=fields), ExecutionContext(trace_id="t")
    )
    assert isinstance(result, ContractError)
    assert result.code == "INVALID_INPUT"


def test_application_reuses_lazy_model_but_recreates_stage_per_request():
    from hub_stage_fixture import Loaded

    opened, closed = Loaded.opened, Loaded.closed
    with registry(plugin(implementation="hub_stage_fixture.Loaded")) as selected:
        runner = selected.runner(input_fields={"text"})
        assert Loaded.opened == opened
        for trace_id in ("one", "two"):
            context = ExecutionContext(trace_id=trace_id)
            result = runner.run(StageData(fields={"text": trace_id}), context)
            assert result == StageData(
                fields={"text": trace_id + "!", "requests": 1, "trace": trace_id}
            )
        assert (Loaded.opened, Loaded.closed) == (opened + 1, closed)
    assert Loaded.closed == closed + 1


def test_cancelled_request_with_all_stages_disabled_does_not_report_success():
    context = ExecutionContext(trace_id="t")
    context.cancellation.set()
    result = (
        registry(plugin(enabled=False))
        .runner(input_fields={"text"})
        .run(StageData(fields={"text": "x"}), context)
    )
    assert isinstance(result, ContractError)
    assert result.code == "CANCELLED"


@pytest.mark.parametrize(
    "implementation", ["hub_stage_fixture.Append", "hub_stage_fixture.Loaded"]
)
@pytest.mark.parametrize(
    ("model", "supports_uppercase", "expected"),
    [("upper", True, "XA"), ("plain", False, "xa")],
)
def test_uppercase_capability_contract(
    implementation, model, supports_uppercase, expected
):
    entry = plugin(
        implementation=implementation,
        params={"model": model, "suffix": "a"},
        required_capabilities=["uppercase"] if supports_uppercase else [],
    )
    with registry(entry) as selected:
        (description,) = selected.descriptions
        assert ("uppercase" in description.capabilities) is supports_uppercase
        result = selected.runner(input_fields={"text"}).run(
            StageData(fields={"text": "x"}), ExecutionContext(trace_id="t")
        )
        assert isinstance(result, StageData)
        assert result.fields["text"] == expected


@pytest.mark.parametrize(
    "implementation", ["hub_stage_fixture.Broken", "hub_stage_fixture.Cancel"]
)
def test_fault_stages_cannot_satisfy_required_uppercase(implementation):
    entry = plugin(
        implementation=implementation,
        params={"model": "upper", "suffix": "a"},
        required_capabilities=["uppercase"],
    )
    with pytest.raises(ConfigError, match="uppercase") as error:
        registry(entry)
    assert error.value.path == "plugins.0.required_capabilities.0"
