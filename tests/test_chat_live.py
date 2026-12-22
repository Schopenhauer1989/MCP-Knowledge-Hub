import asyncio
import os
from pathlib import Path

import pytest

from mcp_knowledge_hub.bootstrap import ConfigError, build_llm, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext
from mcp_knowledge_hub.contracts.generation import (
    GenerationOptions,
    GenerationRequest,
    Message,
)


@pytest.mark.remote
@pytest.mark.parametrize("provider", ["openai", "azure_openai", "deepseek", "ollama"])
def test_chat_live(provider):
    prefix = "HUB_LIVE_" + provider.upper()
    profile = os.getenv(prefix + "_PROFILE")
    budget = os.getenv(prefix + "_MAX_TOKENS")
    if not profile or not budget:
        pytest.skip(
            f"{provider} unverified, explicit profile and token budget required"
        )
    try:
        config = resolve_config(Path(profile))
    except ConfigError as exc:
        if exc.path.endswith(".api_key_env"):
            pytest.skip(f"{provider} unverified, credential required")
        raise
    alias = config.active.llm
    assert alias and config.components["llm"].provider == provider
    llm = build_llm(config)
    request = GenerationRequest(
        messages=(Message(role="user", content="Reply with OK."),),
        model_alias=alias,
        context=ExecutionContext(trace_id="live"),
        timeout_ms=30000,
        generation_options=GenerationOptions(max_tokens=int(budget)),
    )
    result = asyncio.run(llm.generate(request))
    if isinstance(result, ContractError):
        pytest.fail(result.code)
    if not result.text.strip():
        pytest.fail("EMPTY_RESPONSE")
