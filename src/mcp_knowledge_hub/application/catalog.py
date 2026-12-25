from collections.abc import Callable, Sequence
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from threading import Event

from ..contracts.documents import Read
from ..contracts.execution import Trace
from ..contracts.storage import SnapshotMember
from ..core.evidence import EvidenceId, clip_item, excerpt
from ..infrastructure.manifest import Manifest

READ_LIMIT = 4096


class Unavailable(Exception):
    pass


class SearchUnavailable(Unavailable):
    pass


@dataclass(frozen=True)
class PublishedSnapshot:
    collection: str
    generation: str
    members: tuple[SnapshotMember, ...]

    def member(self, document_id: str, version: str) -> SnapshotMember:
        for member in self.members:
            if (
                member.document.id == document_id
                and member.chunk_set.document_version_id == version
            ):
                return member
        raise Unavailable


@dataclass(frozen=True)
class SearchSnapshot(PublishedSnapshot):
    trace: Trace


@dataclass(frozen=True)
class Catalog:
    manifest: Manifest
    allowed: list[str] | None
    cancellation: Event

    def check_cancelled(self):
        if self.cancellation.is_set():
            raise CancelledError

    def collections(self):
        self.check_cancelled()
        return [
            key
            for key in self.manifest.published_collections()
            if self.allowed is None or key in self.allowed
        ]

    def authorize(self, collection: str):
        self.check_cancelled()
        if self.allowed is not None and collection not in self.allowed:
            raise PermissionError

    def members(self, collection: str):
        self.authorize(collection)
        snapshot = self.manifest.active_snapshot(collection)
        if snapshot is None:
            raise Unavailable
        return snapshot.members

    @contextmanager
    def search_snapshot(self, trace: Trace, authorized: Callable[[str], bool]):
        if not trace.events or trace.status not in ("success", "degraded"):
            raise SearchUnavailable
        root = trace.events[0]
        generation = root.snapshot_id
        if (
            root.stage != "root"
            or root.pipeline_trace_id != trace.trace_id
            or trace.run_id is not None
            or not generation
            or any(
                event.snapshot_id != generation or event.answer is not None
                for event in trace.events
            )
            or not any(event.context is not None for event in trace.events)
        ):
            raise SearchUnavailable
        published = self.manifest.published_members(generation)
        if published is None:
            raise SearchUnavailable
        collection, members = published
        self.authorize(collection)
        if any(member.document.collection_id != collection for member in members):
            raise SearchUnavailable
        yield SearchSnapshot(collection, generation, members, trace)
        if not members and not authorized(collection):
            raise PermissionError
        self.verify_delivery(members, authorized)

    def selected_texts(self, snapshot: PublishedSnapshot, ranges: Sequence[Read]):
        texts: dict[str, str] = {}
        for span in ranges:
            member = snapshot.member(span.document_id, span.document_version_id)
            if span.document_id not in texts:
                texts[span.document_id] = self.version(member).normalized_text
            span.check_bounds(texts[span.document_id])
        return texts

    def source(self, evidence_id: str):
        self.check_cancelled()
        member = self.manifest.published_member(EvidenceId.parse(evidence_id).set_id)
        self.authorize(member.document.collection_id)
        return member

    def snapshots(self, collection: str | None = None):
        for name in self.collections():
            if collection is None or collection == name:
                snapshot = self.manifest.active_snapshot(name)
                if snapshot:
                    yield snapshot

    def verify_delivery(
        self, members: Sequence[SnapshotMember], authorized: Callable[[str], bool]
    ):
        self.check_cancelled()
        if not all(
            authorized(name)
            for name in {member.document.collection_id for member in members}
        ):
            raise PermissionError
        if self.manifest.any_revoked(
            {member.chunk_set.document_version_id for member in members}
        ):
            raise Unavailable

    def chunk(self, chunk_id: str, version: str):
        for snapshot in self.snapshots():
            for member in snapshot.members:
                if member.chunk_set.document_version_id == version:
                    for part in member.chunk_set.chunks:
                        if part.id == chunk_id:
                            return member, part
        raise Unavailable

    def document(self, document_id: str, version: str | None):
        for snapshot in self.snapshots():
            for member in snapshot.members:
                self.check_cancelled()
                if member.document.id == document_id and version in (
                    None,
                    member.chunk_set.document_version_id,
                ):
                    return member, self.version(member), snapshot.build.generation
        raise Unavailable

    def window(self, collection: str, chunk_id: str, radius: int):
        for member in self.members(collection):
            chunks = member.chunk_set.chunks
            for index, chunk in enumerate(chunks):
                self.check_cancelled()
                if chunk.id != chunk_id:
                    continue
                version = self.version(member)
                items = []
                for part in chunks[max(0, index - radius) : index + radius + 1]:
                    self.check_cancelled()
                    item = excerpt(member, (part,))
                    try:
                        item.verify_source(version)
                    except ValueError as exc:
                        raise Unavailable from exc
                    items.append(
                        clip_item(item, READ_LIMIT)
                        if len(item.text) > READ_LIMIT
                        else item
                    )
                return member, items
        raise Unavailable

    def version(self, member: SnapshotMember):
        self.authorize(member.document.collection_id)
        try:
            version = self.manifest.read_version(member.chunk_set.document_version_id)
        except (KeyError, OSError, ValueError) as exc:
            raise Unavailable from exc
        if version.document_id != member.document.id:
            raise Unavailable
        return version


def filename(member: SnapshotMember) -> str:
    return PurePosixPath(member.document.source_key).name
