import argparse
import json
import sys

from fastapi import HTTPException, Response

from ..application.candidates import Candidates
from ..application.feedback import FeedbackConflict, FeedbackMissing
from ..contracts.candidates import CandidatePreview, EvaluationConsent, ReviewCandidate
from .jobs import Management


def routes(app: Management):
    def service():
        return Candidates(app.jobs.workspace, app.jobs.authorized)

    @app.get("/api/v1/candidates", response_model_exclude_none=True)
    def candidates(response: Response) -> list[ReviewCandidate]:
        response.headers["Cache-Control"] = "no-store"
        return service().records()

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
    if args.action == "list":
        print(json.dumps([r.model_dump(exclude_none=True) for r in service.records()]))
        return 0
    try:
        request = EvaluationConsent.model_validate_json(sys.stdin.buffer.read())
        if request.confirm is not None:
            raise ValueError
        result = service.from_feedback(
            args.feedback_id, request.model_copy(update={"confirm": args.confirm})
        )
        print(result.model_dump_json(exclude_none=True))
        return 0
    except FeedbackMissing:
        code = "FEEDBACK_NOT_FOUND"
    except FeedbackConflict as exc:
        code = str(exc)
    except (ValueError, RecursionError):
        code = "INVALID_ARGUMENT"
    print(json.dumps({"code": code}))
    return 1
