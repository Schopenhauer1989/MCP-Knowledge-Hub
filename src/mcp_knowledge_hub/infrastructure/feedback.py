import sqlite3

from ..contracts.candidates import ReviewCandidate
from ..contracts.feedback import Feedback
from ..contracts.questions import QuestionReport


class FeedbackStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                feedback_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, data TEXT NOT NULL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS candidates (
                candidate_id TEXT PRIMARY KEY, data TEXT NOT NULL
            )
        """)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS question_jobs (
                job_id TEXT PRIMARY KEY, digest TEXT NOT NULL, report TEXT NOT NULL
            )
        """)

    def records(self, trace_id: str | None = None):
        rows = self.db.execute(
            "SELECT data FROM feedback WHERE ? IS NULL OR trace_id = ? ORDER BY rowid",
            (trace_id, trace_id),
        )
        return [Feedback.model_validate_json(data) for (data,) in rows]

    def add(self, record: Feedback):
        self.db.execute(
            "INSERT INTO feedback VALUES (?, ?, ?)",
            (record.feedback_id, record.trace_id, record.model_dump_json()),
        )

    def get(self, feedback_id: str):
        row = self.db.execute(
            "SELECT data FROM feedback WHERE feedback_id = ?", (feedback_id,)
        ).fetchone()
        return Feedback.model_validate_json(row[0]) if row else None

    def delete(self, feedback_id: str):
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
