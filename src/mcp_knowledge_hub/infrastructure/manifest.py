import sqlite3

from ..contracts import DocumentVersion, ExecutionContext
from ..contracts.storage import (
    Checkpoint,
    DenseIndexRef,
    ParentConflict,
    Snapshot,
    SnapshotMember,
)
from .vectors import VectorStore, Writer


class Manifest:
    def __init__(self, db: sqlite3.Connection, writer: Writer):
        self._db = db
        self._writer = writer
        db.executescript("""
            CREATE TABLE IF NOT EXISTS collections (
                collection_id TEXT PRIMARY KEY, active TEXT
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                generation TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, parent TEXT, build TEXT NOT NULL,
                published_at TEXT
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                run_id TEXT NOT NULL, document_id TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY (run_id, document_id)
            );
            CREATE TABLE IF NOT EXISTS versions (
                version_id TEXT PRIMARY KEY, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS members (
                generation TEXT NOT NULL, document_id TEXT NOT NULL,
                version_id TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY (generation, document_id)
            );
        """)

    def active_snapshot(self, collection_id: str) -> Snapshot | None:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT build FROM collections JOIN snapshots ON active = generation
                WHERE collection_id = ?
            """,
                (collection_id,),
            ).fetchone()
            if row is None:
                return None
            build = DenseIndexRef.model_validate_json(row[0])
            return Snapshot(build=build, members=self._members(build.generation))

    def _members(self, generation: str) -> tuple[SnapshotMember, ...]:
        rows = self._db.execute(
            "SELECT data FROM members WHERE generation = ? ORDER BY document_id",
            (generation,),
        )
        return tuple(SnapshotMember.model_validate_json(row[0]) for row in rows)

    def read_version(self, version_id: str) -> DocumentVersion:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT versions.data FROM versions JOIN members USING(version_id)
                JOIN snapshots USING(generation)
                WHERE version_id = ? AND published_at IS NOT NULL
            """,
                (version_id,),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown published version")
            return DocumentVersion.model_validate_json(row[0])

    def begin(self, run_id: str, build: DenseIndexRef, parent: str | None) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "INSERT INTO snapshots(run_id, generation, parent, build) VALUES(?, ?, ?, ?)",
                (run_id, build.generation, parent, build.model_dump_json()),
            )

    def stage(
        self, generation: str, member: SnapshotMember, version: DocumentVersion
    ) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO versions VALUES (?, ?)",
                (version.id, version.model_dump_json()),
            )
            self._db.execute(
                "INSERT INTO members VALUES (?, ?, ?, ?)",
                (generation, member.document.id, version.id, member.model_dump_json()),
            )

    def publish(self, index: VectorStore, context: ExecutionContext) -> None:
        build = index.build
        with self._writer.access(), self._db:
            parent, stored = self._db.execute(
                "SELECT parent, build FROM snapshots WHERE generation = ? AND published_at IS NULL",
                (build.generation,),
            ).fetchone()
            if DenseIndexRef.model_validate_json(stored) != build:
                raise ValueError("Draft build mismatch")
            members = self._members(build.generation)
            index.validate(
                [chunk.id for member in members for chunk in member.chunk_set.chunks],
                context,
            )
            self._db.execute(
                "INSERT OR IGNORE INTO collections(collection_id) VALUES (?)",
                (build.collection_id,),
            )
            updated = self._db.execute(
                "UPDATE collections SET active = ? WHERE collection_id = ? AND active IS ?",
                (build.generation, build.collection_id, parent),
            )
            if updated.rowcount != 1:
                raise ParentConflict
            self._db.execute(
                "UPDATE snapshots SET published_at = CURRENT_TIMESTAMP WHERE generation = ?",
                (build.generation,),
            )

            index.seal()

    def checkpoint(self, run_id: str, record: Checkpoint) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?)",
                (run_id, record.document_id, record.model_dump_json()),
            )

    def checkpoints(self, run_id: str) -> tuple[Checkpoint, ...]:
        with self._writer.access():
            rows = self._db.execute(
                """
                SELECT data, published_at FROM checkpoints JOIN snapshots USING(run_id)
                WHERE run_id = ? ORDER BY document_id
            """,
                (run_id,),
            )
            return tuple(
                Checkpoint.model_validate_json(data).model_copy(
                    update={"status": "published"} if published else {}
                )
                for data, published in rows
            )

    def inherit(self, generation: str, parent: str) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                """
                INSERT OR IGNORE INTO members
                SELECT ?, document_id, version_id, data FROM members WHERE generation = ?
            """,
                (generation, parent),
            )
