import argparse
import json
import os
import sys

from fastapi import HTTPException, Response
from pydantic import TypeAdapter

from ..application.candidates import Candidates
from ..application.feedback import FeedbackConflict, FeedbackMissing
from ..application.personal import ExportPreview, export
from ..contracts.base import decode_json
from ..contracts.candidates import (
    CandidateDetail,
    CandidatePreview,
    EvaluationConsent,
    Review,
    ReviewCandidate,
    TuningSet,
    Withdrawal,
    WithdrawalImpact,
)
from .jobs import Management


def routes(app: Management):
    def service():
        return Candidates(app.jobs.workspace, app.jobs.authorized)

    @app.get("/api/v1/tuning-set", response_model_exclude_none=True)
    def tuning_set(collection: str, response: Response) -> TuningSet:
        response.headers["Cache-Control"] = "no-store"
        return service().tuning_set(collection)

    @app.get("/api/v1/candidates", response_model_exclude_none=True)
    def candidates(response: Response) -> list[ReviewCandidate]:
        response.headers["Cache-Control"] = "no-store"
        return service().records()

    @app.get("/api/v1/candidates/{id}", response_model_exclude_none=True)
    def show_candidate(id: str, response: Response) -> CandidateDetail:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service().show(id)
        except FeedbackMissing:
            raise HTTPException(404, "CANDIDATE_NOT_FOUND") from None

    @app.post("/api/v1/candidates/{id}/withdraw")
    def withdraw_candidate(
        id: str, request: Withdrawal, response: Response
    ) -> WithdrawalImpact:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service().withdraw(id, request)
        except FeedbackMissing:
            raise HTTPException(404, "CANDIDATE_NOT_FOUND") from None
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/v1/candidates/{id}/review", response_model_exclude_none=True)
    def review_candidate(
        id: str, request: Review, response: Response
    ) -> ReviewCandidate:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service().review(id, request)
        except FeedbackMissing:
            raise HTTPException(404, "CANDIDATE_NOT_FOUND") from None
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/v1/feedback/{id}/candidate", response_model_exclude_none=True)
    def from_feedback(
        id: str, consent: EvaluationConsent, response: Response
    ) -> CandidatePreview | ReviewCandidate:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service().from_feedback(id, consent)
        except FeedbackMissing:
            raise HTTPException(404, "FEEDBACK_NOT_FOUND") from None
        except FeedbackConflict as exc:
            raise HTTPException(409, str(exc)) from None


def command(args: argparse.Namespace, service: Candidates):
    if args.action == "tuning-set":
        print(service.tuning_set(args.collection).model_dump_json(exclude_none=True))
        return 0
    if args.action == "list":
        print(json.dumps([r.model_dump(exclude_none=True) for r in service.records()]))
        return 0
    try:
        if args.action == "export":
            output = export(
                service,
                args.collection,
                tuple(args.case_id) if args.case_id else None,
                args.confirm,
                str(args.path.absolute()),
            )
            if isinstance(output, ExportPreview):
                print(output.model_dump_json(exclude_none=True))
                return 0
            try:
                with open(
                    args.path,
                    "x",
                    encoding="utf-8",
                    opener=lambda path, flags: os.open(path, flags, 0o600),
                ) as file:
                    file.write(output.dataset)
            except FileExistsError:
                print(json.dumps({"code": "FILE_EXISTS"}))
                return 1
            except OSError:
                print(json.dumps({"code": "EXPORT_FAILED"}))
                return 1
            print(json.dumps({"dataset_hash": output.dataset_hash}))
            return 0
        if args.action == "withdraw":
            withdrawal = Withdrawal(
                contribution_id=args.contribution_id, confirm=args.confirm
            )
            print(service.withdraw(args.candidate_id, withdrawal).model_dump_json())
            return 0
        if args.action == "show":
            print(service.show(args.candidate_id).model_dump_json(exclude_none=True))
            return 0
        if args.action == "review":
            decision = TypeAdapter(Review).validate_python(
                decode_json(sys.stdin.buffer.read())
            )
            print(
                service.review(args.candidate_id, decision).model_dump_json(
                    exclude_none=True
                )
            )
            return 0
        request = EvaluationConsent.model_validate_json(sys.stdin.buffer.read())
        if request.confirm is not None:
            raise ValueError
        result = service.from_feedback(
            args.feedback_id, request.model_copy(update={"confirm": args.confirm})
        )
        print(result.model_dump_json(exclude_none=True))
        return 0
    except FeedbackMissing:
        code = (
            "FEEDBACK_NOT_FOUND"
            if args.action == "from-feedback"
            else "CANDIDATE_NOT_FOUND"
        )
    except FeedbackConflict as exc:
        code = str(exc)
    except (ValueError, RecursionError):
        code = "INVALID_ARGUMENT"
    print(json.dumps({"code": code}))
    return 1
