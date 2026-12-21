from dataclasses import dataclass
from pathlib import PurePosixPath

from ..contracts.storage import SnapshotMember
from ..core.evidence import clip_item, excerpt
from ..infrastructure.manifest import Manifest

READ_LIMIT = 4096


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class Catalog:
    manifest: Manifest
    allowed: list[str] | None

    def collections(self):
        return [
            key
            for key in self.manifest.published_collections()
            if self.allowed is None or key in self.allowed
        ]

    def authorize(self, collection: str):
        if self.allowed is not None and collection not in self.allowed:
            raise PermissionError

    def members(self, collection: str):
        self.authorize(collection)
        snapshot = self.manifest.active_snapshot(collection)
        if snapshot is None:
            raise Unavailable
        return snapshot.members

    def document(self, document_id: str, version: str | None):
        for collection in self.collections():
            for member in self.members(collection):
                if member.document.id == document_id and version in (
                    None,
                    member.chunk_set.document_version_id,
                ):
                    return member
        raise Unavailable

    def window(self, collection: str, chunk_id: str, radius: int):
        for member in self.members(collection):
            chunks = member.chunk_set.chunks
            for index, chunk in enumerate(chunks):
                if chunk.id != chunk_id:
                    continue
                version = self.version(member)
                items = []
                for part in chunks[max(0, index - radius) : index + radius + 1]:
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
        try:
            version = self.manifest.read_version(member.chunk_set.document_version_id)
        except (KeyError, OSError, ValueError) as exc:
            raise Unavailable from exc
        if version.document_id != member.document.id:
            raise Unavailable
        return version


def filename(member: SnapshotMember) -> str:
    return PurePosixPath(member.document.source_key).name
