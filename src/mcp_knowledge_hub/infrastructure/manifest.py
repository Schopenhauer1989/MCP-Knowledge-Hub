import sqlite3
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from itertools import batched
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event

from ..contracts import (
    ContractError,
    DocumentVersion,
    EmbeddingSpace,
    EmbeddingVector,
    ExecutionContext,
)
from ..contracts.storage import (
    Checkpoint,
    DenseIndexRef,
    Generation,
    IngestJob,
    JobCancelled,
    JobError,
    ParentConflict,
    Snapshot,
    SnapshotMember,
)
from ..core.bm25 import Tokenizer
from .feedback import attached_feedback
from .sparse import SparseIndexes
from .vectors import VectorStore, Writer

_PENDING_TABLE = """CREATE TABLE IF NOT EXISTS pending_trace_cleanup (
    document_id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL
)"""
_MEMORY_RETRY = "memory-trace-cleanup.sqlite3"


def _pending(db: sqlite3.Connection) -> dict[str, str]:
    return dict(db.execute("SELECT document_id, deleted_at FROM pending_trace_cleanup"))


def _complete(db: sqlite3.Connection, pending: dict[str, str]) -> None:
    if pending:
        with db:
            db.executemany(
                "DELETE FROM pending_trace_cleanup WHERE document_id=? AND deleted_at=?",
                pending.items(),
            )


@contextmanager
def pending_trace_cleanup(
    root: Path, *, include_manifest: bool = True
) -> Iterator[dict[str, str]]:
    with ExitStack() as stack:
        pending: dict[str, str] = {}
        sources = [_MEMORY_RETRY]
        if include_manifest:
            sources.append("manifest.sqlite3")
        records = []
        for name in sources:
            path = root / name
            if not path.is_file():
                continue
            db = stack.enter_context(closing(sqlite3.connect(path)))
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='pending_trace_cleanup'"
            ).fetchone():
                rows = _pending(db)
                records.append((db, rows))
                for key, cutoff in rows.items():
                    pending[key] = max(cutoff, pending.get(key, ""))
        yield pending
        for db, rows in records:
            _complete(db, rows)


class Manifest:
    def __init__(
        self,
        db: sqlite3.Connection,
        writer: Writer,
        root: Path | None,
        *,
        inspect_only: bool = False,
        feedback_path: Path | None = None,
    ):
        self.sparse = SparseIndexes(root, writer, self._is_draft)
        self._db = db
        self._feedback_path = feedback_path
        self.interrupted = Event()
        self._running: dict[str, Event] = {}
        self._writer = writer
        self._versions: dict[str, DocumentVersion] = {}
        self._directory = None
        if root is not None:
            directory = root / "artifacts" / "versions"
            if root not in directory.resolve().parents:
                raise OSError("Version directory outside workspace")
            self._directory = directory
        if inspect_only:
            return
        db.execute(_PENDING_TABLE)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS embedding_cache (
                fingerprint TEXT PRIMARY KEY, vector TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS collections (
                collection_id TEXT PRIMARY KEY, active TEXT
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                generation TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL,
                collection_id TEXT NOT NULL, parent TEXT, published_at TEXT
            );
            CREATE TABLE IF NOT EXISTS dense_aliases (
                generation TEXT PRIMARY KEY, index_ref TEXT NOT NULL
            );
            CREATE VIEW IF NOT EXISTS generation_builds AS
                SELECT collection_id, generation, build_fingerprint, space, index_ref FROM dense_builds
                UNION ALL
                SELECT collection_id, dense_aliases.generation, build_fingerprint, space, index_ref
                FROM dense_aliases JOIN dense_builds USING(index_ref);
            CREATE TABLE IF NOT EXISTS sparse_builds (
                generation TEXT PRIMARY KEY, fingerprint TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                run_id TEXT PRIMARY KEY, source TEXT NOT NULL, plan TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'running', error TEXT
            );
            UPDATE jobs SET status = 'interrupted' WHERE status = 'running';
            CREATE VIEW IF NOT EXISTS open_drafts AS
                SELECT * FROM snapshots WHERE published_at IS NULL
                AND run_id NOT IN (SELECT run_id FROM jobs WHERE status = 'discarded');
            CREATE TABLE IF NOT EXISTS checkpoints (
                run_id TEXT NOT NULL, document_id TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY (run_id, document_id)
            );
            CREATE TABLE IF NOT EXISTS chunk_sets (
                set_id TEXT PRIMARY KEY, version_id TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS members (
                generation TEXT NOT NULL, document_id TEXT NOT NULL, set_id TEXT NOT NULL,
                PRIMARY KEY (generation, document_id)
            );
            CREATE INDEX IF NOT EXISTS members_by_document ON members(document_id);
            CREATE TABLE IF NOT EXISTS revoked_versions (
                version_id TEXT PRIMARY KEY, document_id TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS revocations_by_document ON revoked_versions(document_id);
            CREATE VIEW IF NOT EXISTS readable_members AS
                SELECT set_id, collection_id, version_id, data FROM members
                JOIN snapshots USING(generation) JOIN chunk_sets USING(set_id)
                WHERE published_at IS NOT NULL AND version_id NOT IN (SELECT version_id FROM revoked_versions);
        """)

    @contextmanager
    def executing(self, run_id: str, cancellation: Event | None = None):
        with self._writer.access():
            if run_id in self._running:
                raise JobError("Job already running")
            self._running[run_id] = cancellation or self.interrupted
        try:
            yield
        finally:
            with self._writer.access():
                del self._running[run_id]

    def begin_job(self, source: Path, job: IngestJob) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "INSERT INTO jobs(run_id, source, plan) VALUES (?, ?, ?)",
                (job.run_id, str(source.absolute()), job.model_dump_json()),
            )

    def plan_job(self, job: IngestJob) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "UPDATE jobs SET plan = ? WHERE run_id = ?",
                (job.model_dump_json(), job.run_id),
            )

    def cancel_job(self, run_id: str, *, discard: bool = False) -> IngestJob:
        with self._writer.access(), self._db:
            job = self.job(run_id)
            if discard and run_id in self._running:
                raise JobError("Cancel before discarding a running job")
            if job.status == "discarded":
                raise JobError("Draft discarded")
            if job.status in ("published", "partial"):
                raise JobError("Already published")
            self._db.execute(
                "UPDATE jobs SET status = ? WHERE run_id = ?",
                ("discarded" if discard else "cancelled", run_id),
            )
            return self.job(run_id)

    def check_cancelled(self, run_id: str) -> None:
        with self._writer.access():
            if (
                self._running.get(run_id, self.interrupted).is_set()
                or self._db.execute(
                    "SELECT 1 FROM jobs WHERE run_id = ? AND status = 'cancelled'",
                    (run_id,),
                ).fetchone()
            ):
                raise JobCancelled

    def job_source(self, run_id: str) -> Path:
        with self._writer.access():
            return Path(
                self._db.execute(
                    "SELECT source FROM jobs WHERE run_id = ?", (run_id,)
                ).fetchone()[0]
            )

    def resume_members(self, run_id: str) -> tuple[SnapshotMember, ...]:
        with self._writer.access(), self._db:
            generation, _, _ = self._draft(run_id)
            self._db.execute(
                """
                DELETE FROM members WHERE generation = ? AND document_id NOT IN (
                    SELECT document_id FROM checkpoints
                    WHERE run_id = ? AND json_extract(data,'$.status') = 'staged'
                )
                """,
                (generation, run_id),
            )
            return self._members(generation)

    def resume_job(self, run_id: str, trace_id: str) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "UPDATE jobs SET status = 'running', error = NULL, plan = json_set(plan,'$.trace_id',?) WHERE run_id = ?",
                (trace_id, run_id),
            )

    def finish_job(self, run_id: str, error: ContractError | None) -> None:
        with self._writer.access(), self._db:
            self._db.execute(
                "UPDATE jobs SET status = ?, error = ? WHERE run_id = ? AND status = 'running'",
                (
                    ("cancelled" if error.code == "CANCELLED" else "failed")
                    if error
                    else "published",
                    error.model_dump_json() if error else None,
                    run_id,
                ),
            )

    def job_ids(self) -> tuple[str, ...]:
        with self._writer.access():
            return tuple(
                row[0]
                for row in self._db.execute(
                    "SELECT run_id FROM jobs ORDER BY rowid DESC"
                )
            )

    def job(self, run_id: str) -> IngestJob:
        with self._writer.access():
            row = self._db.execute(
                "SELECT plan, status, error, published_at FROM jobs LEFT JOIN snapshots USING(run_id) WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise JobError("Unknown job")
            plan, status, error, published = row
            job = IngestJob.model_validate_json(plan)
            checkpoints = {cp.document_id: cp for cp in self.checkpoints(run_id)}
            documents = tuple(
                doc.model_copy(update=dict(cp))
                if (cp := checkpoints.get(doc.document_id))
                else doc
                for doc in job.documents
            )
            return job.model_copy(
                update={
                    "documents": documents,
                    "status": (
                        "partial"
                        if any(d.status == "failed" for d in documents)
                        else "published"
                    )
                    if published
                    else status,
                    "error": ContractError.model_validate_json(error)
                    if error and not published
                    else None,
                }
            )

    def clean_traces(
        self, root: Path, forget: Callable[[dict[str, str]], None]
    ) -> None:
        with self._writer.access():
            pending = _pending(self._db)
        with pending_trace_cleanup(root, include_manifest=False) as retries:
            for key, cutoff in pending.items():
                retries[key] = max(cutoff, retries.get(key, ""))
            if not retries:
                return
            try:
                forget(retries)
            except Exception:
                if pending and self._directory is None:
                    with closing(sqlite3.connect(root / _MEMORY_RETRY)) as db, db:
                        db.execute(_PENDING_TABLE)
                        db.executemany(
                            "INSERT OR REPLACE INTO pending_trace_cleanup VALUES (?,?)",
                            retries.items(),
                        )
                raise
        with self._writer.access():
            _complete(self._db, pending)

    def collect(self, remove_vectors: Callable[[str], None]) -> None:
        with self._writer.access():
            if self._writer.has_readers:
                return
            obsolete = self._db.execute("""
                WITH retained AS (
                    SELECT active AS generation FROM collections WHERE active IS NOT NULL
                    UNION
                    SELECT generation FROM open_drafts JOIN jobs USING(run_id)
                )
                SELECT collection_id, generation, index_ref FROM snapshots
                JOIN generation_builds USING(collection_id, generation)
                WHERE generation NOT IN (SELECT generation FROM retained)
                AND generation NOT IN (
                    SELECT parent FROM snapshots JOIN retained USING(generation)
                    WHERE parent IS NOT NULL
                )
            """).fetchall()
            for collection, generation, ref in obsolete:
                with self._db:
                    self.sparse.remove(collection, generation)
                    self._db.execute(
                        "DELETE FROM sparse_builds WHERE generation = ?", (generation,)
                    )
                    self._db.execute(
                        "DELETE FROM members WHERE generation = ?", (generation,)
                    )
                    self._remove_versions()
                    self._release_dense(generation, ref, remove_vectors)
                    abandoned = self._db.execute(
                        """
                        DELETE FROM snapshots WHERE generation = ? AND published_at IS NULL
                        AND run_id NOT IN (SELECT run_id FROM jobs) RETURNING run_id
                        """,
                        (generation,),
                    ).fetchone()
                    if abandoned:
                        self._db.execute(
                            "DELETE FROM checkpoints WHERE run_id = ?", abandoned
                        )

    def _release_dense(
        self, generation: str, ref: str, remove_vectors: Callable[[str], None]
    ) -> None:
        if self._db.execute(
            "DELETE FROM dense_aliases WHERE generation = ?", (generation,)
        ).rowcount:
            return
        alias = self._db.execute(
            "SELECT generation FROM dense_aliases WHERE index_ref = ? LIMIT 1", (ref,)
        ).fetchone()
        if alias:
            self._db.execute("DELETE FROM dense_aliases WHERE generation = ?", alias)
            self._db.execute(
                "UPDATE dense_builds SET generation = ? WHERE index_ref = ?",
                (*alias, ref),
            )
        else:
            remove_vectors(ref)
            self._db.execute("DELETE FROM dense_builds WHERE index_ref = ?", (ref,))

    def _remove_versions(self) -> None:
        released = self._db.execute(
            "DELETE FROM chunk_sets WHERE set_id NOT IN (SELECT set_id FROM members) RETURNING version_id"
        ).fetchall()
        for (version_id,) in released:
            if self._db.execute(
                "SELECT 1 FROM chunk_sets WHERE version_id = ?", (version_id,)
            ).fetchone():
                continue
            if self._directory is None:
                self._versions.pop(version_id, None)
            else:
                self._version_path(version_id).unlink(missing_ok=True)

    def shares_dense(self, generation: str) -> bool:
        with self._writer.access():
            return (
                self._db.execute(
                    "SELECT 1 FROM dense_aliases WHERE generation = ?", (generation,)
                ).fetchone()
                is not None
            )

    def reuse_dense(self, run_id: str, generation: str, parent: DenseIndexRef) -> None:
        with self._writer.access(), self._db:
            if self.build(parent.collection_id, parent.generation) != (parent, True):
                raise ValueError("Expected published parent")
            self._db.execute(
                "INSERT INTO snapshots(run_id, generation, collection_id, parent) VALUES (?, ?, ?, ?)",
                (run_id, generation, parent.collection_id, parent.generation),
            )
            self._db.execute(
                "INSERT INTO dense_aliases VALUES (?, ?)",
                (generation, parent.index_ref),
            )

    def cached_vectors(self, keys: set[str]) -> dict[str, EmbeddingVector]:
        hits: dict[str, EmbeddingVector] = {}
        with self._writer.access():
            for batch in batched(keys, 512, strict=False):
                placeholders = ", ".join("?" for _ in batch)
                rows = self._db.execute(
                    f"SELECT fingerprint, vector FROM embedding_cache WHERE fingerprint IN ({placeholders})",
                    batch,
                )
                hits.update(
                    (key, EmbeddingVector.model_validate_json(data))
                    for key, data in rows
                )
        return hits

    def cache_vectors(self, vectors: dict[str, EmbeddingVector]) -> None:
        with self._writer.access(), self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO embedding_cache VALUES (?, ?)",
                ((key, vector.model_dump_json()) for key, vector in vectors.items()),
            )

    def _is_draft(self, collection_id: str, generation: str) -> bool:
        return (
            self._db.execute(
                "SELECT 1 FROM open_drafts WHERE collection_id = ? AND generation = ?",
                (collection_id, generation),
            ).fetchone()
            is not None
        )

    def drafts(self) -> tuple[Generation, ...]:
        with self._writer.access():
            rows = self._db.execute(
                "SELECT collection_id, generation, run_id, parent FROM open_drafts ORDER BY run_id"
            )
            return tuple(
                Generation(
                    build=self._build(collection, generation, run_id)[0],
                    run_id=run_id,
                    parent=parent,
                    members=self._members(generation),
                )
                for collection, generation, run_id, parent in rows
            )

    def build(self, collection_id: str, generation: str) -> tuple[DenseIndexRef, bool]:
        return self._build(collection_id, generation, None)

    def _build(
        self, collection_id: str, generation: str, run_id: str | None
    ) -> tuple[DenseIndexRef, bool]:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT build_fingerprint, space, index_ref, published_at FROM generation_builds
                LEFT JOIN snapshots USING(collection_id, generation)
                WHERE collection_id = ? AND generation = ?
                    AND (run_id IS NULL OR published_at IS NOT NULL OR run_id = ?)
            """,
                (collection_id, generation, run_id),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown index generation")
            fingerprint, space, ref, published = row
            return DenseIndexRef(
                collection_id=collection_id,
                generation=generation,
                build_fingerprint=fingerprint,
                space=EmbeddingSpace.model_validate_json(space),
                index_ref=ref,
            ), published is not None

    def published_collections(self) -> tuple[str, ...]:
        with self._writer.access():
            rows = self._db.execute(
                "SELECT collection_id FROM collections WHERE active IS NOT NULL ORDER BY collection_id"
            )
            return tuple(row[0] for row in rows)

    def active_snapshot(self, collection_id: str) -> Snapshot | None:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT active, parent, run_id, published_at, fingerprint FROM collections
                JOIN snapshots ON active = snapshots.generation
                LEFT JOIN sparse_builds USING(generation)
                WHERE collections.collection_id = ?
            """,
                (collection_id,),
            ).fetchone()
            if row is None:
                return None
            generation, parent, run_id, published_at, fingerprint = row
            build, _ = self.build(collection_id, generation)
            return Snapshot(
                build=build,
                sparse_fingerprint=fingerprint,
                parent=parent,
                run_id=run_id,
                published_at=published_at,
                members=self._members(generation),
            )

    def _members(self, generation: str) -> tuple[SnapshotMember, ...]:
        rows = self._db.execute(
            "SELECT data FROM members JOIN chunk_sets USING(set_id) WHERE generation = ? ORDER BY document_id",
            (generation,),
        )
        return tuple(SnapshotMember.model_validate_json(row[0]) for row in rows)

    def _version_path(self, version_id: str) -> Path:
        assert self._directory is not None
        path = self._directory / (sha256(version_id.encode()).hexdigest() + ".json")
        if path.is_symlink():
            raise ValueError("Unexpected version link")
        return path

    def _store_version(self, version: DocumentVersion) -> None:
        if self._directory is None:
            self._versions.setdefault(version.id, version)
            return
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._version_path(version.id)
        if not path.exists():
            with NamedTemporaryFile(
                dir=self._directory, delete_on_close=False
            ) as stream:
                stream.write(version.model_dump_json().encode())
                stream.close()
                Path(stream.name).replace(path)
        if self._version(version.id) != version:
            raise ValueError("Version mismatch")

    def _version(self, version_id: str) -> DocumentVersion:
        if self._directory is None:
            return self._versions[version_id]
        path = self._version_path(version_id)
        version = DocumentVersion.model_validate_json(path.read_bytes())
        if version.id != version_id:
            raise ValueError("Version mismatch")
        return version

    def any_revoked(self, versions: set[str]) -> bool:
        with self._writer.access():
            return any(
                self._db.execute(
                    "SELECT 1 FROM revoked_versions WHERE version_id = ?", (version,)
                ).fetchone()
                for version in versions
            )

    def revocation_count(self, document_id: str) -> int:
        with self._writer.access():
            return self._db.execute(
                "SELECT COUNT(*) FROM revoked_versions WHERE document_id = ?",
                (document_id,),
            ).fetchone()[0]

    def published_members(self, generation: str):
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT collection_id FROM snapshots
                JOIN generation_builds USING(collection_id, generation)
                WHERE generation = ? AND published_at IS NOT NULL
                """,
                (generation,),
            ).fetchone()
            if row is None:
                return None
            rows = self._db.execute(
                """
                SELECT data FROM members JOIN chunk_sets USING(set_id)
                WHERE generation = ? AND set_id IN (SELECT set_id FROM readable_members)
                ORDER BY document_id
                """,
                (generation,),
            )
            return row[0], tuple(
                SnapshotMember.model_validate_json(data) for (data,) in rows
            )

    def published_member(self, set_id: str) -> SnapshotMember:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT data, collection_id FROM readable_members
                WHERE set_id = ?
            """,
                (set_id,),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown published chunk set")
            member = SnapshotMember.model_validate_json(row[0])
            if member.document.collection_id != row[1] or member.chunk_set.id != set_id:
                raise ValueError("Published member mismatch")
            return member

    def read_version(self, version_id: str) -> DocumentVersion:
        with self._writer.access():
            row = self._db.execute(
                """
                SELECT 1 FROM readable_members
                WHERE version_id = ?
            """,
                (version_id,),
            ).fetchone()
            if row is None:
                raise KeyError("Unknown published version")
            return self._version(version_id)

    def draft_build(self, run_id: str) -> DenseIndexRef:
        with self._writer.access():
            generation, _, collection = self._draft(run_id)
            return self._build(collection, generation, run_id)[0]

    def _draft(self, run_id: str) -> tuple[str, str | None, str]:
        row = self._db.execute(
            "SELECT generation, parent, collection_id FROM open_drafts WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Expected an unpublished draft")
        return row

    def _add_member(self, generation: str, member: SnapshotMember) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO chunk_sets VALUES (?, ?, ?)",
            (
                member.chunk_set.id,
                member.chunk_set.document_version_id,
                member.model_dump_json(),
            ),
        )
        self._db.execute(
            "INSERT INTO members VALUES (?, ?, ?)",
            (generation, member.document.id, member.chunk_set.id),
        )

    def stage(
        self,
        run_id: str,
        member: SnapshotMember,
        version: DocumentVersion,
        checkpoint: Checkpoint,
    ) -> None:
        with self._writer.access(), self._db:
            generation, _, _ = self._draft(run_id)
            if (
                member.chunk_set.document_version_id != version.id
                or member.document.id != version.document_id
                or checkpoint.document_id != version.document_id
                or checkpoint.version_id != version.id
            ):
                raise ValueError("Unrelated version")
            self._store_version(version)
            self._add_member(generation, member)
            self._checkpoint(run_id, checkpoint.model_copy(update={"status": "staged"}))

    def prepare_sparse(
        self,
        run_id: str,
        tokenizer: Tokenizer,
        previous: Snapshot | None,
    ) -> int:
        with self._writer.access():
            generation, parent, collection_id = self._draft(run_id)
            if parent != (previous.build.generation if previous else None):
                raise ParentConflict
            chunks = [c for m in self._members(generation) for c in m.chunk_set.chunks]
            return self.sparse.stage(
                collection_id, generation, chunks, tokenizer, previous
            )

    def publish(
        self,
        index: VectorStore,
        context: ExecutionContext,
        tokenizer: Tokenizer | None = None,
        *,
        removed: frozenset[str] = frozenset(),
        approved_failures: frozenset[str] = frozenset(),
        rebuilt: tuple[SnapshotMember, ...] = (),
    ) -> None:
        build = index.build
        with (
            self._writer.access(),
            attached_feedback(
                self._db, self._feedback_path if removed else None
            ) as feedback,
            self._db,
        ):
            if context.run_id is None:
                raise ValueError("Missing run")
            self.check_cancelled(context.run_id)
            generation, parent, _ = self._draft(context.run_id)
            stored = self._db.execute(
                """
                SELECT index_ref, build_fingerprint, space FROM snapshots
                JOIN generation_builds USING(collection_id, generation)
                WHERE generation = ? AND collection_id = ?
            """,
                (generation, build.collection_id),
            ).fetchone()
            if generation != build.generation or stored != (
                build.index_ref,
                build.build_fingerprint,
                build.space.model_dump_json(),
            ):
                raise ValueError("Draft build mismatch")
            checkpoints = self.checkpoints(context.run_id)
            staged = {
                cp.document_id: cp.version_id
                for cp in checkpoints
                if cp.status == "staged"
            }
            failed = {cp.document_id for cp in checkpoints if cp.status == "failed"}
            if (
                (not staged and not removed)
                or (removed and approved_failures)
                or failed != approved_failures
                or len(checkpoints) != len(staged) + len(failed)
            ):
                raise ValueError("Incomplete draft")
            members = self._members(generation)
            previous = (
                {m.document.id: m for m in self._members(parent)} if parent else {}
            )
            if not removed <= previous.keys() or removed & staged.keys():
                raise ValueError("Unexpected sync removals")
            retained = {
                key: value
                for key, value in previous.items()
                if key not in staged and key not in removed
            }
            for replacement in rebuilt:
                prior = retained[replacement.document.id]
                if (
                    prior.document != replacement.document
                    or prior.chunk_set.document_version_id
                    != replacement.chunk_set.document_version_id
                ):
                    raise ValueError("Cannot replace retained source")
                retained[replacement.document.id] = replacement
            if retained != {
                m.document.id: m for m in members if m.document.id not in staged
            } or staged != {
                m.document.id: m.chunk_set.document_version_id
                for m in members
                if m.document.id in staged
            }:
                raise ValueError("Draft manifest mismatch")
            if approved_failures:
                expected = {
                    d.document_id
                    for d in self.job(context.run_id).documents
                    if not d.reason
                }
                if expected != staged.keys() | failed:
                    raise ValueError("Partial manifest mismatch")
            ids: list[str] = []
            for member in members:
                version = self._version(member.chunk_set.document_version_id)
                for chunk in member.chunk_set.chunks:
                    chunk.verify_source(version)
                    ids.append(chunk.id)
            index.validate(ids, context, allow_empty=bool(removed))
            if tokenizer is not None:
                self.sparse.validate(build.collection_id, generation, tokenizer, ids)
                self._db.execute(
                    "INSERT INTO sparse_builds VALUES (?, ?)",
                    (generation, tokenizer.fingerprint),
                )
            self._db.execute(
                "INSERT OR IGNORE INTO collections(collection_id) VALUES (?)",
                (build.collection_id,),
            )
            updated = self._db.execute(
                "UPDATE collections SET active = ? WHERE collection_id = ? AND active IS ?",
                (generation, build.collection_id, parent),
            )
            if updated.rowcount != 1:
                raise ParentConflict
            self._db.execute(
                "UPDATE snapshots SET published_at = CURRENT_TIMESTAMP WHERE generation = ?",
                (generation,),
            )
            self._db.executemany(
                """
                INSERT OR IGNORE INTO revoked_versions
                SELECT version_id, document_id FROM members JOIN snapshots USING(generation)
                JOIN chunk_sets USING(set_id)
                WHERE document_id = ? AND published_at IS NOT NULL
                """,
                ((document_id,) for document_id in removed),
            )
            if feedback:
                feedback.forget_documents({key: previous[key] for key in removed})
            if removed:
                deleted_at = datetime.now(UTC).isoformat(timespec="microseconds")
                self._db.executemany(
                    "INSERT OR REPLACE INTO pending_trace_cleanup VALUES (?,?)",
                    ((doc, deleted_at) for doc in removed),
                )
            index.seal()

    def _checkpoint(self, run_id: str, record: Checkpoint) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?)",
            (run_id, record.document_id, record.model_dump_json()),
        )

    def checkpoint(self, run_id: str, record: Checkpoint) -> None:
        with self._writer.access(), self._db:
            self._draft(run_id)
            self._checkpoint(run_id, record)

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
                cp.model_copy(update={"status": "published"})
                if published and cp.status == "staged"
                else cp
                for data, published in rows
                for cp in (Checkpoint.model_validate_json(data),)
            )

    def inherit(
        self,
        run_id: str,
        removed: frozenset[str] = frozenset(),
        rebuilt: tuple[SnapshotMember, ...] = (),
    ) -> None:
        with self._writer.access(), self._db:
            generation, parent, _ = self._draft(run_id)
            for member in rebuilt:
                self._add_member(generation, member)
            self._db.execute(
                """
                INSERT OR IGNORE INTO members
                SELECT ?, document_id, set_id FROM members WHERE generation = ?
            """,
                (generation, parent),
            )
            self._db.executemany(
                "DELETE FROM members WHERE generation = ? AND document_id = ?",
                ((generation, document_id) for document_id in removed),
            )
