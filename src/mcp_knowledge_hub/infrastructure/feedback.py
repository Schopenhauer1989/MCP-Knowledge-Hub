import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from ..contracts.candidates import CandidateDraft, FeedbackSource, ReviewCandidate
from ..contracts.feedback import Feedback
from ..contracts.questions import QuestionReport
from ..core.candidates import contributions, rebuild


@contextmanager
def attached_feedback(db: sqlite3.Connection, path: Path | None):
    if path is None or not path.exists():
        yield None
        return
    if path.is_symlink():
        raise PermissionError
    db.execute("ATTACH DATABASE ? AS consent", (str(path),))
    try:
        yield FeedbackStore(db, attached=True)
    finally:
        db.execute("DETACH DATABASE consent")


class FeedbackStore:
    def __init__(self, db: sqlite3.Connection, *, attached: bool = False):
        self.db = db
        schema = "consent" if attached else "main"
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.feedback (
                feedback_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, data TEXT NOT NULL
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.candidates (
                candidate_id TEXT PRIMARY KEY, data TEXT NOT NULL
            )
        """)

        self.db.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.consent_epochs (
                feedback_id TEXT PRIMARY KEY, epoch TEXT, irrelevant_document TEXT
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.deleted_candidates (
                candidate_id TEXT PRIMARY KEY, collection TEXT NOT NULL
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.question_jobs (
                job_id TEXT PRIMARY KEY, digest TEXT NOT NULL, report TEXT NOT NULL
            )
        """)

    def export_key(self, *, create: bool = False) -> bytes | None:
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS personal_export_key (key BLOB NOT NULL)"
        )
        row = self.db.execute("SELECT key FROM personal_export_key").fetchone()
        if row:
            return row[0]
        if create:
            key = secrets.token_bytes(32)
            self.db.execute("INSERT INTO personal_export_key VALUES (?)", (key,))
            return key
        return None

    def deleted_candidates(self, collection: str):
        rows = self.db.execute(
            "SELECT candidate_id FROM deleted_candidates WHERE collection = ?",
            (collection,),
        )
        return [key for (key,) in rows]

    def forget_documents(self, removed: frozenset[str]):
        blocked = {
            record.feedback_id
            for record in self.records()
            if any(span.document_id in removed for span in record.ranges)
        }
        blocked.update(
            key
            for key, document in self.db.execute(
                "SELECT feedback_id, irrelevant_document FROM consent_epochs"
            )
            if document in removed
        )

        def affected(part: CandidateDraft):
            return any(span.document_id in removed for span in part.ranges) or any(
                source.feedback_id in blocked
                if isinstance(source, FeedbackSource)
                else not removed.isdisjoint(source.document_ids)
                for source in part.sources
            )

        for item in self.candidates():
            parts = contributions(item)
            blocked_ids = {
                key
                for edit in item.joint_edits
                if affected(edit)
                for key in edit.member_ids
            }
            kept = [
                part
                for part in parts
                if part.candidate_id not in blocked_ids and not affected(part)
            ]
            if len(kept) == len(parts) and not affected(item):
                continue
            replacement = rebuild(item, kept)
            self.revoke(item, replacement)
            if replacement is None and item.status == "approved":
                self.db.execute(
                    "INSERT INTO deleted_candidates VALUES (?, ?)",
                    (item.candidate_id, item.collection),
                )
        self.db.executemany(
            "INSERT OR REPLACE INTO consent_epochs(feedback_id, epoch) VALUES (?, NULL)",
            ((key,) for key in blocked),
        )

    def consent_epoch(self, feedback_id: str):
        row = self.db.execute(
            "SELECT epoch FROM consent_epochs WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        return row[0] if row else ""

    def revoke(self, item: ReviewCandidate, replacement: ReviewCandidate | None):
        self.db.executemany(
            """
            INSERT INTO consent_epochs(feedback_id, epoch) VALUES (?, ?)
            ON CONFLICT(feedback_id) DO UPDATE SET epoch = excluded.epoch
            """,
            (
                (source.feedback_id, uuid4().hex)
                for source in item.sources
                if isinstance(source, FeedbackSource)
                and (not replacement or source not in replacement.sources)
            ),
        )
        if replacement:
            self.update_candidate(replacement)
        else:
            self.delete_candidate(item.candidate_id)

    def records(self, trace_id: str | None = None):
        rows = self.db.execute(
            "SELECT data FROM feedback WHERE ? IS NULL OR trace_id = ? ORDER BY rowid",
            (trace_id, trace_id),
        )
        return [Feedback.model_validate_json(data) for (data,) in rows]

    def add(self, record: Feedback, irrelevant_document: str | None = None):
        self.db.execute(
            "INSERT INTO feedback VALUES (?, ?, ?)",
            (record.feedback_id, record.trace_id, record.model_dump_json()),
        )

        if irrelevant_document:
            self.db.execute(
                "INSERT INTO consent_epochs VALUES (?, '', ?)",
                (record.feedback_id, irrelevant_document),
            )

    def get(self, feedback_id: str):
        row = self.db.execute(
            "SELECT data FROM feedback WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        return Feedback.model_validate_json(row[0]) if row else None

    def delete(self, feedback_id: str):
        self.db.execute(
            "DELETE FROM consent_epochs WHERE feedback_id = ?", (feedback_id,)
        )
        self.db.execute("DELETE FROM feedback WHERE feedback_id = ?", (feedback_id,))

    def candidates(self):
        rows = self.db.execute("SELECT data FROM candidates ORDER BY rowid")
        return [ReviewCandidate.model_validate_json(data) for (data,) in rows]

    def linked_candidate(self, feedback_id: str):
        row = self.db.execute(
            """
            SELECT data FROM candidates, json_each(data, '$.sources') AS source
            WHERE json_extract(source.value, '$.feedback_id') = ?
            """,
            (feedback_id,),
        ).fetchone()
        return ReviewCandidate.model_validate_json(row[0]) if row else None

    def add_candidate(self, candidate: ReviewCandidate):
        self.db.execute(
            "INSERT INTO candidates VALUES (?, ?)",
            (candidate.candidate_id, candidate.model_dump_json(exclude_none=True)),
        )

    def create_generation(self, digest: str, report: QuestionReport):
        self.db.execute(
            "INSERT INTO question_jobs VALUES (?, ?, ?)",
            (report.job_id, digest, report.model_dump_json()),
        )

    def generation(self, job_id: str):
        row = self.db.execute(
            "SELECT digest, report FROM question_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
        return (row[0], QuestionReport.model_validate_json(row[1])) if row else None

    def update_generation(self, report: QuestionReport):
        self.db.execute(
            "UPDATE question_jobs SET report=? WHERE job_id=?",
            (report.model_dump_json(), report.job_id),
        )

    def candidate(self, candidate_id: str):
        row = self.db.execute(
            "SELECT data FROM candidates WHERE candidate_id = ?", (candidate_id,)
        ).fetchone()
        return ReviewCandidate.model_validate_json(row[0]) if row else None

    def update_candidate(self, candidate: ReviewCandidate):
        self.db.execute(
            "UPDATE candidates SET data = ? WHERE candidate_id = ?",
            (candidate.model_dump_json(exclude_none=True), candidate.candidate_id),
        )

    def delete_candidate(self, candidate_id: str):
        self.db.execute(
            "DELETE FROM candidates WHERE candidate_id = ?", (candidate_id,)
        )
