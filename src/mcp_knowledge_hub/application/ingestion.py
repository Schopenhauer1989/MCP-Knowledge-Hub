from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from ..contracts import (
    ContractError,
    Document,
    DocumentVersion,
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
)
from ..contracts.documents import NoTextLayer
from ..contracts.embedding import ModelUnavailable
from ..contracts.execution import IngestProgress, SkipReason
from ..contracts.storage import (
    Checkpoint,
    ParentConflict,
    Snapshot,
    SnapshotMember,
    VectorStoreError,
)
from ..core.bm25 import Tokenizer
from ..core.splitting import Splitter
from ..infrastructure.vectors import VectorStore
from ..infrastructure.workspace import Workspace
from ..observability.events import EventDispatcher
from ..observability.tracing import IngestTrace


class Source(Protocol):
    def discover(self) -> Iterator[tuple[Path, SkipReason | None]]: ...
    def identify(self, source: Path) -> Document: ...
    def load(self, source: Path) -> tuple[Document, DocumentVersion]: ...


class Encoder(Protocol):
    @property
    def space(self) -> EmbeddingSpace: ...

    def embed_documents(
        self, texts: Sequence[str], context: ExecutionContext
    ) -> tuple[EmbeddingVector, ...] | ContractError: ...


class IngestReport(BaseModel):
    run_id: str = Field(default_factory=lambda: uuid4().hex)
    trace_id: str = Field(default_factory=lambda: uuid4().hex)
    generation: str = Field(default_factory=lambda: uuid4().hex)
    status: Literal["draft", "published", "failed"] = "draft"
    loaded: int = 0
    split: int = 0
    encoded: int = 0
    written: int = 0
    copied: int = 0
    skipped: int = 0

    error: ContractError | None = None


def _failure(exc: Exception, stage: str, context: ExecutionContext) -> ContractError:
    if isinstance(exc, VectorStoreError):
        return exc.error
    match exc:
        case ModelUnavailable():
            code, message = "MODEL_UNAVAILABLE", str(exc)
        case ParentConflict():
            code, message = "PARENT_CONFLICT", "Active snapshot changed during ingest"
        case NoTextLayer():
            code, message = "no_text_layer", "PDF has no extractable text layer"
        case UnicodeDecodeError():
            code, message = "INVALID_ENCODING", "Expected UTF-8 input"
        case FileNotFoundError():
            code, message = "FILE_NOT_FOUND", "Required file not found"
        case PermissionError():
            code, message = "ACCESS_DENIED", "Access denied"
        case ValueError() if stage == "split":
            code, message = "SPLIT_FAILED", "Check document content and token budget"
        case ValueError() if stage == "load":
            code, message = (
                "INVALID_SOURCE",
                "Check source format, location and content",
            )
        case ValueError() if stage == "discover":
            code, message = "NO_DOCUMENTS", "No supported documents found"
        case _:
            code, message = "INGEST_FAILED", f"Ingest failed at {stage}"
    return ContractError(
        code=code,
        stage=stage,
        trace_id=context.trace_id,
        retryable=False,
        safe_message=message,
    )


@dataclass
class Ingestion:
    workspace: Workspace
    encoder: Encoder
    open_source: Callable[[str, Path], Source]
    splitter: Splitter
    dispatcher: EventDispatcher | None
    fingerprint: str
    tokenizer: Tokenizer | None

    def _stage(
        self,
        loader: Source,
        path: Path,
        index: VectorStore,
        trace: IngestTrace,
        report: IngestReport,
    ) -> ContractError | None:
        manifest = self.workspace.manifest
        context = trace.context
        progress = trace.progress
        assert progress is not None
        document_id = progress.document_id
        version_id = None
        stage = "load"
        try:
            document, version = trace.run(stage, lambda _: loader.load(path))
            version_id = version.id
            report.loaded += 1
            trace.progress = progress.model_copy(update={"version_id": version_id})
            stage = "checkpoint"
            checkpoint = Checkpoint(
                trace_id=context.trace_id,
                document_id=document_id,
                version_id=version_id,
                status="loaded",
            )
            manifest.checkpoint(report.run_id, checkpoint)
            stage = "split"
            chunk_set = trace.run(stage, lambda _: self.splitter.split(version))
            chunks = chunk_set.chunks
            if not chunks:
                raise ValueError("Empty document")
            report.split += len(chunks)
            trace.progress = trace.progress.model_copy(update={"chunks": len(chunks)})
            stage = "encode"
            vectors = trace.run(
                stage,
                lambda _: self.encoder.embed_documents(
                    [chunk.retrieval_text for chunk in chunks], context
                ),
            )
            if isinstance(vectors, ContractError):
                error = vectors
            else:
                report.encoded += len(vectors)
                trace.progress = trace.progress.model_copy(
                    update={"encoded": len(vectors)}
                )
                entries = {
                    chunk.id: v for chunk, v in zip(chunks, vectors, strict=True)
                }
                stage = "upsert"
                trace.run(stage, lambda _: index.upsert(entries, context))
                report.written += len(entries)
                trace.progress = trace.progress.model_copy(
                    update={"written": len(entries)}
                )
                stage = "checkpoint"
                manifest.stage(
                    report.run_id,
                    SnapshotMember(document=document, chunk_set=chunk_set),
                    version,
                    checkpoint,
                )
                trace.record("staged")
                return None
        except Exception as exc:
            error = _failure(exc, stage, context)
        manifest.checkpoint(
            report.run_id,
            Checkpoint(
                trace_id=context.trace_id,
                document_id=document_id,
                version_id=version_id,
                status="failed",
                error=error,
            ),
        )
        return error

    def _copy(
        self,
        current: Snapshot,
        index: VectorStore,
        context: ExecutionContext,
        report: IngestReport,
    ) -> int:
        manifest = self.workspace.manifest
        updated = {cp.document_id for cp in manifest.checkpoints(report.run_id)}
        retained = [
            chunk.id
            for member in current.members
            if member.document.id not in updated
            for chunk in member.chunk_set.chunks
        ]
        if retained:
            parent = current.build
            index.copy_from(
                self.workspace.open_index(parent.collection_id, parent.generation),
                retained,
                context,
            )
            manifest.inherit(report.run_id)
        return len(retained)

    def run(self, source: Path, collection_id: str) -> IngestReport:
        report = IngestReport()
        manifest = self.workspace.manifest

        def start(progress: IngestProgress | None = None) -> IngestTrace:
            context = ExecutionContext(
                trace_id=uuid4().hex if progress else report.trace_id,
                run_id=report.run_id,
                snapshot_id=report.generation,
            )
            return IngestTrace(
                context,
                self.dispatcher,
                self.fingerprint,
                "ingest" if progress else "batch",
                progress,
            )

        batch = start()
        traces: list[IngestTrace] = []
        stage = "create_index"
        try:
            current = manifest.active_snapshot(collection_id)
            parent = current.build.generation if current else None
            index = self.workspace.create_index(
                collection_id,
                report.generation,
                self.encoder.space.id,
                self.encoder.space,
                run_id=report.run_id,
                parent=parent,
            )
            stage = "discover"
            directory = source.is_dir()
            loader = self.open_source(
                collection_id, source if directory else source.parent
            )
            paths = loader.discover() if directory else ((Path(source.name), None),)
            for path, reason in paths:
                trace = start(
                    IngestProgress(document_id=loader.identify(path).id, reason=reason)
                )
                if reason:
                    report.skipped += 1
                    trace.record("skipped")
                    continue
                traces.append(trace)
                stage = "checkpoint"
                error = self._stage(loader, path, index, trace, report)
                report.error = report.error or error
                stage = "discover"
            if not traces:
                raise ValueError("No supported sources")
            if not report.error:
                if current:
                    stage = "copy"
                    report.copied = batch.run(
                        stage,
                        lambda _: self._copy(current, index, batch.context, report),
                    )
                stage = "publish"
                batch.run(
                    stage,
                    lambda _: manifest.publish(index, batch.context, self.tokenizer),
                )
        except Exception as exc:
            report.error = _failure(exc, stage, batch.context)
        report.status = "failed" if report.error else "published"
        for trace in traces:
            trace.record(report.status, report.error)
        batch.record(report.status, report.error)
        return report
