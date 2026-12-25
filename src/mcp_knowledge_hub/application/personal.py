import hmac
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Literal

from ..contracts.base import Contract
from ..contracts.candidates import ReviewScope, Revision, TuningSet
from ..contracts.dataset import Annotation, DatasetIssue, Evidence
from ..contracts.documents import Read
from ..contracts.query import QueryText
from ..contracts.storage import JobError, Snapshot
from ..infrastructure.workspace import Workspace
from .candidates import Candidates, review_scope, scope_change
from .comparison import fingerprint
from .dataset import Case, Dataset, InputRows
from .feedback import FeedbackConflict


class PersonalQuestion(Contract):
    id: str
    revision: Revision
    query: QueryText
    scope: ReviewScope
    ranges: tuple[Read, ...]

    def case(self, authorize: Callable[[], None] | None = None):
        evidence = tuple(
            Evidence(
                document_version_id=span.document_version_id,
                start_char=span.start,
                end_char=span.end,
            )
            for span in self.ranges
        )
        return Case(
            self.id,
            self.query,
            self.scope.filters,
            Annotation(answerable=bool(evidence), evidence=evidence),
            authorize,
        )


def dataset_hash(questions: Iterable[PersonalQuestion]):
    fields = set(PersonalQuestion.model_fields)
    return fingerprint([q.model_dump(mode="json", include=fields) for q in questions])


class PersonalSet(Contract):
    questions: tuple[PersonalQuestion, ...]
    issues: tuple[DatasetIssue, ...]

    def version(self, snapshot: Snapshot | None):
        generation = snapshot.build.generation if snapshot else None
        return fingerprint([generation, self.model_dump(mode="json")])

    def dataset(self, candidates: Candidates):
        return Dataset(
            dataset_hash(self.questions),
            tuple(
                q.case(partial(candidates.check_consent, q.id, q.revision))
                for q in self.questions
            ),
            self.issues,
            {},
            personal=True,
        )


def select(tuning: TuningSet, ids: tuple[str, ...] | None):
    usable = {item.candidate_id: item for item in tuning.usable}
    excluded = {item.candidate_id: item.reason for item in tuning.excluded}
    questions = []
    issues = []
    counts = Counter(ids or ())
    for line, key in enumerate(ids if ids is not None else (*usable, *excluded), 1):
        if counts[key] > 1:
            issues.append(DatasetIssue(line, key, "duplicate_id"))
            continue
        if key in usable:
            item = usable[key]
            assert item.query and item.verified_scope
            questions.append(
                PersonalQuestion(
                    id=key,
                    revision=item.revision,
                    query=item.query,
                    scope=item.verified_scope,
                    ranges=item.ranges,
                )
            )
        else:
            reason = excluded.get(key, "missing_case")
            if reason in {"pending", "needs_info"}:
                status = "pending"
            elif reason in {"rejected", "missing_case"}:
                status = "invalid"
            else:
                status = "stale"
            issues.append(DatasetIssue(line, key, reason, status))
    return PersonalSet(questions=tuple(questions), issues=tuple(issues))


@dataclass(frozen=True)
class PersonalRun:
    ids: tuple[str, ...] | None = None
    expected: str | None = None

    @classmethod
    def prepare(
        cls, candidates: Candidates, collection: str, ids: tuple[str, ...] | None
    ):
        with candidates.tuning_view(collection) as (_, tuning, snapshot):
            selected = select(tuning, ids)
            return cls(ids, selected.version(snapshot))

    def load(self, candidates: Candidates, snapshot: Snapshot):
        selected = select(
            candidates.tuning_set(snapshot.build.collection_id, snapshot), self.ids
        )
        if self.expected and selected.version(snapshot) != self.expected:
            raise JobError
        return selected.dataset(candidates)


class ExportPreview(PersonalSet):
    dataset_hash: str
    confirmation: str


class ExportFile(Contract):
    dataset_hash: str
    dataset: str


class ExportRow(PersonalQuestion):
    origin: Literal["personal"]
    version: Literal["1"]
    signature: str


def signature(key: bytes, row: dict):
    return hmac.digest(key, fingerprint(row).encode(), "sha256").hex()


def export(
    candidates: Candidates,
    collection: str,
    ids: tuple[str, ...] | None,
    confirm: str | None,
    destination: str | None = None,
):
    with candidates.tuning_view(collection) as (store, tuning, _):
        selected = select(tuning, ids)
        digest = dataset_hash(selected.questions)
        confirmation = fingerprint(
            [destination, collection, selected.model_dump(mode="json")]
        )
        if confirm is None:
            return ExportPreview(
                questions=selected.questions,
                issues=selected.issues,
                dataset_hash=digest,
                confirmation=confirmation,
            )
        if confirm != confirmation:
            raise FeedbackConflict("PREVIEW_CHANGED")
        if not selected.questions:
            raise FeedbackConflict("NO_USABLE_CASES")
        key = store.export_key(create=True)
        assert key
        lines = []
        for question in selected.questions:
            row = dict(
                origin="personal",
                version="1",
                **question.model_dump(mode="json", exclude_none=True),
            )
            lines.append(
                ExportRow.model_validate(
                    dict(row, signature=signature(key, row))
                ).model_dump_json(exclude_none=True)
            )
        return ExportFile(dataset_hash=digest, dataset="\n".join(lines) + "\n")


def reload_personal(
    workspace: Workspace,
    snapshot: Snapshot,
    rows: InputRows,
    *,
    authorize: Callable[[], None] | None = None,
):
    with workspace.feedback() as store:
        key = store.export_key()
    counts = Counter(
        row["id"] for row in rows.values() if row and isinstance(row.get("id"), str)
    )
    questions = []
    cases = []
    issues = []
    for number, row in rows.items():
        raw_id = row.get("id") if row else None
        case_id = raw_id if isinstance(raw_id, str) else None
        if case_id and counts[case_id] > 1:
            issues.append(DatasetIssue(number, case_id, "duplicate_id"))
            continue
        try:
            if not row or not key:
                raise ValueError
            item = ExportRow.model_validate(row)
            row.pop("signature")
            if not hmac.compare_digest(
                item.signature.encode(), signature(key, row).encode()
            ):
                raise ValueError
        except ValueError:
            issues.append(DatasetIssue(number, case_id, "invalid_fields"))
            continue
        questions.append(item)
        if snapshot.build.collection_id != item.scope.collection:
            reason = "collection_changed"
        else:
            current = review_scope(snapshot, item.scope.filters, item.ranges)
            reason = scope_change(item.scope, current, item.ranges)
            if reason is None:
                cases.append(item.case(authorize))
                continue
        issues.append(DatasetIssue(number, case_id, reason, "stale"))
    return Dataset(
        dataset_hash(questions), tuple(cases), tuple(issues), {}, personal=True
    )
