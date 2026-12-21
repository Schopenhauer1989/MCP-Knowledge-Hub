from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from ..contracts import ContractError, ExecutionContext
from ..contracts.storage import (
    Checkpoint,
    ParentConflict,
    SnapshotMember,
    VectorStoreError,
)
from ..core.splitting import Splitter
from ..infrastructure.vectors import VectorStore
from ..infrastructure.workspace import Workspace
from ..observability.events import EventDispatcher
from ..observability.tracing import IngestTrace
from ..plugins.embedding import Embedding
from ..plugins.loaders import Loader


class IngestReport(BaseModel):
    run_id: str
    trace_id: str
    generation: str
    status: Literal["draft", "published", "failed"] = "draft"
    loaded: int = 0
    split: int = 0
    encoded: int = 0
    written: int = 0
    copied: int = 0

    error: ContractError | None = None


def _failure(exc: Exception, stage: str, context: ExecutionContext) -> ContractError:
    if isinstance(exc, ParentConflict):
        return ContractError(
            code="PARENT_CONFLICT",
            stage=stage,
            trace_id=context.trace_id,
            retryable=False,
            safe_message="Active snapshot changed during ingest",
        )
    if isinstance(exc, VectorStoreError):
        return exc.error
    return ContractError(
        code="INGEST_FAILED",
        stage=stage,
        trace_id=context.trace_id,
        retryable=False,
        safe_message=f"Ingest failed at {stage}",
    )


@dataclass
class Ingestion:
    workspace: Workspace
    encoder: Embedding
    splitter: Splitter
    dispatcher: EventDispatcher | None
    fingerprint: str

    def _stage(
        self,
        loader: Loader,
        path: Path,
        index: VectorStore,
        trace: IngestTrace,
        report: IngestReport,
    ) -> ContractError | None:
        manifest = self.workspace.manifest
        context = trace.context
        document_id = loader.identify(path).id
        version_id = None
        stage = "load"
        try:
            document, version = trace.run(stage, lambda _: loader.load(path))
            version_id = version.id
            report.loaded += 1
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
                entries = {
                    chunk.id: v for chunk, v in zip(chunks, vectors, strict=True)
                }
                stage = "upsert"
                trace.run(stage, lambda _: index.upsert(entries, context))
                report.written += len(entries)
                stage = "checkpoint"
                manifest.stage(
                    report.generation,
                    SnapshotMember(document=document, chunk_set=chunk_set),
                    version,
                )
                manifest.checkpoint(
                    report.run_id, checkpoint.model_copy(update={"status": "staged"})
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

    def run(self, source: Path, collection_id: str) -> IngestReport:
        run_id, generation = uuid4().hex, uuid4().hex
        manifest = self.workspace.manifest
        batch = ExecutionContext(
            trace_id=uuid4().hex, run_id=run_id, snapshot_id=generation
        )
        report = IngestReport(
            run_id=run_id, generation=generation, trace_id=batch.trace_id
        )
        batch_trace = IngestTrace(batch, self.dispatcher, self.fingerprint, "batch")
        traces: list[IngestTrace] = []
        stage = "create_index"
        try:
            current = manifest.active_snapshot(collection_id)
            parent = current.build.generation if current else None
            index = self.workspace.create_index(
                collection_id, generation, self.encoder.space.id, self.encoder.space
            )
            manifest.begin(run_id, index.build, parent)
            stage = "discover"
            directory = source.is_dir()
            loader = Loader(
                collection_id=collection_id,
                source_root=source if directory else source.parent,
            )
            paths = loader.discover() if directory else (Path(source.name),)
            for path in paths:
                context = ExecutionContext(
                    trace_id=uuid4().hex, run_id=run_id, snapshot_id=generation
                )
                trace = IngestTrace(context, self.dispatcher, self.fingerprint)
                traces.append(trace)
                stage = "checkpoint"
                error = self._stage(loader, path, index, trace, report)
                if error:
                    report.error = report.error or error
                stage = "discover"
            if not traces:
                raise ValueError("No supported sources")
            if not report.error:
                if current and parent:
                    stage = "copy"
                    updated = {cp.document_id for cp in manifest.checkpoints(run_id)}
                    retained = [
                        chunk.id
                        for member in current.members
                        if member.document.id not in updated
                        for chunk in member.chunk_set.chunks
                    ]
                    if retained:
                        index.copy_from(
                            self.workspace.open_index(collection_id, parent),
                            retained,
                            batch,
                        )
                        manifest.inherit(generation, parent)
                        report.copied = len(retained)
                stage = "publish"
                batch_trace.run("publish", lambda _: manifest.publish(index, batch))
        except Exception as exc:
            report.error = _failure(exc, stage, batch)
        report.status = "failed" if report.error else "published"
        for trace in traces:
            trace.record(report.status, report.error)
        batch_trace.record(report.status, report.error)
        return report
