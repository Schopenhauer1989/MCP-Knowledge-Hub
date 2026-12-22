import asyncio
import json

import httpx
import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, build_llm, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.generation import (
    GenerationOptions,
    GenerationRequest,
    GenerationResult,
    Message,
)

from .conftest import PROFILES
from .redaction import SENTINEL, GuardedEnvironment, assert_redacted

CREDENTIALS = {"chat": "HUB_CHAT_KEY", "azure": "AZURE_KEY", "deepseek": "DEEPSEEK_KEY"}
ALIASES = (*CREDENTIALS, "ollama")


def provider(alias, handler):
    active = {CREDENTIALS[alias]: SENTINEL} if alias in CREDENTIALS else {}
    env = GuardedEnvironment(active, inactive=set(CREDENTIALS.values()) - active.keys())
    config = resolve_config(
        PROFILES / "cloud.yaml",
        environ=env,
        cli={"active": {"llm": alias}, "allow_network": bool(active)},
    )
    return build_llm(config, environ=env, transport=httpx.MockTransport(handler))


def prompt(alias="chat", **kwargs):
    return GenerationRequest(
        messages=(Message(role="user", content="你好"),),
        model_alias=alias,
        context=ExecutionContext(trace_id="t1"),
        timeout_ms=1000,
        generation_options=GenerationOptions(max_tokens=16, temperature=0, **kwargs),
    )


@pytest.mark.parametrize(
    ("alias", "url", "model", "key", "token_field"),
    [
        (
            "chat",
            "https://chat.example.invalid/v1/chat/completions",
            "chat-model",
            "authorization",
            "max_completion_tokens",
        ),
        (
            "azure",
            "https://azure.example.invalid/openai/v1/chat/completions",
            "east",
            "api-key",
            "max_completion_tokens",
        ),
        (
            "deepseek",
            "https://deepseek.example.invalid/v1/chat/completions",
            "deepseek-model",
            "authorization",
            "max_tokens",
        ),
        (
            "ollama",
            "http://127.0.0.1:11434/v1/chat/completions",
            "local-model:fixture",
            None,
            "max_tokens",
        ),
    ],
)
def test_alias_selects_one_target_and_returns_generation_result(
    alias, url, model, key, token_field
):
    calls = []

    def reply(request):
        calls.append(str(request.url))
        assert request.method == "POST"
        keys = {"authorization", "api-key"} & request.headers.keys()
        if key:
            assert keys == {key}
            assert (
                request.headers[key]
                == ("Bearer " if key == "authorization" else "") + SENTINEL
            )
        else:
            assert not keys
        assert json.loads(request.content) == {
            "model": model,
            "messages": [{"role": "user", "content": "你好"}],
            "temperature": 0,
            token_field: 16,
            "stream": False,
        }
        return httpx.Response(
            200,
            headers={"x-request-id": "request1"},
            json={
                "id": "completion1",
                "choices": [{"message": {"content": "Hello"}, "finish_reason": "stop"}],
            },
        )

    llm = provider(alias, reply)
    result = asyncio.run(llm.generate(prompt(alias)))
    assert calls == [url]
    assert isinstance(result, GenerationResult)
    assert result.model_dump(mode="json") == {
        "text": "Hello",
        "usage": None,
        "tool_calls": [],
        "finish_reason": "stop",
        "provider_request_id": "request1",
    }
    assert_redacted(result)


def test_tool_specs_and_usage_are_mapped_in_both_directions():
    from mcp_knowledge_hub.contracts.generation import ToolSpec

    def reply(request):
        body = json.loads(request.content)
        assert body["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "search",
                    "parameters": {"type": "object"},
                },
            }
        ]
        return httpx.Response(
            200,
            headers={"apim-request-id": "request2"},
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "call1",
                                    "function": {"name": "lookup", "arguments": "{}"},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {
                    "prompt_tokens": 3,
                    "completion_tokens": 5,
                    "total_tokens": 8,
                    "completion_tokens_details": {},
                },
            },
        )

    llm = provider("azure", reply)
    assert llm.capabilities().tools
    tool = ToolSpec(name="lookup", description="search", parameters={"type": "object"})
    request = prompt("azure").model_copy(update={"tool_specs": (tool,)})
    result = asyncio.run(llm.generate(request))
    assert isinstance(result, GenerationResult)
    assert result.model_dump(mode="json") == {
        "text": "",
        "usage": {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
        "tool_calls": [{"id": "call1", "name": "lookup", "arguments": "{}"}],
        "finish_reason": "tool_calls",
        "provider_request_id": "request2",
    }


def stream_response(*events):
    async def chunks():
        for event in events:
            data = (
                event
                if isinstance(event, str)
                else json.dumps(event, ensure_ascii=False)
            )
            payload = f"data: {data}\n\n".encode()
            yield payload[:5]
            yield payload[5:]

    return httpx.Response(
        200, headers={"Content-Type": "text/event-stream"}, content=chunks()
    )


def delta(content=None, calls=None, finish=None):
    return {
        "id": "chat1",
        "choices": [
            {
                "delta": {"content": content, "tool_calls": calls},
                "finish_reason": finish,
            }
        ],
    }


@pytest.mark.parametrize("alias", ALIASES)
def test_stream_reassembles_text_tool_arguments_and_final_usage(alias):
    def reply(request):
        body = json.loads(request.content)
        assert body["stream"] and body["stream_options"] == {"include_usage": True}
        return stream_response(
            {"id": "", "choices": []},
            delta(
                "查",
                [
                    {
                        "index": 0,
                        "id": "t1",
                        "type": "function",
                        "function": {"name": "find", "arguments": '{"q":'},
                    }
                ],
            ),
            delta("询", [{"index": 0, "function": {"arguments": '"text"}'}}]),
            delta(finish="tool_calls"),
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 3,
                    "completion_tokens": 4,
                    "total_tokens": 7,
                },
            },
            "[DONE]",
        )

    llm = provider(alias, reply)
    assert llm.capabilities().streaming
    result = asyncio.run(llm.generate(prompt(alias, stream=True)))
    assert isinstance(result, GenerationResult)
    assert result.model_dump(mode="json") == {
        "text": "查询",
        "usage": {"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
        "tool_calls": [{"id": "t1", "name": "find", "arguments": '{"q":"text"}'}],
        "finish_reason": "tool_calls",
        "provider_request_id": "chat1",
    }


def assert_error(result, code, retryable):
    assert isinstance(result, ContractError)
    assert result.code == code
    assert result.retryable is retryable
    assert (
        result.safe_message and result.stage == "generation" and result.trace_id == "t1"
    )
    assert_redacted(result)


@pytest.mark.parametrize(
    "events",
    [
        [delta("partial"), delta(finish="stop")],
        [delta("partial"), "[DONE]"],
        [delta("partial"), {"error": {"message": SENTINEL}}, "[DONE]"],
    ],
)
@pytest.mark.parametrize("alias", ALIASES)
def test_partial_stream_never_returns_success(alias, events):
    result = asyncio.run(
        provider(alias, lambda _: stream_response(*events)).generate(
            prompt(alias, stream=True)
        )
    )
    assert_error(result, "STREAM_INTERRUPTED", True)


@pytest.mark.parametrize("alias", ALIASES)
@pytest.mark.parametrize(
    ("fault", "code", "retryable"),
    [
        (429, "RATE_LIMITED", True),
        (503, "SERVICE_UNAVAILABLE", True),
        (401, "REQUEST_REJECTED", False),
        (httpx.ReadTimeout(SENTINEL), "TIMEOUT", True),
        (httpx.InvalidURL(SENTINEL), "REQUEST_REJECTED", False),
        (httpx.ConnectError(SENTINEL), "CONNECTION_FAILED", True),
        (httpx.RemoteProtocolError(SENTINEL), "STREAM_INTERRUPTED", True),
    ],
)
def test_provider_errors_are_safe_and_never_retried(alias, fault, code, retryable):
    calls = []

    def reply(request):
        calls.append(request.url)
        if isinstance(fault, int):
            return httpx.Response(fault, json={"error": {"message": SENTINEL}})
        raise fault

    result = asyncio.run(provider(alias, reply).generate(prompt(alias, stream=True)))
    assert_error(result, code, retryable)
    assert len(calls) == 1
    if alias == "ollama":
        assert calls[0].host == "127.0.0.1"


@pytest.mark.parametrize("alias", ALIASES)
@pytest.mark.parametrize("cancel", [True, False])
def test_total_budget_and_signal_interrupt_stalled_stream(alias, cancel):
    query = prompt(alias, stream=True).model_copy(
        update={"timeout_ms": 5000 if cancel else 50}
    )
    closed = []

    async def chunks():
        try:
            yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
            if cancel:
                query.context.cancellation.set()
            await asyncio.sleep(2)
        finally:
            closed.append(True)

    def reply(request):
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=chunks()
        )

    async def run():
        async with asyncio.timeout(0.5):
            return await provider(alias, reply).generate(query)

    result = asyncio.run(run())
    assert_error(result, "CANCELLED" if cancel else "TIMEOUT", not cancel)
    assert closed


def test_unsupported_capability_and_wrong_alias_fail_before_dispatch():
    llm = provider("azure", lambda _: pytest.fail("unexpected dispatch"))
    assert not llm.capabilities().structured_output
    structured = prompt("azure").model_copy(
        update={"output_schema": {"type": "object"}}
    )
    assert_error(asyncio.run(llm.generate(structured)), "UNSUPPORTED_CAPABILITY", False)
    assert_error(asyncio.run(llm.generate(prompt("chat"))), "MODEL_MISMATCH", False)


def test_structured_output_only_sent_when_declared():
    def reply(request):
        assert json.loads(request.content)["response_format"] == {
            "type": "json_schema",
            "json_schema": {
                "name": "output",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]},
        )

    llm = provider("chat", reply)
    assert llm.capabilities().structured_output
    structured = GenerationRequest.model_validate(
        {
            **prompt().model_dump(),
            "output_schema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        }
    )
    result = asyncio.run(llm.generate(structured))
    assert isinstance(result, GenerationResult) and result.text == "{}"


@pytest.mark.parametrize(
    ("alias", "deployment"), [("azure", None), ("chat", "azure-only")]
)
def test_deployment_is_required_only_on_azure(alias, deployment):
    with pytest.raises(ConfigError) as error:
        resolve_config(
            PROFILES / "cloud.yaml",
            environ={"HUB_CHAT_KEY": SENTINEL, "AZURE_KEY": SENTINEL},
            cli={
                "active": {"llm": alias},
                "providers": {"llm": {alias: {"deployment": deployment}}},
            },
        )
    assert error.value.path == f"providers.llm.{alias}.deployment"
    assert_redacted(error.value)


def test_untrusted_success_headers_cannot_echo_credentials():
    def reply(request):
        return httpx.Response(
            200,
            headers={"x-request-id": request.headers["authorization"]},
            json={
                "choices": [{"message": {"content": "text"}, "finish_reason": "stop"}]
            },
        )

    result = asyncio.run(provider("chat", reply).generate(prompt()))
    assert_redacted(result)
    assert_error(result, "INVALID_RESPONSE", False)


def test_build_requires_selected_credential_even_after_config_resolution():
    config = resolve_config(PROFILES / "cloud.yaml", environ={"HUB_CHAT_KEY": SENTINEL})
    with pytest.raises(ConfigError) as missing:
        build_llm(config, environ={})
    assert missing.value.path == "providers.llm.chat.api_key_env"


def test_empty_choice_list_does_not_hide_provider_error():
    result = asyncio.run(
        provider(
            "chat",
            lambda _: stream_response(
                delta("incomplete"),
                {"choices": [], "error": {"message": SENTINEL}},
                delta(finish="stop"),
                "[DONE]",
            ),
        ).generate(prompt(stream=True))
    )
    assert_error(result, "STREAM_INTERRUPTED", True)


def test_azure_terminal_chunk_may_omit_delta_content_and_usage():
    llm = provider(
        "azure",
        lambda _: stream_response(
            delta("ok"),
            {"choices": [{"delta": None, "finish_reason": "stop"}]},
            "[DONE]",
        ),
    )
    result = asyncio.run(llm.generate(prompt("azure", stream=True)))
    assert isinstance(result, GenerationResult)
    assert (
        result.text == "ok" and result.finish_reason == "stop" and result.usage is None
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("endpoint", "https://cloud.example.invalid/v1"),
        ("endpoint", "http://127.0.0.1.example.invalid/v1"),
        ("endpoint", "http://[::1].example.invalid/v1"),
        ("endpoint", "http://127.0.0.1:99999/v1"),
        ("endpoint", None),
        ("api_key_env", "HUB_CHAT_KEY"),
    ],
)
def test_ollama_rejects_nonlocal_or_credentialed_configuration(field, value):
    with pytest.raises(ConfigError) as error:
        resolve_config(
            PROFILES / "cloud.yaml",
            environ={"HUB_CHAT_KEY": SENTINEL},
            cli={
                "active": {"llm": "ollama"},
                "providers": {"llm": {"ollama": {field: value}}},
            },
        )
    assert error.value.path == f"providers.llm.ollama.{field}"
    assert_redacted(error.value)


def test_required_capabilities_are_checked_per_selected_model_before_dispatch():
    settings = {"required_capabilities": ["tools"]}
    cli = {
        "active": {"llm": "ollama"},
        "models": {"small": {"name": "small", "revision": "fixture-v1"}},
        "providers": {
            "llm": {
                "ollama": settings,
                "small": {
                    **settings,
                    "provider": "ollama",
                    "model_ref": "small",
                    "endpoint": "http://localhost:11434/v1",
                    "capabilities": {"streaming": True},
                },
            }
        },
    }
    config = resolve_config(PROFILES / "cloud.yaml", environ={}, cli=cli)
    assert build_llm(config, environ={}).capabilities().tools
    cli["active"] = {"llm": "small"}
    with pytest.raises(ConfigError) as error:
        resolve_config(PROFILES / "cloud.yaml", environ={}, cli=cli)
    assert error.value.path == "providers.llm.small.required_capabilities.0"
    assert "tools" in str(error.value)


@pytest.mark.parametrize("policy", [None, "fail", "skip"])
def test_missing_streaming_requires_explicit_visible_downgrade(policy, caplog):
    instance = {"capabilities": {"streaming": False}}
    if policy:
        instance["optional_capabilities"] = {"streaming": policy}
    cli = {"active": {"llm": "ollama"}, "providers": {"llm": {"ollama": instance}}}
    field = "providers.llm.ollama.optional_capabilities.streaming"
    if policy == "fail":
        with pytest.raises(ConfigError) as error:
            resolve_config(PROFILES / "cloud.yaml", environ={}, cli=cli)
        assert error.value.path == field
        return

    def reply(request):
        assert policy == "skip"
        body = json.loads(request.content)
        assert not body["stream"] and "stream_options" not in body
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]},
        )

    config = resolve_config(PROFILES / "cloud.yaml", environ={}, cli=cli)
    llm = build_llm(config, environ={}, transport=httpx.MockTransport(reply))
    assert not llm.capabilities().streaming
    query = prompt("ollama", stream=True)
    result = asyncio.run(llm.generate(query))
    if policy == "skip":
        assert field in caplog.text and "unsupported" in caplog.text
        assert isinstance(result, GenerationResult) and result.text == "ok"
        assert query.generation_options.stream
    else:
        assert_error(result, "UNSUPPORTED_CAPABILITY", False)


@pytest.mark.parametrize("tools", [False, True])
def test_optional_skip_only_omits_unavailable_features(tools, caplog):
    config = resolve_config(
        PROFILES / "cloud.yaml",
        environ={"DEEPSEEK_KEY": SENTINEL},
        cli={
            "active": {"llm": "deepseek"},
            "providers": {
                "llm": {
                    "deepseek": {
                        "capabilities": {"tools": tools},
                        "optional_capabilities": {
                            "tools": "skip",
                            "structured_output": "skip",
                        },
                    }
                }
            },
        },
    )

    def reply(request):
        body = json.loads(request.content)
        assert ("tools" in body) is tools
        assert "response_format" not in body
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]},
        )

    llm = build_llm(
        config, environ={"DEEPSEEK_KEY": SENTINEL}, transport=httpx.MockTransport(reply)
    )
    query = GenerationRequest.model_validate(
        {
            **prompt("deepseek").model_dump(),
            "output_schema": {"type": "object"},
            "tool_specs": [
                {
                    "name": "lookup",
                    "description": "search",
                    "parameters": {"type": "object"},
                }
            ],
        }
    )
    result = asyncio.run(llm.generate(query))
    assert isinstance(result, GenerationResult) and result.text == "ok"
    assert "optional_capabilities.structured_output" in caplog.text
    assert ("optional_capabilities.tools" in caplog.text) is not tools
    assert_redacted(caplog.text, result)


@pytest.mark.parametrize("port", ["bad", "65536", "0", ""])
def test_invalid_provider_port_identifies_the_endpoint(port):
    with pytest.raises(ConfigError) as error:
        resolve_config(
            PROFILES / "cloud.yaml",
            environ={"HUB_CHAT_KEY": SENTINEL},
            cli={
                "providers": {
                    "llm": {"chat": {"endpoint": f"https://chat.invalid:{port}/v1"}}
                }
            },
        )
    assert error.value.path == "providers.llm.chat.endpoint"
    assert_redacted(error.value)
