import logging
import os
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from functools import partial
from importlib import import_module
from inspect import isabstract, iscoroutinefunction, signature
from pathlib import Path
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from ..contracts import (
    ExecutionContext,
    QueryResult,
    Resources,
    Stage,
    StageDescription,
    StageParams,
)
from ..contracts.execution import PipelineLink
from ..contracts.storage import Snapshot
from ..core.stages import StageBinding, StageRunner
from ..infrastructure import ResourcePool
from ..infrastructure.model_files import BGE_FILES, CROSS_ENCODER, ModelFiles
from ..infrastructure.workspace import Workspace, open_workspace
from ..observability import LocalDebug, NoOpTracer, Span, TraceHistory, Tracer
from ..observability.events import EventDispatcher, Subscriber, local_dispatcher
from .schema import Config, Plugin
from .sources import ConfigError

if TYPE_CHECKING:
    import httpx

    from ..plugins.embedding import Embedding


def _storage_path(path: Path, field: str) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        raise ConfigError(field, "invalid storage path") from None


def model_cache(model: ModelFiles, root: str | None, field: str) -> Path:
    try:
        if root and "\x00" in root:
            raise ValueError
        return model.cache_path(Path(root) if root else None)
    except (RuntimeError, OSError, ValueError):
        raise ConfigError(field, "invalid model cache directory") from None


def _load(item: Plugin, path: str) -> type[Stage]:
    module, _, name = item.implementation.rpartition(".")
    try:
        stage = getattr(import_module(module), name)
        if not issubclass(stage, Stage) or isabstract(stage):
            raise TypeError
        if not issubclass(stage.params_type, StageParams):
            raise TypeError
        return stage
    except Exception:
        raise ConfigError(
            f"{path}.implementation", "expected an importable concrete Stage"
        ) from None


def _bind(item: Plugin, path: str, resources: Resources) -> StageBinding:
    stage = _load(item, path)
    try:
        params = stage.params_type.model_validate(item.params)
    except ValidationError as exc:
        raise ConfigError.from_validation(exc, f"{path}.params") from None
    except Exception:
        raise ConfigError(f"{path}.params", "invalid plugin parameters") from None

    def create() -> Stage:
        return stage(params.model_copy(deep=True))

    try:
        instance = create()
        if iscoroutinefunction(instance.run):
            raise TypeError
        signature(instance.run).bind(None, None, None)
        description = StageDescription(
            category=item.category,
            name=item.name,
            version=item.version,
            params_schema=stage.params_type.model_json_schema(),
            display_schema=stage.display_schema,
            requires=stage.requires,
            produces=stage.produces,
            capabilities=instance.capabilities(),
        )
    except Exception:
        raise ConfigError(f"{path}.implementation", "invalid stage contract") from None
    return StageBinding(description, create, resources)


class Registry(AbstractContextManager["Registry"]):
    def __init__(
        self,
        config: Config,
        *,
        environ: Mapping[str, str] | None = None,
        rerank_transport: "httpx.AsyncBaseTransport | None" = None,
        generation_transport: "httpx.AsyncBaseTransport | None" = None,
        embedding_transport: "httpx.BaseTransport | None" = None,
    ):
        self._env = os.environ if environ is None else environ
        self._rerank_transport = rerank_transport
        self._generation_transport = generation_transport
        self._embedding_transport = embedding_transport
        self._pool = ResourcePool()
        self._config = config.model_copy(deep=True)
        fingerprint = config.fingerprint
        self._entries: dict[tuple[str, str, str], tuple[str, StageBinding]] = {}
        warnings: list[str] = []
        for i, item in enumerate(config.plugins):
            if not item.enabled:
                continue
            path = f"plugins.{i}"
            key = item.category, item.name, item.version
            if key in self._entries:
                raise ConfigError(f"{path}.name", "duplicate plugin")
            resources = self._pool.scope(
                workspace=config.workspace, configuration=f"{fingerprint}:{i}"
            )
            binding = _bind(item, path, resources)
            warnings.extend(
                item.check_capabilities(path, binding.description.capabilities)
            )
            self._entries[key] = path, binding
        self.degradations = tuple(warnings)
        for reason in warnings:
            logging.getLogger(__name__).warning(reason)

    @property
    def descriptions(self) -> tuple[StageDescription, ...]:
        return tuple(stage.description for _, stage in self._entries.values())

    def workspace(self) -> AbstractContextManager[Workspace]:
        config = self._config
        component = config.components["vector_store"]
        root = (
            None
            if config.workspace == ":temporary:"
            else _storage_path(Path(config.workspace), "workspace")
        )
        forget = TraceHistory(root).forget_documents if root else None
        if component.provider == "memory":
            return open_workspace(root, None, forget=forget)
        if component.provider == "chroma":
            if root is None:
                raise ConfigError("workspace", "Chroma requires persistent storage")
            field = f"providers.vector_store.{config.active.vector_store}.path"
            path = _storage_path(root / (component.path or "indexes/chroma"), field)
            if root not in path.parents:
                raise ConfigError(field, "expected a directory inside the workspace")
            return open_workspace(root, path, forget=forget)
        raise ConfigError(
            f"providers.vector_store.{config.active.vector_store}.provider",
            "unknown vector store",
        )

    def embedding(self) -> "Embedding":
        from ..plugins.embedding import BGE, FIXED, Embedding, load_bge, load_fixed

        config = self._config
        component = config.providers.embedding[config.active.embedding]
        resources = self._pool.scope(
            workspace=config.workspace, configuration=f"{config.fingerprint}:embedding"
        )
        field = f"providers.embedding.{config.active.embedding}"
        if component.provider == "remote":
            from ..plugins.embedding import remote_embedding
            from . import _credential

            if component.dimension is None:
                raise ConfigError(
                    f"{field}.dimension", "declare the remote vector dimension"
                )
            assert component.model_ref and component.endpoint and component.api_key_env
            model = config.models[component.model_ref]
            return remote_embedding(
                model.name,
                model.revision,
                component.dimension,
                component.endpoint,
                _credential(self._env, component.api_key_env, field),
                resources,
                self._embedding_transport,
            )
        if component.provider == "local":
            cache = model_cache(BGE_FILES, component.path, f"{field}.path")
            encoder = Embedding(
                BGE,
                8,
                resources,
                partial(load_bge, cache),
                tokenizer_path=cache / BGE_FILES.tokenizer.name,
            )
        elif component.provider == "fake":
            encoder = Embedding(FIXED, 4, resources, load_fixed)
        else:
            raise ConfigError(f"{field}.provider", "unknown embedding provider")
        if component.model_ref is None:
            raise ConfigError(f"{field}.model_ref", "missing embedding model")
        model = config.models[component.model_ref]
        if model.name != encoder.space.model:
            raise ConfigError(
                f"models.{component.model_ref}.name",
                "expected the pinned embedding model",
            )
        if model.revision != encoder.space.revision:
            raise ConfigError(
                f"models.{component.model_ref}.revision",
                "expected the pinned embedding revision",
            )
        return encoder

    def reranker(self):
        from ..application.reranking import LLMOrder, Reranker

        config = self._config
        options = config.retrieval.reranker
        borrow = order = revision = None
        if options.enabled:
            component = config.components["reranker"]
            if component.provider == "llm":
                from ..contracts.generation import Capabilities
                from ..plugins.chat import ChatCompletions
                from . import _credential

                alias = config.active.reranker
                assert (
                    alias
                    and component.model_ref
                    and component.endpoint
                    and component.api_key_env
                )
                model = config.models[component.model_ref]
                key = _credential(
                    self._env, component.api_key_env, f"providers.reranker.{alias}"
                )
                chat = ChatCompletions(
                    capabilities=Capabilities(),
                    alias=alias,
                    endpoint=component.endpoint,
                    model=model.name,
                    provider=component.provider,
                    api_key=key,
                    transport=self._rerank_transport,
                )
                order = LLMOrder(chat, alias)
                revision = model.revision
            else:
                borrow, revision = self._cross_encoder()
        return Reranker(
            top_k=options.top_k,
            batch_size=options.batch_size,
            timeout_ms=options.timeout_ms,
            on_error=options.on_error,
            borrow=borrow,
            order=order,
            revision=revision,
        )

    def _cross_encoder(self):
        from ..plugins import cross_encoder

        config = self._config
        component = config.components["reranker"]
        field = f"providers.reranker.{config.active.reranker}"
        if component.provider != "cross_encoder":
            raise ConfigError(f"{field}.provider", "expected cross_encoder or llm")
        if component.model_ref is None:
            raise ConfigError(f"{field}.model_ref", "missing reranker model")
        model = config.models[component.model_ref]
        if (model.name, model.revision) != (
            CROSS_ENCODER.name,
            CROSS_ENCODER.revision,
        ):
            raise ConfigError(
                f"models.{component.model_ref}",
                "expected pinned Cross-Encoder model and revision",
            )
        resources = self._pool.scope(
            workspace=config.workspace, configuration=f"{config.fingerprint}:reranker"
        )

        cache = model_cache(CROSS_ENCODER, component.path, f"{field}.path")

        def borrow():
            return resources.use(
                partial(cross_encoder.load, cache),
                model=model.name,
                version=model.revision,
                device="cpu",
            )

        return borrow, model.revision

    def _retrieval_routes(self):
        from ..application.routes import Route
        from . import build_tokenizer

        routes = {}
        for item in self._config.retrieval.routes:
            name = item.provider
            if name not in ("dense", "bm25") or name in routes:
                raise ConfigError(
                    "retrieval.routes", "expected unique Dense or BM25 routes"
                )
            routes[name] = Route(name, item.top_k, item.timeout_ms, item.required)
        tokenizer = build_tokenizer(self._config) if "bm25" in routes else None
        return tuple(routes.values()), tokenizer

    def ingest(
        self,
        workspace: Workspace,
        source: Path,
        collection_id: str = "default",
        subscribers: tuple[Subscriber, ...] = (),
    ):
        return self.ingestion(workspace, subscribers).run(source, collection_id)

    def ingestion(self, workspace: Workspace, subscribers: tuple[Subscriber, ...] = ()):
        from ..application.ingestion import Ingestion
        from ..plugins.loaders import Loader
        from . import build_splitter

        config = self._config
        _, tokenizer = self._retrieval_routes()
        if config.ingestion.publish != "auto_on_all_success":
            raise ConfigError(
                "ingestion.publish", "ingest requires auto_on_all_success"
            )
        encoder = self.embedding()
        dispatcher = local_dispatcher(
            config.workspace, subscribers, jsonl=config.observability.log_jsonl
        )
        return Ingestion(
            workspace,
            encoder,
            lambda collection, root: Loader(
                collection_id=collection,
                source_root=root,
                revocation_count=workspace.manifest.revocation_count,
            ),
            build_splitter(config, encoder),
            dispatcher if config.features.observability else None,
            config.fingerprint,
            tokenizer,
            frozenset(config.ingestion.cache),
        )

    def ask(
        self,
        workspace: Workspace,
        text: str,
        collection_id: str,
        subscribers: tuple[Subscriber, ...] = (),
        *,
        filters: dict[str, str] | None = None,
    ):
        from ..application.answer import basic_rag
        from . import build_llm

        llm = build_llm(
            self._config, environ=self._env, transport=self._generation_transport
        )
        alias = self._config.active.llm
        assert alias

        result = self._retrieve(
            workspace,
            text,
            collection_id,
            subscribers,
            filters=filters,
            finalize=partial(basic_rag, llm=llm, model_alias=alias, question=text),
        )
        assert not isinstance(result, QueryResult)
        return result

    def ask_agent(
        self,
        workspace: Workspace,
        question: str,
        collection_id: str,
        subscribers: tuple[Subscriber, ...] = (),
        *,
        filters: dict[str, str] | None = None,
        policy: Literal["partial", "strict"] = "partial",
        authorized: Callable[[str], bool] | None = None,
        cancellation: Event | None = None,
        pipeline: PipelineLink | None = None,
        pinned: Snapshot | None = None,
        top_k: int | None = None,
        max_tokens: int | None = None,
    ):
        config = self._config
        if not config.features.agent:
            raise ConfigError("features.agent", "enable agent")
        import asyncio
        from uuid import uuid4

        from mcp_knowledge_hub_agent.answer import AgentTrace, answer
        from mcp_knowledge_hub_agent.runtime import Agent, AgentRequest, Stopped
        from mcp_knowledge_hub_agent.tools import LocalTools, Search

        from ..application.retrieval import pin_snapshot, read_evidence
        from ..contracts.execution import AgentReason, ContractError
        from . import build_llm

        llm = build_llm(config, environ=self._env, transport=self._generation_transport)
        allowed = config.retrieval.allowed_collections
        run_id = pipeline.run_id if pipeline else uuid4().hex
        trace_id = uuid4().hex
        dispatcher = (
            local_dispatcher(
                config.workspace, subscribers, jsonl=config.observability.log_jsonl
            )
            if config.features.observability
            else EventDispatcher(lambda _: None)
        )
        joined = EventDispatcher(AgentTrace(dispatcher, trace_id))
        versions: set[str] = set()

        def check(name: str):
            if (allowed is not None and name not in allowed) or (
                authorized and not authorized(name)
            ):
                return False
            if versions and workspace.manifest.any_revoked(versions):
                raise Stopped(AgentReason.EVIDENCE_UNAVAILABLE)
            return True

        attempt = 0

        def search(args: Search, context: ExecutionContext):
            nonlocal attempt
            if isinstance(snapshot, ContractError):
                return snapshot
            attempt += 1
            link = PipelineLink(
                run_id=uuid4().hex,
                parent_run_id=run_id,
                attempt=attempt,
                variant_id=pipeline.variant_id
                if pipeline
                else ("initial" if attempt == 1 else "supplement"),
            )
            result = self._retrieve(
                workspace,
                args.query,
                args.collection_id,
                (),
                filters=filters,
                cancellation=context.cancellation,
                pipeline=link,
                dispatcher=joined,
                pinned=snapshot,
                top_k=top_k,
                max_tokens=max_tokens,
                finalize=None,
            )
            if isinstance(result, QueryResult):
                for item in result.context:
                    if read_evidence(workspace, item.evidence_id, allowed) != item:
                        raise Stopped(AgentReason.EVIDENCE_UNAVAILABLE)
                    versions.add(item.document_version_id)
            return result

        agent = Agent(
            llm,
            {"search_knowledge": LocalTools(workspace, allowed, search)},
            joined,
            check,
            partial(answer, policy=policy),
            cancellation=cancellation,
        )
        assert config.active.llm
        request = AgentRequest(
            question=question,
            collection_id=collection_id,
            model_alias=config.active.llm,
        )
        with workspace.lease():
            snapshot = pin_snapshot(workspace, collection_id, allowed, trace_id, pinned)
            context = ExecutionContext(
                trace_id=trace_id,
                run_id=run_id,
                snapshot_id=None
                if isinstance(snapshot, ContractError)
                else snapshot.build.generation,
            )
            return asyncio.run(agent.run(request, context))

    def search(
        self,
        workspace: Workspace,
        text: str,
        collection_id: str,
        subscribers: tuple[Subscriber, ...] = (),
        *,
        filters: dict[str, str] | None = None,
        top_k: int | None = None,
        max_tokens: int | None = None,
        cancellation: Event | None = None,
        pipeline: PipelineLink | None = None,
        pinned: Snapshot | None = None,
        debug: LocalDebug | None = None,
    ):
        return self._retrieve(
            workspace,
            text,
            collection_id,
            subscribers,
            filters=filters,
            top_k=top_k,
            max_tokens=max_tokens,
            cancellation=cancellation,
            pipeline=pipeline,
            pinned=pinned,
            debug=debug,
            finalize=None,
        )

    def _retrieve[T = QueryResult](
        self,
        workspace: Workspace,
        text: str,
        collection_id: str,
        subscribers: tuple[Subscriber, ...] = (),
        *,
        dispatcher: EventDispatcher | None = None,
        finalize: Callable[[QueryResult, ExecutionContext, Span], T] | None,
        filters: dict[str, str] | None = None,
        top_k: int | None = None,
        max_tokens: int | None = None,
        cancellation: Event | None = None,
        pipeline: PipelineLink | None = None,
        pinned: Snapshot | None = None,
        debug: LocalDebug | None = None,
    ):
        started = monotonic(), datetime.now(UTC)
        from ..application.retrieval import search
        from ..application.routes import RetrievalPolicy
        from ..contracts.query import SearchFilters
        from ..core.evidence import ContextBudget
        from . import build_fusion

        retrieval = self._config.retrieval
        routes, tokenizer = self._retrieval_routes()
        try:
            conditions = SearchFilters.model_validate(
                {} if filters is None else filters
            )
        except ValueError:
            raise ConfigError("filters", "invalid search filters") from None
        with workspace.lease():
            return search(
                workspace,
                self.embedding(),
                text,
                collection_id,
                RetrievalPolicy(
                    routes,
                    retrieval.execution,
                    retrieval.min_successful_routes,
                    self._config.evaluation.strict_routes,
                ),
                tokenizer,
                build_fusion(self._config),
                self.reranker() if retrieval.reranker.enabled else None,
                ContextBudget(
                    top_k=min(
                        top_k or retrieval.context.top_k, retrieval.context.top_k
                    ),
                    max_tokens=min(
                        max_tokens or retrieval.context.max_tokens,
                        retrieval.context.max_tokens,
                    ),
                ),
                retrieval.allowed_collections,
                conditions,
                Tracer(
                    config_fingerprint=self._config.fingerprint,
                    pipeline=pipeline,
                    root_start=started,
                    debug=debug,
                )
                if self._config.features.observability
                else NoOpTracer(),
                dispatcher
                or local_dispatcher(
                    self._config.workspace,
                    subscribers,
                    jsonl=self._config.observability.log_jsonl,
                ),
                cancellation,
                run_id=pipeline.run_id if pipeline else None,
                pinned=pinned,
                finalize=finalize,
            )

    def runner(self, *, input_fields: set[str]) -> StageRunner:
        available = input_fields.copy()
        stages = []
        for path, stage in self._entries.values():
            missing = set(stage.description.requires) - available
            if missing:
                raise ConfigError(
                    f"{path}.implementation",
                    f"missing input: {', '.join(sorted(missing))}",
                )
            available.update(stage.description.produces)
            stages.append(stage)
        return StageRunner(tuple(stages))

    def close(self) -> None:
        self._pool.close()

    def __exit__(self, *args: object) -> None:
        self.close()
