import asyncio
import os
import socket
from pathlib import Path
from uuid import uuid4

from ..bootstrap import Registry, build_llm, build_tokenizer
from ..bootstrap.registry import model_cache
from ..bootstrap.schema import Config
from ..contracts import ContractError, ExecutionContext
from ..contracts.generation import GenerationOptions, GenerationRequest, Message
from ..infrastructure.model_files import BGE_FILES, CROSS_ENCODER
from .stdio import identity


def _writable(path: Path) -> bool:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.is_dir() and os.access(path, os.W_OK | os.X_OK)


def _port(number: int):
    try:
        with socket.socket() as probe:
            if not 1 <= number <= 65535:
                raise ValueError
            probe.bind(("127.0.0.1", number))
    except (OSError, ValueError):
        return {
            "number": number,
            "code": "PORT_UNAVAILABLE",
            "hint": "Free this port or select another with --port",
        }
    return {"number": number, "code": "AVAILABLE"}


def health(config: Config, registry: Registry, port: int | None):
    cache = {}
    for category, provider, model in (
        ("embedding", "local", BGE_FILES),
        ("reranker", "cross_encoder", CROSS_ENCODER),
    ):
        component = config.components.get(category)
        if component and component.provider == provider:
            location = model_cache(model, component.path, category)
            missing = model.required(location)
            cache[category] = {
                "required": [item.name for item in missing],
                "hint": model.unavailable(missing) if missing else None,
            }
    capabilities = {}
    if config.features.generation and config.active.llm:
        capabilities["llm"] = config.providers.llm[
            config.active.llm
        ].capabilities.model_dump()
    temporary = config.workspace == ":temporary:"
    root = Path(config.workspace).resolve()
    writable = temporary or _writable(root)
    return {
        "workspace_id": identity(config.model_copy(update={"workspace": str(root)}))
        if not temporary
        else None,
        "port": _port(port if port is not None else getattr(config.mcp, "port", 8000)),
        "model_cache": cache,
        "capabilities": capabilities,
        "index": _index(config, registry, root),
        "storage": {"code": "WRITABLE"}
        if writable
        else {
            "code": "STORAGE_UNWRITABLE",
            "hint": "Check workspace path and write permissions",
        },
    }


def _index(config: Config, registry: Registry, root: Path):
    if config.components["vector_store"].provider == "memory":
        return {"code": "IN_MEMORY"}
    if not (root / "manifest.sqlite3").is_file():
        return {"code": "UNINITIALIZED"}
    try:
        with registry.workspace(inspect_only=True) as store:
            space = registry.embedding().space
            tokenizer = (
                build_tokenizer(config)
                if any(r.provider == "bm25" for r in config.retrieval.routes)
                else None
            )
            collections = store.manifest.published_collections()
            for collection in collections:
                snapshot = store.manifest.active_snapshot(collection)
                if not snapshot or snapshot.build.space != space:
                    raise ValueError
                ids = [
                    chunk.id
                    for member in snapshot.members
                    for chunk in member.chunk_set.chunks
                ]
                generation = snapshot.build.generation
                index = store.open_index(collection, generation)
                index.validate(
                    ids, ExecutionContext(trace_id=uuid4().hex), allow_empty=True
                )
                if tokenizer:
                    if tokenizer.fingerprint != snapshot.sparse_fingerprint:
                        raise ValueError
                    store.sparse.validate(collection, generation, tokenizer, ids)
            return {"code": "CONSISTENT", "collections": len(collections)}
    except BlockingIOError:
        return {"code": "BUSY", "hint": "Stop the workspace owner and retry"}
    except Exception:
        return {
            "code": "INDEX_MISMATCH",
            "hint": "Check storage, embedding and tokenizer configuration before deciding to rebuild",
        }


def probe_api(config: Config):
    if (
        not config.active.llm
        or not config.features.generation
        or config.components["llm"].provider == "fake"
    ):
        return {"code": "API_DISABLED"}
    request = GenerationRequest(
        model_alias=config.active.llm,
        messages=(Message(role="user", content="Reply with OK."),),
        generation_options=GenerationOptions(max_tokens=16),
        context=ExecutionContext(trace_id=uuid4().hex),
        timeout_ms=10000,
    )
    result = asyncio.run(build_llm(config).generate(request))
    return {"code": "API_FAILED" if isinstance(result, ContractError) else "API_OK"}
