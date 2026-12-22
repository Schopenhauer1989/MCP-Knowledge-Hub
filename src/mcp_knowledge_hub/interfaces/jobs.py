from base64 import b64decode
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import rmtree
from threading import BoundedSemaphore, Event
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, PrivateAttr, field_validator

from ..application.comparison import Report
from ..bootstrap import Registry
from ..bootstrap.schema import Config
from ..contracts.execution import IngestProgress, TraceEvent
from ..contracts.storage import IngestJob, JobCancelled, JobError
from ..infrastructure.workspace import Workspace
from .cli import PROFILE
from .mcp import Input
from .stdio import current_policy


class Upload(Input):
    name: str = Field(pattern=r"^[^/\\\x00]+$", max_length=255)
    content_base64: str = Field(min_length=0, max_length=16 * 1024 * 1024)

    @field_validator("name")
    @classmethod
    def valid_name(cls, name: str):
        if name in (".", ".."):
            raise ValueError
        return name

    @field_validator("content_base64")
    @classmethod
    def valid_content(cls, value: str):
        b64decode(value, validate=True)
        return value

    def save(self, root: Path):
        with (root / self.name).open("xb") as file:
            file.write(b64decode(self.content_base64, validate=True))


class Import(Input):
    collection: str
    files: list[Upload] = Field(min_length=1, max_length=128)

    @field_validator("files")
    @classmethod
    def unique_names(cls, files: list[Upload]):
        if len({file.name for file in files}) != len(files):
            raise ValueError
        return files


class Retry(Input):
    document_id: str | None = None
    file: Upload | None = None


class Publish(Input):
    confirmation: str


class Submitted(BaseModel):
    job_id: str


class Job(Submitted):
    _cancelled: Event = PrivateAttr(default_factory=Event)

    def cancel(self):
        self._cancelled.set()

    @property
    def cancellation(self):
        return self._cancelled

    evaluated: int = 0
    evaluation_id: str | None = None
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    active_generation: str | None = None
    progress: IngestProgress | None = None
    ingestion: IngestJob | None = None
    error_code: str | None = None


class Jobs:
    def __init__(self, config: Config, registry: Registry, workspace: Workspace):
        self.uploads = Path(config.workspace) / "uploads"
        self.config = config
        self.registry = registry
        self.workspace = workspace
        self.slots = BoundedSemaphore(16)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.reports: dict[str, tuple[str, Report]] = {}
        self.records: dict[str, Job] = {}

    def allowed(self):
        live = current_policy(PROFILE, self.config).retrieval.allowed_collections
        original = self.config.retrieval.allowed_collections
        return (
            live
            if original is None
            else [key for key in original if live is None or key in live]
        )

    def authorize(self, collection: str):
        allowed = self.allowed()
        if allowed is not None and collection not in allowed:
            raise PermissionError

    def close(self):
        self.worker.shutdown()

    def get(self, id: str):
        if id not in self.records:
            raise HTTPException(404, "JOB_NOT_FOUND")
        job = self.records[id]
        if job.ingestion:
            self.authorize(job.ingestion.collection_id)
        return job

    def draft(self, id: str):
        job = self.get(id)
        if not job.ingestion or job.status not in ("failed", "cancelled"):
            raise JobError
        return job.ingestion

    def preview(self, id: str):
        draft = self.draft(id)
        return self.registry.ingestion(self.workspace).preview(draft.run_id)

    def submit(self, batch: Import | Retry | Publish, id: str = ""):
        draft = None if isinstance(batch, Import) else self.draft(id)
        collection = (
            batch.collection
            if isinstance(batch, Import)
            else self.draft(id).collection_id
        )
        self.authorize(collection)
        if (
            isinstance(batch, Publish)
            and batch.confirmation != self.preview(id).confirmation
        ):
            raise JobError

        def ingest(job: Job):
            manifest = self.workspace.manifest

            def observe(event: TraceEvent):
                if event.ingest:
                    job.progress = event.ingest

            service = self.registry.ingestion(
                self.workspace,
                (observe,),
                source_identity=self.uploads,
                cancellation=job.cancellation,
            )
            if isinstance(batch, Import):
                directory = self.uploads / job.job_id
                directory.mkdir(parents=True, mode=0o700)
                for file in batch.files:
                    file.save(directory)
                report = service.run(directory, batch.collection)
                result = manifest.job(report.run_id)
            else:
                assert draft
                run_id = draft.run_id
                directory = manifest.job_source(run_id)
                if manifest.job(run_id) != draft:
                    raise JobError
                if isinstance(batch, Publish):
                    result = service.publish(run_id, batch.confirmation)
                else:
                    if batch.file:
                        if not any(
                            d.document_id == batch.document_id
                            and d.status == "failed"
                            and d.source_key == batch.file.name
                            for d in draft.documents
                        ):
                            raise JobError
                        path = directory / batch.file.name
                        path.unlink()
                        batch.file.save(directory)
                    result = service.resume(run_id, retry=batch.document_id)
            job.ingestion = result
            snapshot = manifest.active_snapshot(result.collection_id)
            job.active_generation = snapshot.build.generation if snapshot else None
            job.error_code = result.error.code if result.error else None
            if result.status in ("partial", "published"):
                job.status = "succeeded"
                rmtree(directory, ignore_errors=True)
            elif result.status == "cancelled":
                job.status = "cancelled"
            else:
                job.status = "failed"

        return self.enqueue(collection, ingest)

    def enqueue(self, collection: str, operation: Callable[[Job], None]):
        self.authorize(collection)
        if not self.slots.acquire(False):
            raise HTTPException(429, "CORE_BUSY")
        job = Job(job_id=uuid4().hex)
        self.records[job.job_id] = job

        def run():
            try:
                self.authorize(collection)
                job.status = "running"
                operation(job)
            except JobCancelled:
                job.error_code = "CANCELLED"
                job.status = "cancelled"
            except JobError:
                job.error_code = "VERSION_CONFLICT"
                job.status = "failed"
            except Exception:
                job.error_code = "EXECUTION_FAILED"
                job.status = "failed"
            finally:
                self.slots.release()

        self.worker.submit(run)
        return Submitted(job_id=job.job_id)


class Management(FastAPI):
    jobs: Jobs
    credential: str
    cookie: str
