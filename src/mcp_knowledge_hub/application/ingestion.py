from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path, PurePosixPath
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
    source_id: str

    def discover(self) -> Iterator[tuple[Path, SkipReason | None]]: ...
    def version_id(self, source: Path) -> str: ...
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
    cache_hits: int = 0
    tokenized: int = 0
    written: int = 0
    copied: int = 0
    skipped: int = 0
    warnings: tuple[str, ...] = ()

    error: ContractError | None = None


class Changes(BaseModel):
    added: list[str] = []
    modified: list[str] = []
    unchanged: list[str] = []
    missing: list[str] = []
    skipped: list[str] = []


class SyncReport(BaseModel):
    status: Literal["preview", "failed", "published"]
    scan_complete: bool
    source_id: str | None = None
    changes: Changes | None = None
    publication: IngestReport | None = None
    error: ContractError | None = None


def _failure(
    exc: Exception | KeyboardInterrupt, stage: str, context: ExecutionContext
) -> ContractError:
    if isinstance(exc, VectorStoreError):
        return exc.error
    match exc:
        case ModelUnavailable():
            code, message = "MODEL_UNAVAILABLE", str(exc)
        case ParentConflict():
            code, message = (
                "PARENT_CONFLICT",
                "Active snapshot changed, revalidate the draft",
            )
        case NoTextLayer():
            code, message = "no_text_layer", "PDF has no extractable text layer"
        case UnicodeDecodeError():
            code, message = "INVALID_ENCODING", "Expected UTF-8 input"
        case FileNotFoundError():
            code, message = "FILE_NOT_FOUND", "Required file not found"
        case NotADirectoryError():
            code, message = "NOT_DIRECTORY", "Sync requires a directory"
        case InterruptedError() | KeyboardInterrupt():
            code, message = "INTERRUPTED", "Scan interrupted"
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


@dataclass(frozen=True)
class PlannedDocument:
    document: Document
    previous: SnapshotMember | None = None
    reason: SkipReason | None = None

    def can_reuse(self, splitter: Splitter) -> bool:
        return (
            self.previous is not None
            and self.previous.chunk_set.splitter_fingerprint == splitter.fingerprint
        )

    @property
    def progress(self) -> IngestProgress:
        return IngestProgress(
            document_id=self.document.id,
            reason=self.reason,
            version_id=self.previous.chunk_set.document_version_id
            if self.previous
            else None,
        )


@dataclass(frozen=True)
class SyncScan:
    current: Snapshot | None
    loader: Source
    plan: list[PlannedDocument]
    removed: frozenset[str]


@dataclass
class Ingestion:
    workspace: Workspace
    encoder: Encoder
    open_source: Callable[[str, Path], Source]
    splitter: Splitter
    dispatcher: EventDispatcher | None
    fingerprint: str
    tokenizer: Tokenizer | None
    cache: frozenset[str]
    _temporary: dict[str, EmbeddingVector] | None = field(default=None, init=False)

    @property
    def _pinned(self) -> bool:
        return self.encoder.space.revision.strip().casefold() not in {
            "",
            "unknown",
            "latest",
        }

    def _dense_compatible(self, current: Snapshot) -> bool:
        return self._pinned and current.build.space == self.encoder.space

    def _plan(
        self,
        loader: Source,
        source: Path,
        current: Snapshot | None,
        *,
        sync: bool = False,
    ) -> Iterator[PlannedDocument]:
        previous = {m.document.id: m for m in current.members} if current else {}
        dense_changed = current and not self._dense_compatible(current)
        sparse_changed = current and current.sparse_fingerprint != (
            self.tokenizer.fingerprint if self.tokenizer else None
        )
        paths = (
            loader.discover()
            if sync or source.is_dir()
            else ((Path(source.name), None),)
        )
        for path, reason in paths:
            document = loader.identify(path)
            if reason:
                yield PlannedDocument(document, reason=reason)
                continue
            member = previous.pop(document.id, None)
            if sync or ("file" in self.cache and member):
                try:
                    version_id = loader.version_id(path)
                except (OSError, ValueError):
                    if sync:
                        raise
                    version_id = None
                if member and version_id == member.chunk_set.document_version_id:
                    planned = PlannedDocument(document, member)
                    if (
                        not dense_changed
                        and not sparse_changed
                        and planned.can_reuse(self.splitter)
                    ):
                        planned = PlannedDocument(document, member, "unchanged")
                    yield planned
                    continue
            yield PlannedDocument(document)

    def sync(self, source: Path, collection_id: str, *, dry_run: bool) -> SyncReport:
        with self.workspace.lease():
            current = self.workspace.manifest.active_snapshot(collection_id)
            try:
                loader = self.open_source(collection_id, source)
                plan = list(self._plan(loader, source, current, sync=True))
            except (OSError, ValueError, KeyboardInterrupt) as exc:
                return SyncReport(
                    status="failed",
                    scan_complete=False,
                    error=_failure(exc, "scan", ExecutionContext(trace_id=uuid4().hex)),
                )
            bound = (
                {
                    m.document.id: m.document.source_key
                    for m in current.members
                    if m.document.source_id == loader.source_id
                }
                if current
                else {}
            )
            changes = Changes()
            for item in plan:
                key = item.document.source_key
                previous = bound.pop(item.document.id, None)
                if item.reason == "unchanged":
                    changes.unchanged.append(key)
                elif item.reason:
                    changes.skipped.append(key)
                elif previous is None:
                    changes.added.append(key)
                else:
                    changes.modified.append(key)
            skipped = set(changes.skipped)
            bound = {
                document_id: key
                for document_id, key in bound.items()
                if all(
                    str(parent) not in skipped for parent in PurePosixPath(key).parents
                )
            }
            changes.missing = sorted(bound.values())
            report = SyncReport(
                status="preview",
                scan_complete=True,
                source_id=loader.source_id,
                changes=changes,
            )
            if dry_run:
                return report
            scan = SyncScan(current, loader, plan, frozenset(bound))
            publication = self._run(source, collection_id, scan=scan)
        self._finish(publication)
        report.status = "failed" if publication.error else "published"
        report.error = publication.error
        report.publication = publication
        return report

    def _encode(
        self, texts: list[str], context: ExecutionContext, report: IngestReport
    ) -> tuple[EmbeddingVector, ...] | ContractError:
        if "embedding" not in self.cache:
            result = self.encoder.embed_documents(texts, context)
            if not isinstance(result, ContractError):
                report.encoded += len(result)
            return result
        prefix = self.encoder.space.id.encode()
        keys = [sha256(prefix + text.encode()).hexdigest() for text in texts]
        distinct = dict(zip(keys, texts, strict=True))
        manifest = self.workspace.manifest
        vectors = (
            manifest.cached_vectors(set(keys))
            if self._temporary is None
            else self._temporary
        )
        missing = [key for key in distinct if key not in vectors]
        if missing:
            encoded = self.encoder.embed_documents(
                [distinct[key] for key in missing], context
            )
            if isinstance(encoded, ContractError):
                return encoded
            fresh = dict(zip(missing, encoded, strict=True))
            if self._pinned:
                manifest.cache_vectors(fresh)
            vectors.update(fresh)
            report.encoded += len(encoded)
        report.cache_hits += len(keys) - len(missing)
        return tuple(vectors[key] for key in keys)

    def _stage(
        self,
        loader: Source,
        item: PlannedDocument,
        index: VectorStore | None,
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
            document = item.document
            if progress.version_id:
                version = manifest.read_version(progress.version_id)
            else:
                _, version = trace.run(
                    stage, lambda _: loader.load(Path(document.source_key))
                )
                report.loaded += 1
            version_id = version.id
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
            if item.previous and item.can_reuse(self.splitter):
                chunk_set = item.previous.chunk_set
            else:
                chunk_set = trace.run(stage, lambda _: self.splitter.split(version))
                report.split += len(chunk_set.chunks)
            chunks = chunk_set.chunks
            if not chunks:
                raise ValueError("Empty document")
            trace.progress = trace.progress.model_copy(update={"chunks": len(chunks)})
            if index is not None:
                stage = "encode"
                before = report.encoded
                vectors = trace.run(
                    stage,
                    lambda _: self._encode(
                        [chunk.retrieval_text for chunk in chunks], context, report
                    ),
                )
                if isinstance(vectors, ContractError):
                    manifest.checkpoint(
                        report.run_id,
                        checkpoint.model_copy(
                            update={"status": "failed", "error": vectors}
                        ),
                    )
                    return vectors
                trace.progress = trace.progress.model_copy(
                    update={"encoded": report.encoded - before}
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
        removed: frozenset[str],
    ) -> int:
        manifest = self.workspace.manifest
        updated = {cp.document_id for cp in manifest.checkpoints(report.run_id)}
        retained = [
            chunk.id
            for member in current.members
            if member.document.id not in updated and member.document.id not in removed
            for chunk in member.chunk_set.chunks
        ]
        if retained:
            parent = current.build
            index.copy_from(
                self.workspace.open_index(parent.collection_id, parent.generation),
                retained,
                context,
            )
            manifest.inherit(report.run_id, removed)
        return len(retained)

    def run(self, source: Path, collection_id: str) -> IngestReport:
        with self.workspace.lease():
            report = self._run(source, collection_id)
        return self._finish(report)

    def _finish(self, report: IngestReport) -> IngestReport:
        if report.status == "published":
            self.workspace.collect()
        report.warnings = self.workspace.warnings
        return report

    def _run(
        self, source: Path, collection_id: str, *, scan: SyncScan | None = None
    ) -> IngestReport:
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

        traces: list[IngestTrace] = []
        batch = None
        stage = "discover"
        try:
            current = scan.current if scan else manifest.active_snapshot(collection_id)
            removed = scan.removed if scan else frozenset()
            self._temporary = (
                {}
                if not self._pinned or (current and not self._dense_compatible(current))
                else None
            )
            if scan:
                loader, plan = scan.loader, scan.plan
            else:
                loader = self.open_source(
                    collection_id, source if source.is_dir() else source.parent
                )
                plan = list(self._plan(loader, source, current))
            if current and not removed and all(item.reason for item in plan):
                report.generation = current.build.generation
            batch = start()
            batch_context = batch.context
            for item in plan:
                if item.reason:
                    report.skipped += 1
                    start(item.progress).record("skipped")
            pending = [item for item in plan if not item.reason]
            if not pending and not removed:
                if not (scan and current) and not any(
                    item.reason == "unchanged" for item in plan
                ):
                    raise ValueError("No supported sources")
                report.status = "published"
                batch.record(report.status)
                return report
            if current and not self._dense_compatible(current):
                excluded = removed | {item.document.id for item in pending}
                pending.extend(
                    PlannedDocument(member.document, member)
                    for member in current.members
                    if member.document.id not in excluded
                )
            stage = "create_index"
            reuse_dense = (
                current
                and not removed
                and self._dense_compatible(current)
                and all(item.can_reuse(self.splitter) for item in pending)
            )
            if current and reuse_dense:
                index = self.workspace.reuse_index(
                    report.run_id, report.generation, current.build
                )
            else:
                parent = current.build.generation if current else None
                index = self.workspace.create_index(
                    collection_id,
                    report.generation,
                    self.encoder.space.id,
                    self.encoder.space,
                    run_id=report.run_id,
                    parent=parent,
                )
            for item in pending:
                trace = start(item.progress)
                traces.append(trace)
                stage = "checkpoint"
                error = self._stage(
                    loader, item, None if reuse_dense else index, trace, report
                )
                report.error = report.error or error
            if not report.error:
                if reuse_dense:
                    manifest.inherit(report.run_id)
                elif current:
                    stage = "copy"
                    report.copied = batch.run(
                        stage,
                        lambda _: self._copy(
                            current, index, batch_context, report, removed
                        ),
                    )
                stage = "publish"
                tokenizer = self.tokenizer
                if tokenizer is not None:
                    report.tokenized = batch.run(
                        "sparse",
                        lambda _: manifest.prepare_sparse(
                            report.run_id, tokenizer, current
                        ),
                    )
                batch.run(
                    stage,
                    lambda _: manifest.publish(
                        index, batch_context, tokenizer, removed=removed
                    ),
                )
        except Exception as exc:
            batch = batch or start()
            report.error = _failure(exc, stage, batch.context)
        report.status = "failed" if report.error else "published"
        for trace in traces:
            trace.record(report.status, report.error)
        batch.record(report.status, report.error)
        return report
