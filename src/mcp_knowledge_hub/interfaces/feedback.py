import argparse
import json

from fastapi import HTTPException, Query

from ..application.catalog import SearchUnavailable
from ..application.diagnosis import Diagnosis
from ..application.feedback import FeedbackConflict, FeedbackMissing, LocalFeedback
from ..contracts.documents import TextRange
from ..contracts.feedback import (
    Correct,
    Feedback,
    FeedbackDraft,
    Irrelevant,
    Mark,
    Missing,
    NoAnswer,
)
from .cli import selected_ranges
from .jobs import Management


def routes(app: Management):
    def service():
        jobs = app.jobs
        return LocalFeedback(
            jobs.workspace, jobs.config.workspace, jobs.catalog(), jobs.authorized
        )

    @app.get("/api/v1/feedback")
    def feedback(trace_id: str | None = None) -> list[Feedback]:
        return service().records(trace_id)

    @app.post("/api/v1/traces/{id}/feedback")
    def submit_feedback(
        id: str, mark: Mark, dry_run: bool = False
    ) -> Feedback | FeedbackDraft:
        try:
            return service().submit(id, mark, dry_run=dry_run)
        except SearchUnavailable:
            raise HTTPException(404, "SEARCH_SNAPSHOT_UNAVAILABLE") from None
        except ValueError:
            raise HTTPException(422, "INVALID_ARGUMENT") from None
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/v1/feedback/{id}/diagnosis")
    def diagnose_feedback(
        id: str, threshold: float = Query(1.0, ge=0, le=1)
    ) -> Diagnosis:
        try:
            return service().diagnose(id, threshold)
        except FeedbackMissing:
            raise HTTPException(404, "FEEDBACK_NOT_FOUND") from None

    @app.delete("/api/v1/feedback/{id}")
    def delete_feedback(id: str) -> Feedback:
        try:
            return service().delete(id)
        except FeedbackMissing:
            raise HTTPException(404, "FEEDBACK_NOT_FOUND") from None
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None


def command(args: argparse.Namespace, service: LocalFeedback):
    if args.action == "list":
        print(json.dumps([r.model_dump() for r in service.records(args.trace_id)]))
        return 0
    try:
        if args.action == "diagnose":
            if not 0 <= args.threshold <= 1:
                raise ValueError
            print(service.diagnose(args.feedback_id, args.threshold).model_dump_json())
            return 0
        if args.action == "delete":
            print(service.delete(args.feedback_id).model_dump_json())
            return 0
        if args.action == "no-answer":
            mark = NoAnswer(kind="no_answer")
        elif args.action == "missing":
            mark = Missing(kind="missing", ranges=selected_ranges(args))
        elif args.action == "irrelevant":
            mark = Irrelevant(kind="irrelevant", evidence_id=args.evidence_id)
        else:
            span = (
                TextRange(start=args.span[0], end=args.span[1]) if args.span else None
            )
            mark = Correct(kind="correct", evidence_id=args.evidence_id, span=span)
        print(
            service.submit(args.trace_id, mark, dry_run=args.dry_run).model_dump_json()
        )
        return 0
    except FeedbackMissing:
        code = "FEEDBACK_NOT_FOUND"
    except FeedbackConflict as exc:
        code = str(exc)
    except ValueError:
        code = "INVALID_ARGUMENT"
    print(json.dumps({"code": code}))
    return 1
