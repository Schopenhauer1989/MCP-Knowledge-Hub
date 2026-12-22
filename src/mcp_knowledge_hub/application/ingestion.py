from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path, PurePosixPath
from threading import Event
from time import monotonic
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
    IngestJob,
    JobCancelled,
    JobDocument,
    JobError,
    ParentConflict,
    PartialPublication,
    ProcessingFingerprints,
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
    def read(
        self, source: Path
    ) -> tuple[Document, str, Callable[[], DocumentVersion]]: ...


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
    status: Literal["cancelled", "draft", "published", "failed"] = "draft"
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
        case JobCancelled():
            code, message = "CANCELLED", "Ingestion cancelled"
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
            status="skipped" if self.reason else "pending",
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
class EncodingRun:
    temporary: dict[str, EmbeddingVector] | None
    deadline: float = field(default_factory=lambda: monotonic() + 15)
    retries: int = 0

    def wait(self, error: ContractError, trace: IngestTrace) -> bool:
        if not error.retryable or self.retries >= 2:
            return False
        delay = 0.05 * (2**self.retries)
        if monotonic() + delay >= self.deadline:
            return False
        trace.record("retry_attempt", error)
        self.retries += 1
        return (
            not trace.context.cancellation.wait(delay) and monotonic() < self.deadline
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
    cache: frozenset[str]
    cancellation: Event | None = None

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

    def delete(
        self, collection_id: str, document_id: str, version: str, generation: str
    ) -> IngestReport:
        with self.workspace.lease():
            current = self.workspace.manifest.active_snapshot(collection_id)
            if (
                not current
                or current.build.generation != generation
                or not any(
                    m.document.id == document_id
                    and m.chunk_set.document_version_id == version
                    for m in current.members
                )
            ):
                raise JobError("Active snapshot changed")
            scan = SyncScan(
                current,
                self.open_source(collection_id, Path.cwd()),
                [],
                frozenset([document_id]),
            )
            report = self._run(
                Path.cwd(), collection_id, scan=scan, report=IngestReport()
            )
        return self._finish(report)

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
            publication = self._run(
                source, collection_id, scan=scan, report=IngestReport()
            )
        self._finish(publication)
        report.status = "failed" if publication.error else "published"
        report.error = publication.error
        report.publication = publication
        return report

    def _encode(
        self,
        texts: list[str],
        trace: IngestTrace,
        report: IngestReport,
        encoding: EncodingRun,
    ) -> tuple[tuple[EmbeddingVector, ...] | ContractError, int]:
        attempts = 0
        while True:
            self.workspace.manifest.check_cancelled(report.run_id)
            attempts += 1
            vectors = trace.run(
                "encode",
                lambda _: self._encode_once(texts, trace.context, report, encoding),
            )
            if not isinstance(vectors, ContractError) or not encoding.wait(
                vectors, trace
            ):
                return vectors, attempts

    def _encode_once(
        self,
        texts: list[str],
        context: ExecutionContext,
        report: IngestReport,
        encoding: EncodingRun,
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
            if encoding.temporary is None
            else encoding.temporary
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
        encoding: EncodingRun,
    ) -> ContractError | None:
        manifest = self.workspace.manifest
        context = trace.context
        progress = trace.progress
        assert progress is not None
        document_id = progress.document_id
        version_id = None
        attempts = 1
        stage = "load"
        try:
            document = item.document
            if progress.version_id:
                version = manifest.read_version(progress.version_id)
            else:
                _, version_id, parse = trace.run(
                    stage, lambda _: loader.read(Path(document.source_key))
                )
                trace.progress = progress.model_copy(update={"version_id": version_id})
                stage = "parse"
                version = trace.run(stage, lambda _: parse())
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
                hits = report.cache_hits
                vectors, attempts = self._encode(
                    [chunk.retrieval_text for chunk in chunks], trace, report, encoding
                )
                checkpoint = checkpoint.model_copy(update={"attempts": attempts})
                if isinstance(vectors, ContractError):
                    manifest.checkpoint(
                        report.run_id,
                        checkpoint.model_copy(
                            update={"status": "failed", "error": vectors}
                        ),
                    )
                    trace.progress = trace.progress.model_copy(
                        update={"status": "failed", "failure_stage": stage}
                    )
                    return vectors
                trace.progress = trace.progress.model_copy(
                    update={
                        "encoded": report.encoded - before,
                        "cache_hits": report.cache_hits - hits,
                    }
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
            trace.progress = trace.progress.model_copy(update={"status": "staged"})
            trace.record("staged")
            return None
        except JobCancelled:
            raise
        except Exception as exc:
            error = _failure(exc, "load" if stage == "parse" else stage, context)
            assert trace.progress
            trace.progress = trace.progress.model_copy(
                update={"status": "failed", "failure_stage": stage}
            )
        manifest.checkpoint(
            report.run_id,
            Checkpoint(
                attempts=attempts,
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
        trace: IngestTrace,
        report: IngestReport,
        removed: frozenset[str],
        encoding: EncodingRun,
    ) -> tuple[SnapshotMember, ...]:
        manifest = self.workspace.manifest
        context = trace.context
        updated = {
            cp.document_id
            for cp in manifest.checkpoints(report.run_id)
            if cp.status == "staged"
        }
        rebuilt = []
        retained = []
        compatible = self._dense_compatible(current)
        for member in current.members:
            if member.document.id in updated or member.document.id in removed:
                continue
            chunks = member.chunk_set
            if (
                not compatible
                and chunks.splitter_fingerprint != self.splitter.fingerprint
            ):
                version = manifest.read_version(chunks.document_version_id)
                chunks = self.splitter.split(version)
                report.split += len(chunks.chunks)
                rebuilt.append(
                    SnapshotMember(document=member.document, chunk_set=chunks)
                )
            retained.extend(chunks.chunks)
        if retained:
            parent = current.build
            if compatible:
                index.copy_from(
                    self.workspace.open_index(parent.collection_id, parent.generation),
                    [chunk.id for chunk in retained],
                    context,
                )
                report.copied = len(retained)
            else:
                vectors, _ = self._encode(
                    [c.retrieval_text for c in retained], trace, report, encoding
                )
                if isinstance(vectors, ContractError):
                    raise VectorStoreError(vectors)
                index.upsert(
                    {c.id: v for c, v in zip(retained, vectors, strict=True)}, context
                )
                report.written += len(retained)
        return tuple(rebuilt)

    def run(self, source: Path, collection_id: str) -> IngestReport:
        report = IngestReport()
        with (
            self.workspace.lease(),
            self.workspace.manifest.executing(report.run_id, self.cancellation),
        ):
            report = self._run(source, collection_id, report=report)
            self.workspace.manifest.finish_job(report.run_id, report.error)
        return self._finish(report)

    def _finish(self, report: IngestReport) -> IngestReport:
        self.workspace.collect()
        report.warnings = self.workspace.warnings
        return report

    def discard(self, run_id: str) -> IngestJob:
        job = self.workspace.manifest.cancel_job(run_id, discard=True)
        self.workspace.collect()
        return job

    def preview(self, run_id: str) -> PartialPublication:
        manifest = self.workspace.manifest
        job = manifest.job(run_id)
        if job.status == "discarded":
            raise JobError("Draft discarded")
        current = manifest.active_snapshot(job.collection_id)
        if job.parent != (current.build.generation if current else None):
            raise JobError("Active snapshot changed")
        previous = {m.document.id for m in current.members} if current else set()
        staged = tuple(d.source_key for d in job.documents if d.status == "staged")
        failed = [d for d in job.documents if d.status == "failed"]
        if (
            not staged
            or not failed
            or any(
                d.status not in ("skipped", "staged", "failed") for d in job.documents
            )
        ):
            raise JobError("Expected a partially successful draft")
        return PartialPublication(
            publish=staged,
            retain=tuple(d.source_key for d in failed if d.document_id in previous),
            exclude=tuple(
                d.source_key for d in failed if d.document_id not in previous
            ),
            confirmation=sha256(job.model_dump_json().encode()).hexdigest(),
        )

    def publish(self, run_id: str, confirmation: str) -> IngestJob:
        return self._recover(run_id, confirmation=confirmation)

    def resume(self, run_id: str, *, retry: str | None = None) -> IngestJob:
        return self._recover(run_id, retry=retry)

    def _recover(
        self, run_id: str, *, retry: str | None = None, confirmation: str | None = None
    ) -> IngestJob:
        manifest = self.workspace.manifest
        with self.workspace.lease(), manifest.executing(run_id, self.cancellation):
            job = manifest.job(run_id)
            if job.status == "discarded":
                raise JobError("Draft discarded")
            if (
                confirmation is not None
                and confirmation != self.preview(run_id).confirmation
            ):
                raise JobError("Invalid or outdated confirmation")
            if job.status in ("published", "partial"):
                return job
            if retry is not None and not any(
                doc.status == "failed" and doc.document_id == retry
                for doc in job.documents
            ):
                raise JobError("Expected a failed document ID")
            source = manifest.job_source(run_id)
            report = self._run(
                source,
                job.collection_id,
                report=IngestReport(run_id=job.run_id, generation=job.generation),
                job=job,
                retry=retry,
                partial=confirmation is not None,
            )
            manifest.finish_job(run_id, report.error)
        if report.status == "published":
            if self.dispatcher:
                self.dispatcher.record_publication(
                    {doc.trace_id for doc in job.documents if doc.status == "staged"}
                )
            self.workspace.collect()
        return manifest.job(run_id)

    def _prepare(
        self,
        source: Path,
        collection_id: str,
        current: Snapshot | None,
        report: IngestReport,
        job: IngestJob | None,
        scan: SyncScan | None,
    ) -> tuple[Source, list[PlannedDocument], dict[str, JobDocument]]:
        manifest = self.workspace.manifest
        processing = ProcessingFingerprints(
            embedding=self.encoder.space.id,
            splitter=self.splitter.fingerprint,
            tokenizer=self.tokenizer.fingerprint if self.tokenizer else None,
        )
        initial = job or IngestJob(
            run_id=report.run_id,
            trace_id=report.trace_id,
            generation=report.generation,
            collection_id=collection_id,
            parent=current.build.generation if current else None,
            processing=processing,
            documents=(),
        )
        if scan:
            loader, plan = scan.loader, scan.plan
        else:
            if not job:
                manifest.begin_job(source, initial)
            loader = self.open_source(
                collection_id, source if source.is_dir() else source.parent
            )
            plan = list(self._plan(loader, source, current))
        if job:
            documents = {doc.document_id: doc for doc in job.documents}
            if job.parent != (current.build.generation if current else None):
                raise JobError("Active snapshot changed")
            if job.processing != processing or not self._pinned:
                raise JobError("Processing changed or revision unknown")
            if documents.keys() != {item.document.id for item in plan}:
                raise JobError("Source selection changed")
            for position, item in enumerate(plan):
                doc = documents[item.document.id]
                if item.reason == "unchanged" and doc.reason is None:
                    item = plan[position] = PlannedDocument(
                        item.document, item.previous
                    )
                if item.reason != doc.reason:
                    raise JobError("Source changed")
                if doc.status == "staged":
                    version = item.progress.version_id or loader.version_id(
                        Path(doc.source_key)
                    )
                    if version != doc.version_id:
                        raise JobError("Staged input changed")
            if manifest.shares_dense(job.generation) and any(
                not item.reason and not item.can_reuse(self.splitter) for item in plan
            ):
                raise JobError("Input changed for shared Dense index")
            manifest.resume_job(report.run_id, report.trace_id)
        else:
            if (
                current
                and not (scan and scan.removed)
                and all(item.reason for item in plan)
            ):
                report.generation = current.build.generation
            documents = {
                item.document.id: JobDocument(
                    attempts=0,
                    trace_id=uuid4().hex,
                    document_id=item.document.id,
                    source_key=item.document.source_key,
                    version_id=item.progress.version_id,
                    status="skipped" if item.reason else "pending",
                    reason=item.reason,
                )
                for item in plan
            }
            if not scan:
                manifest.plan_job(
                    initial.model_copy(
                        update={
                            "generation": report.generation,
                            "documents": tuple(documents.values()),
                        }
                    )
                )
        return loader, plan, documents

    def _run(
        self,
        source: Path,
        collection_id: str,
        *,
        report: IngestReport,
        job: IngestJob | None = None,
        retry: str | None = None,
        partial: bool = False,
        scan: SyncScan | None = None,
    ) -> IngestReport:
        manifest = self.workspace.manifest

        def start(
            progress: IngestProgress | None = None, trace_id: str | None = None
        ) -> IngestTrace:
            context = ExecutionContext(
                trace_id=trace_id or report.trace_id,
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
        failures: dict[str, ContractError] = {}
        batch = None
        stage = "discover"
        try:
            current = scan.current if scan else manifest.active_snapshot(collection_id)
            removed = scan.removed if scan else frozenset()
            loader, plan, documents = self._prepare(
                source, collection_id, current, report, job, scan
            )
            batch = start()
            batch_context = batch.context
            for item in plan:
                if item.reason and not job:
                    report.skipped += 1
                    start(item.progress, documents[item.document.id].trace_id).record(
                        "skipped"
                    )
            pending = [item for item in plan if not item.reason]
            if not pending and not removed:
                if not (scan and current) and not any(
                    item.reason == "unchanged" for item in plan
                ):
                    raise ValueError("No supported sources")
                report.status = "published"
                batch.record(report.status)
                return report
            stage = "create_index"
            reuse_dense = (
                current
                and not removed
                and self._dense_compatible(current)
                and all(item.can_reuse(self.splitter) for item in pending)
            )
            recovered = (
                self.workspace.resume_index(report.run_id, batch_context)
                if job
                else None
            )
            if recovered:
                index, reuse_dense = recovered
            elif current and reuse_dense:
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
            encoding = EncodingRun(
                {}
                if not self._pinned or (current and not self._dense_compatible(current))
                else None
            )
            for item in pending:
                manifest.check_cancelled(report.run_id)
                doc = documents[item.document.id]
                if doc.status == "staged" or partial:
                    continue
                if retry is not None and doc.document_id != retry:
                    report.error = (
                        report.error
                        or doc.error
                        or _failure(ValueError(), "pending", batch_context)
                    )
                    continue
                trace = start(item.progress, uuid4().hex if job else doc.trace_id)
                traces.append(trace)
                stage = "checkpoint"
                error = self._stage(
                    loader,
                    item,
                    None if reuse_dense else index,
                    trace,
                    report,
                    encoding,
                )
                if error:
                    failures[trace.context.trace_id] = error
                report.error = report.error or error
            manifest.check_cancelled(report.run_id)
            if not report.error:
                rebuilt = ()
                if current and not reuse_dense:
                    stage = "copy"
                    rebuilt = batch.run(
                        stage,
                        lambda _, trace=batch: self._copy(
                            current, index, trace, report, removed, encoding
                        ),
                    )
                manifest.inherit(report.run_id, removed, rebuilt)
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
                        index,
                        batch_context,
                        tokenizer,
                        removed=removed,
                        rebuilt=rebuilt,
                        approved_failures=frozenset(
                            d.document_id
                            for d in documents.values()
                            if partial and d.status == "failed"
                        ),
                    ),
                )
        except JobError:
            raise
        except Exception as exc:
            if job and stage == "discover":
                raise JobError("Cannot revalidate job source") from None
            batch = batch or start()
            report.error = _failure(exc, stage, batch.context)
        report.status = "failed" if report.error else "published"
        if report.error and report.error.code == "CANCELLED":
            report.status = "cancelled"
        for trace in traces:
            if report.status == "published" and trace.progress:
                trace.progress = trace.progress.model_copy(
                    update={"status": "published"}
                )
            failure = failures.get(trace.context.trace_id)
            trace.record("failed" if failure else report.status, failure)
        partial_publication = (
            partial
            and report.status == "published"
            and job
            and any(doc.status == "failed" for doc in job.documents)
        )
        batch.record("partial" if partial_publication else report.status, report.error)
        return report
