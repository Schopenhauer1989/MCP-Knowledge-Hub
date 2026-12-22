import asyncio
import json
from abc import ABC, abstractmethod
from collections.abc import Coroutine
from typing import Any, Literal

import httpx
from httpx_sse import EventSource

from ..contracts import ContractError
from ..contracts.generation import (
    Capabilities,
    GenerationRequest,
    GenerationResult,
    ToolCall,
    Usage,
)

_ERRORS = {
    "UNSUPPORTED_CAPABILITY": ("Generation capability unavailable", False),
    "MODEL_MISMATCH": ("Generation alias mismatch", False),
    "CANCELLED": ("Generation cancelled", False),
    "RATE_LIMITED": ("Generation rate limited", True),
    "SERVICE_UNAVAILABLE": ("Generation service unavailable", True),
    "REQUEST_REJECTED": ("Generation request rejected", False),
    "CONNECTION_FAILED": ("Generation connection failed", True),
    "TIMEOUT": ("Generation timed out", True),
    "STREAM_INTERRUPTED": ("Generation stream interrupted", True),
    "INVALID_RESPONSE": ("Invalid generation response", False),
}


def _error(request: GenerationRequest, code: str) -> ContractError:
    message, retryable = _ERRORS[code]
    return ContractError(
        code=code,
        stage="generation",
        retryable=retryable,
        safe_message=message,
        trace_id=request.context.trace_id,
    )


class _Generation(ABC):
    def __init__(
        self, alias: str, capabilities: Capabilities, skippable: frozenset[str]
    ):
        self._alias = alias
        self._capabilities = capabilities
        self._skippable = skippable

    def capabilities(self) -> Capabilities:
        return self._capabilities

    async def generate(
        self, request: GenerationRequest
    ) -> GenerationResult | ContractError:
        if request.model_alias != self._alias:
            return _error(request, "MODEL_MISMATCH")
        caps = self.capabilities()
        if request.generation_options.stream and not caps.streaming:
            if "streaming" not in self._skippable:
                return _error(request, "UNSUPPORTED_CAPABILITY")
            options = request.generation_options.model_copy(update={"stream": False})
            request = request.model_copy(update={"generation_options": options})
        if request.tool_specs and not caps.tools:
            if "tools" not in self._skippable:
                return _error(request, "UNSUPPORTED_CAPABILITY")
            request = request.model_copy(update={"tool_specs": ()})
        if request.output_schema is not None and not caps.structured_output:
            if "structured_output" not in self._skippable:
                return _error(request, "UNSUPPORTED_CAPABILITY")
            request = request.model_copy(update={"output_schema": None})
        signal = request.context.cancellation
        if signal.is_set():
            return _error(request, "CANCELLED")
        return await self._generate(request)

    @abstractmethod
    async def _generate(
        self, request: GenerationRequest
    ) -> GenerationResult | ContractError: ...


class FixedReply(_Generation):
    async def _generate(self, request: GenerationRequest) -> GenerationResult:
        return GenerationResult(
            text="OK", finish_reason="stop", provider_request_id=None
        )


class ChatCompletions(_Generation):
    def __init__(
        self,
        *,
        capabilities: Capabilities,
        alias: str,
        endpoint: str,
        model: str,
        headers: dict[str, str],
        transport: httpx.AsyncBaseTransport | None,
        skippable: frozenset[str] = frozenset(),
        token_field: Literal[
            "max_tokens", "max_completion_tokens"
        ] = "max_completion_tokens",
    ):
        super().__init__(alias, capabilities, skippable)
        self._url = endpoint.rstrip("/") + "/chat/completions"
        self._model = model
        self._headers = headers
        self._transport = transport
        self._token_field = token_field

    async def _generate(
        self, request: GenerationRequest
    ) -> GenerationResult | ContractError:
        return await _within_budget(self._checked_response(request), request)

    async def _checked_response(
        self, request: GenerationRequest
    ) -> GenerationResult | ContractError:
        result = await self._send(request)
        values = [result.text, result.finish_reason, result.provider_request_id or ""]
        for call in result.tool_calls:
            values.extend((call.id, call.name, call.arguments))
        if any(
            token.removeprefix("Bearer ") in value
            for token in self._headers.values()
            for value in values
        ):
            return _error(request, "INVALID_RESPONSE")
        return result

    async def _send(self, request: GenerationRequest) -> GenerationResult:
        options = request.generation_options
        body = {
            "model": self._model,
            "messages": [message.model_dump() for message in request.messages],
            self._token_field: options.max_tokens,
            "stream": options.stream,
        }
        if request.output_schema is not None:
            schema = request.model_dump(mode="json", include={"output_schema"})[
                "output_schema"
            ]
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "strict": True, "schema": schema},
            }
        if request.tool_specs:
            body["tools"] = [
                {"type": "function", "function": spec.model_dump(mode="json")}
                for spec in request.tool_specs
            ]
        if options.temperature is not None:
            body["temperature"] = options.temperature
        if options.stream:
            body["stream_options"] = {"include_usage": True}
        async with httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            timeout=request.timeout_ms / 1000,
        ) as client:
            async with client.stream(
                "POST", self._url, headers=self._headers, json=body
            ) as response:
                response.raise_for_status()
                request_id = response.headers.get(
                    "x-request-id"
                ) or response.headers.get("apim-request-id")
                if options.stream:
                    return await _stream(response, request_id)
                await response.aread()
                return _completion(response.json(), request_id)


async def _within_budget(
    operation: Coroutine[Any, Any, GenerationResult | ContractError],
    request: GenerationRequest,
) -> GenerationResult | ContractError:
    signal = request.context.cancellation
    loop = asyncio.get_running_loop()
    deadline = loop.time() + request.timeout_ms / 1000
    task = asyncio.create_task(operation)
    try:
        while not task.done() and not signal.is_set():
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.wait((task,), timeout=min(0.01, remaining))
        if signal.is_set():
            return _error(request, "CANCELLED")
        if loop.time() >= deadline:
            return _error(request, "TIMEOUT")
        return task.result()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            return _error(request, "RATE_LIMITED")
        return _error(
            request,
            "SERVICE_UNAVAILABLE"
            if exc.response.is_server_error
            else "REQUEST_REJECTED",
        )
    except httpx.TimeoutException:
        return _error(request, "TIMEOUT")
    except httpx.ConnectError:
        return _error(request, "CONNECTION_FAILED")
    except httpx.HTTPError:
        return _error(
            request,
            "STREAM_INTERRUPTED"
            if request.generation_options.stream
            else "CONNECTION_FAILED",
        )
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return _error(
            request,
            "STREAM_INTERRUPTED"
            if request.generation_options.stream
            else "INVALID_RESPONSE",
        )
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _completion(data: dict[str, Any], request_id: str | None) -> GenerationResult:
    if data.get("error") is not None:
        raise ValueError
    choice = data["choices"][0]
    message = choice["message"]
    calls = tuple(
        ToolCall(
            id=call["id"],
            name=call["function"]["name"],
            arguments=call["function"]["arguments"],
        )
        for call in message.get("tool_calls") or ()
    )
    return GenerationResult(
        text=message["content"] or "",
        tool_calls=calls,
        usage=_usage(data),
        finish_reason=choice["finish_reason"],
        provider_request_id=request_id or data.get("id"),
    )


def _usage(data: dict[str, Any]) -> Usage | None:
    usage = data.get("usage")
    if usage is None:
        return None
    return Usage(
        input_tokens=usage["prompt_tokens"],
        output_tokens=usage["completion_tokens"],
        total_tokens=usage.get("total_tokens"),
    )


async def _stream(response: httpx.Response, request_id: str | None) -> GenerationResult:
    text: list[str] = []
    calls: dict[int, dict[str, str]] = {}
    usage = None
    finish = None
    async for event in EventSource(response).aiter_sse():
        if event.data == "[DONE]":
            break
        data = json.loads(event.data)
        if data.get("error") is not None:
            raise ValueError
        request_id = request_id or data.get("id")
        usage = _usage(data) or usage
        if not data["choices"]:
            continue
        choice = data["choices"][0]
        delta = choice["delta"]
        if delta is None:
            if not choice.get("finish_reason"):
                raise ValueError
            delta = {}
        if content := delta.get("content"):
            text.append(content)
        for part in delta.get("tool_calls") or ():
            call = calls.setdefault(
                part["index"], {"id": "", "name": "", "arguments": ""}
            )
            call["id"] += part.get("id") or ""
            function = part.get("function") or {}
            call["name"] += function.get("name") or ""
            call["arguments"] += function.get("arguments") or ""
        finish = choice.get("finish_reason") or finish
    else:
        raise ValueError
    if not finish:
        raise ValueError
    return GenerationResult(
        text="".join(text),
        tool_calls=tuple(ToolCall(**calls[i]) for i in sorted(calls)),
        usage=usage,
        finish_reason=finish,
        provider_request_id=request_id,
    )
