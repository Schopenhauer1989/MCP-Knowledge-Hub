import asyncio
import json

import httpx
import pytest

from mcp_knowledge_hub.bootstrap import build_llm, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.generation import (
    GenerationOptions,
    GenerationRequest,
    GenerationResult,
    Message,
)

from .conftest import PROFILES
from .redaction import SENTINEL, GuardedEnvironment, assert_redacted


def provider(alias, handler):
    active, inactive = (
        ("HUB_CHAT_KEY", "AZURE_KEY")
        if alias == "chat"
        else ("AZURE_KEY", "HUB_CHAT_KEY")
    )
    env = GuardedEnvironment({active: SENTINEL}, inactive={inactive})
    config = resolve_config(
        PROFILES / "cloud.yaml", environ=env, cli={"active": {"llm": alias}}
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
    ("alias", "url", "model", "key"),
    [
        (
            "chat",
            "https://chat.example.invalid/v1/chat/completions",
            "chat-model",
            "authorization",
        ),
        (
            "azure",
            "https://azure.example.invalid/openai/v1/chat/completions",
            "east",
            "api-key",
        ),
    ],
)
def test_alias_selects_one_target_and_returns_generation_result(alias, url, model, key):
    calls = []

    def reply(request):
        calls.append(str(request.url))
        assert request.method == "POST"
        assert (
            request.headers[key]
            == ("Bearer " if key == "authorization" else "") + SENTINEL
        )
        assert {"authorization", "api-key"} & request.headers.keys() == {key}
        assert json.loads(request.content) == {
            "model": model,
            "messages": [{"role": "user", "content": "你好"}],
            "temperature": 0,
            "max_completion_tokens": 16,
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


@pytest.mark.parametrize("alias", ["chat", "azure"])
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
@pytest.mark.parametrize("alias", ["chat", "azure"])
def test_partial_stream_never_returns_success(alias, events):
    result = asyncio.run(
        provider(alias, lambda _: stream_response(*events)).generate(
            prompt(alias, stream=True)
        )
    )
    assert_error(result, "STREAM_INTERRUPTED", True)


@pytest.mark.parametrize("alias", ["chat", "azure"])
@pytest.mark.parametrize(
    ("fault", "code", "retryable"),
    [
        (429, "RATE_LIMITED", True),
        (503, "SERVICE_UNAVAILABLE", True),
        (401, "REQUEST_REJECTED", False),
        (httpx.ReadTimeout(SENTINEL), "TIMEOUT", True),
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


@pytest.mark.parametrize("alias", ["chat", "azure"])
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
    from mcp_knowledge_hub.bootstrap import ConfigError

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
    from mcp_knowledge_hub.bootstrap import ConfigError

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
