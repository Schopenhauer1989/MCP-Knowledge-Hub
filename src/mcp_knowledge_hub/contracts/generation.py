from typing import Literal, Protocol

from pydantic import ConfigDict, Field, PositiveInt

from .base import Contract, FrozenJson, FrozenMap
from .execution import ContractError, ExecutionContext
from .execution import Usage as Usage


class Message(Contract):
    role: Literal["system", "user", "assistant"]
    content: str


class GenerationOptions(Contract):
    max_tokens: PositiveInt
    temperature: float | None = Field(default=None, ge=0, le=2)
    stream: bool = False


class Capabilities(Contract):
    model_config = ConfigDict(strict=True)
    tools: bool = False
    structured_output: bool = False
    streaming: bool = False


class ToolSpec(Contract):
    name: str = Field(min_length=1)
    description: str
    parameters: FrozenMap[FrozenJson]


class ToolCall(Contract):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: str


class GenerationPrompt(Contract):
    messages: tuple[Message, ...] = Field(min_length=1)
    tool_specs: tuple[ToolSpec, ...] = ()
    output_schema: FrozenMap[FrozenJson] | None = None

    @property
    def prompt_bytes(self) -> int:
        return len(
            self.model_dump_json(include=set(GenerationPrompt.model_fields)).encode()
        )


class GenerationRequest(GenerationPrompt):
    model_alias: str
    generation_options: GenerationOptions
    context: ExecutionContext
    timeout_ms: PositiveInt


class GenerationResult(Contract):
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None
    finish_reason: str = Field(min_length=1)
    provider_request_id: str | None


class BaseLLM(Protocol):
    def capabilities(self) -> Capabilities: ...
    async def generate(
        self, request: GenerationRequest
    ) -> GenerationResult | ContractError: ...
