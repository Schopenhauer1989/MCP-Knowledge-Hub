from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel

from ..application.catalog import Unavailable
from ..application.retrieval import read_evidence
from ..contracts.documents import Chunk
from ..contracts.execution import ContractError
from ..contracts.query import ContextItem
from ..contracts.storage import JobError, SnapshotMember
from .jobs import Management
from .mcp import Input, summary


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


class DocumentDetail(BaseModel):
    document: DocumentSummary
    text: str
    chunks: tuple[Chunk, ...]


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


def routes(app: Management):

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
