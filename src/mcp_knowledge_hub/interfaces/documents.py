from contextlib import contextmanager
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..application.catalog import (
    Catalog,
    SearchSnapshot,
    SearchUnavailable,
    Unavailable,
)
from ..application.retrieval import read_evidence
from ..contracts.documents import Chunk
from ..contracts.execution import ContractError
from ..contracts.query import ContextItem
from ..contracts.storage import JobError, SnapshotMember
from ..observability.events import read_trace
from .jobs import Management
from .mcp import Input, Read, summary


class Generation(BaseModel):
    generation: str


class Collection(Generation):
    collection: str


class DocumentSummary(Collection):
    document_id: str
    document_version_id: str
    title: str
    source_key: str
    source_id: str
    chunks: int


class SearchDocuments(BaseModel):
    trace_id: str
    snapshot_id: str
    collection: str
    status: str
    documents: list[DocumentSummary]


class DocumentDetail(BaseModel):
    document: DocumentSummary
    text: str
    chunks: tuple[Chunk, ...]


class Selection(Input):
    ranges: list[Read] = Field(min_length=1)


class SelectedRange(Read):
    text: str


class SelectedEvidence(BaseModel):
    ranges: list[SelectedRange]


class Delete(Input):
    confirm: Literal[True]
    document_version_id: str
    generation: str


def describe(member: SnapshotMember, generation: str):
    return DocumentSummary(
        **summary(member),
        source_key=member.document.source_key,
        source_id=member.document.source_id,
        chunks=len(member.chunk_set.chunks),
        generation=generation,
    )


def inventory(snapshot: SearchSnapshot):
    return SearchDocuments(
        trace_id=snapshot.trace.trace_id,
        snapshot_id=snapshot.generation,
        collection=snapshot.collection,
        status=snapshot.trace.status,
        documents=[describe(m, snapshot.generation) for m in snapshot.members],
    )


def historical_document(
    catalog: Catalog,
    snapshot: SearchSnapshot,
    document_id: str,
    document_version_id: str,
):
    member = snapshot.member(document_id, document_version_id)
    return DocumentDetail(
        document=describe(member, snapshot.generation),
        text=catalog.version(member).normalized_text,
        chunks=member.chunk_set.chunks,
    )


def select(catalog: Catalog, snapshot: SearchSnapshot, request: Selection):
    texts: dict[str, str] = {}
    ranges = []
    for span in request.ranges:
        member = snapshot.member(span.document_id, span.document_version_id)
        if span.document_id not in texts:
            texts[span.document_id] = catalog.version(member).normalized_text
        ranges.append(
            SelectedRange(**span.model_dump(), text=span.read(texts[span.document_id]))
        )
    return SelectedEvidence(ranges=ranges)


def routes(app: Management):

    @contextmanager
    def search_scope(id: str):
        with app.jobs.workspace.lease():
            catalog = app.jobs.catalog()
            trace = read_trace(app.jobs.config.workspace, id)
            try:
                snapshot = catalog.search_snapshot(trace)
            except SearchUnavailable:
                raise HTTPException(404, "SEARCH_SNAPSHOT_UNAVAILABLE") from None
            yield catalog, snapshot
            catalog.verify_delivery(snapshot.members, app.jobs.authorized)

    @app.get("/api/v1/traces/{id}/documents")
    def search_documents(id: str) -> SearchDocuments:
        with search_scope(id) as (_, snapshot):
            return inventory(snapshot)

    @app.get("/api/v1/traces/{id}/documents/{document_id}")
    def search_document(
        id: str, document_id: str, document_version_id: str
    ) -> DocumentDetail:
        with search_scope(id) as (catalog, snapshot):
            return historical_document(
                catalog, snapshot, document_id, document_version_id
            )

    @app.post("/api/v1/traces/{id}/selection")
    def search_selection(id: str, request: Selection) -> SelectedEvidence:
        with search_scope(id) as (catalog, snapshot):
            try:
                return select(catalog, snapshot, request)
            except ValueError:
                raise HTTPException(422, "INVALID_ARGUMENT") from None

    @app.get("/api/v1/collections")
    def collections() -> list[Collection]:
        return [
            Collection(collection=s.build.collection_id, generation=s.build.generation)
            for s in app.jobs.catalog().snapshots()
        ]

    @app.get("/api/v1/documents")
    def documents(collection: str | None = None) -> list[DocumentSummary]:
        catalog = app.jobs.catalog()
        rows = [
            (m, s.build.generation)
            for s in catalog.snapshots(collection)
            for m in s.members
        ]
        result = [describe(member, generation) for member, generation in rows]
        catalog.verify_delivery([member for member, _ in rows], app.jobs.authorized)
        return result

    @app.get("/api/v1/documents/{id}")
    def document(id: str, document_version_id: str) -> DocumentDetail:
        with app.jobs.workspace.lease():
            catalog = app.jobs.catalog()
            member, version, generation = catalog.document(id, document_version_id)
            result = DocumentDetail(
                document=describe(member, generation),
                text=version.normalized_text,
                chunks=member.chunk_set.chunks,
            )
            catalog.verify_delivery([member], app.jobs.authorized)
            return result

    @app.get("/api/v1/evidence/{id}")
    def evidence(id: str) -> ContextItem:
        item = read_evidence(app.jobs.workspace, id, app.jobs.allowed())
        if isinstance(item, ContractError):
            if item.code == "ACCESS_DENIED":
                raise PermissionError
            raise Unavailable
        app.jobs.authorize(item.collection_id)
        if item.evidence_id != id or app.jobs.workspace.manifest.any_revoked(
            {item.document_version_id}
        ):
            raise Unavailable
        return item

    @app.get("/api/v1/chunks/{id}")
    def chunk(id: str, document_version_id: str) -> Chunk:
        with app.jobs.workspace.lease():
            catalog = app.jobs.catalog()
            member, part = catalog.chunk(id, document_version_id)
            catalog.verify_delivery([member], app.jobs.authorized)
            return part

    @app.delete("/api/v1/documents/{id}")
    def delete(id: str, request: Delete) -> Generation:
        def publish():
            for snapshot in app.jobs.catalog().snapshots():
                if any(m.document.id == id for m in snapshot.members):
                    result = app.jobs.registry.ingestion(app.jobs.workspace).delete(
                        snapshot.build.collection_id,
                        id,
                        request.document_version_id,
                        request.generation,
                    )
                    if result.error:
                        raise HTTPException(500, result.error.code)
                    return Generation(generation=result.generation)
            raise JobError

        return app.jobs.scheduler.submit(publish).result()
