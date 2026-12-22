import asyncio
import json
import os
import platform
import socket
import sqlite3
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from ..application.comparison import Report
from ..bootstrap import Registry, build_llm, build_tokenizer
from ..bootstrap.local import local_config
from ..bootstrap.registry import model_cache
from ..bootstrap.schema import Config
from ..bootstrap.sources import ENV_PREFIX, ConfigError
from ..contracts import ContractError, ExecutionContext
from ..contracts.dataset import issue_statuses
from ..contracts.generation import GenerationOptions, GenerationRequest, Message
from ..infrastructure.model_files import BGE_FILES, CROSS_ENCODER
from ..observability import TraceHistory
from ..observability.redaction import identifier, safe_version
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


def _field(value: str) -> str:
    return value if value.lower() == "api_key_env" else identifier(value)


def config_error(exc: ConfigError):
    path = ".".join(_field(part) for part in exc.path.split("."))
    message = str(exc).removeprefix(f"{exc.path}: ")
    if not message.startswith(("network disabled for ", "missing capability: ")):
        return {"path": path, "error": message}
    return {"path": path, "error": "Check configuration at this field"}


def doctor_report(profile: Path, config: Config, registry: Registry, port: int | None):
    summary = config.summary
    for info in summary["components"].values():
        for field, value in info.items():
            if value not in (BGE_FILES.name, CROSS_ENCODER.name):
                info[field] = identifier(value)
    return {
        **summary,
        **_health(config, registry, port),
        "sources": [
            profile.name,
            *sorted(
                "__".join(_field(part) for part in k.split("__"))
                for k in os.environ
                if k.startswith(ENV_PREFIX)
            ),
        ],
        "credentials": {
            c.api_key_env: "present"
            for c in config.components.values()
            if c.api_key_env
        },
        "plugins": [
            {
                "name": identifier(item.name),
                "category": identifier(item.category),
                "version": safe_version(item.version),
                "capabilities": [identifier(cap) for cap in item.capabilities],
            }
            for item in registry.descriptions
        ],
    }


def _health(config: Config, registry: Registry, port: int | None):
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


def export_diagnostics(
    profile: Path, output: Path, confirm: bool, report: Path | None
) -> int:
    data = {
        "versions": {
            "knowledge-hub": version("mcp-knowledge-hub"),
            "python": platform.python_version(),
        },
        "system": platform.system(),
        "components": {},
        "errors": {},
        "traces": {},
        "evaluation": {},
    }
    preview = {
        "scope": list(data),
        "hint": "Add --confirm to write locally. Share manually only after review.",
    }
    print(json.dumps(preview), file=sys.stderr if confirm else sys.stdout, flush=True)
    if not confirm:
        return 0
    providers = {
        "fake",
        "local",
        "remote",
        "memory",
        "chroma",
        "llm",
        "cross_encoder",
        "openai",
        "azure_openai",
        "deepseek",
        "ollama",
    }
    try:
        config = local_config(profile)
        data["components"] = {
            key: item.provider if item.provider in providers else "other"
            for key, item in config.components.items()
        }
        if report is not None:
            batch = Report.load(report.read_bytes())
            outcomes = Counter(case.status for case in batch.cases.values())
            outcomes.update(issue_statuses(batch.issues).values())
            data["evaluation"] = dict(outcomes)
        if config.workspace != ":temporary:":
            data["traces"], data["errors"] = TraceHistory(config.workspace).summary()
        with output.open("x", encoding="utf-8") as stream:
            json.dump(data, stream)
    except FileExistsError:
        print(json.dumps({"code": "OUTPUT_EXISTS"}))
        return 2
    except (OSError, ValueError, sqlite3.Error, RecursionError):
        print(json.dumps({"code": "EXPORT_FAILED"}))
        return 2
    print(json.dumps({"written": True}))
    return 0
