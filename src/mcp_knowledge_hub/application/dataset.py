from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Literal, Protocol, get_args

from pydantic import StrictBool, TypeAdapter, ValidationError

from ..contracts.base import Contract, decode_json
from ..contracts.candidates import TuningReason
from ..contracts.dataset import (
    Annotation,
    CandidateLabel,
    DatasetIssue,
    Evidence,
    NonBlank,
)
from ..contracts.documents import ChunkSet, DocumentVersion
from ..contracts.query import SearchFilters


class _Fingerprint(Contract):
    relative_path: NonBlank
    normalized_sha256: NonBlank


type Manifest = dict[NonBlank, _Fingerprint]


def parse_manifest(raw: bytes) -> Manifest:
    return TypeAdapter(Manifest).validate_python(decode_json(raw))


class Retriever[T](Protocol):
    def __call__(
        self,
        text: str,
        collection_id: str,
        /,
        *,
        filters: dict[str, str],
        top_k: int | None,
        max_tokens: int | None,
    ) -> T: ...


@dataclass(frozen=True)
class Case:
    id: str
    query: str
    user_filters: SearchFilters
    annotation: Annotation
    authorize: Callable[[], None] | None = None

    def retrieve[T](
        self,
        search: Retriever[T],
        collection_id: str,
        *,
        top_k: int | None = None,
        max_tokens: int | None = None,
    ) -> T:
        if self.authorize:
            self.authorize()
        return search(
            self.query,
            collection_id,
            filters=self.user_filters.model_dump(exclude_none=True),
            top_k=top_k,
            max_tokens=max_tokens,
        )


@dataclass(frozen=True)
class Dataset:
    dataset_hash: str
    cases: tuple[Case, ...]
    issues: tuple[DatasetIssue, ...]
    aliases: Mapping[str, str]
    personal: bool = False


class _Input(Contract):
    id: NonBlank
    query: NonBlank
    user_filters: SearchFilters = SearchFilters()
    origin: Literal["manual", "trace"] = "manual"
    reviewed: StrictBool | None = None


class _Labeled(Contract):
    request: _Input
    annotation: Annotation


_FIELDS = {
    name
    for model in (_Input, Annotation, CandidateLabel, Evidence, SearchFilters)
    for name in model.model_fields
} | {"start_char", "end_char", "required_evidence"}
_CAUSES = {
    "missing",
    "bool_type",
    "int_type",
    "string_type",
    "string_pattern_mismatch",
    "tuple_type",
    "dict_type",
    "model_type",
    "literal_error",
    "finite_number",
    "greater_than_equal",
    "expected 0 <= start < end",
    "Expected a non-empty filter value",
}


def safe_issue_reason(reason: str) -> str:
    if reason in {
        "invalid_fields",
        "invalid_json",
        "duplicate_id",
        "wrong_target_language",
        "alias_mismatch",
        "topic_leakage",
        "missing_audit",
        "unreviewed_case",
        "missing_case",
        "missing_equivalent",
        "unreviewed_equivalent",
        "ambiguous_equivalent",
        "needs_review",
        *get_args(TuningReason),
        "missing_target",
        "unexpected_target",
        "duplicate_candidate_label",
        "inactive_chunk_set",
        "unknown_chunk",
        "missing_source",
        "fingerprint_mismatch",
        "ambiguous_version",
        "unknown_version",
        "range_out_of_bounds",
        "evidence_text_mismatch",
    }:
        return reason
    field, _, cause = reason.partition(": ")
    if cause in _CAUSES and all(
        part in _FIELDS or part.isdecimal() for part in field.split(".")
    ):
        return reason
    return "invalid_fields"


def export_pending(
    path: Path, queries: Mapping[str, str], *, authorized: bool = False
) -> None:
    if authorized is not True:
        raise PermissionError("query export requires authorization")
    lines = [
        _Input(id=key, query=query, origin="trace", reviewed=False).model_dump_json(
            exclude_unset=True
        )
        for key, query in queries.items()
    ]
    with path.open("x", encoding="utf-8") as output:
        for line in lines:
            print(line, file=output)


def read_row(line: bytes) -> dict[str, object] | None:
    try:
        value = decode_json(line.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


class _Stale(ValueError):
    pass


type InputRows = dict[int, dict[str, object] | None]

type Versions = Mapping[str, DocumentVersion] | Iterator[tuple[str, DocumentVersion]]


class _Catalog:
    def __init__(
        self,
        versions: Versions,
        entries: Manifest,
        chunk_sets: Iterable[ChunkSet],
    ):
        self.by_id: dict[str, DocumentVersion] = {}
        sources: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for path, version in (
            versions.items() if isinstance(versions, Mapping) else versions
        ):
            self.by_id[version.id] = version
            sources[path][version.normalized_text_hash].add(version.id)
        self.chunks = {
            group.id: {chunk.id for chunk in group.chunks}
            for group in chunk_sets
            if group.document_version_id in self.by_id
        }
        self.aliases: dict[str, str] = {}
        self.stale: dict[str, str] = {}
        for alias, entry in entries.items():
            if entry.relative_path not in sources:
                self.stale[alias] = "missing_source"
                continue
            ids = sources[entry.relative_path].get(entry.normalized_sha256)
            if not ids:
                self.stale[alias] = "fingerprint_mismatch"
            elif len(ids) != 1 or alias in self.by_id and alias not in ids:
                self.stale[alias] = "ambiguous_version"
            else:
                (self.aliases[alias],) = ids

    def version(self, key: str) -> DocumentVersion:
        if key in self.stale:
            raise _Stale(self.stale[key])
        version = self.by_id.get(self.aliases.get(key, key))
        if version is None:
            raise ValueError("unknown_version")
        return version

    def evidence(self, span: Evidence) -> Evidence:
        version = self.version(span.document_version_id)
        try:
            actual = span.read(version.normalized_text)
        except ValueError:
            raise ValueError("range_out_of_bounds") from None
        if span.text is not None and span.text != actual:
            raise ValueError("evidence_text_mismatch")
        return span.model_copy(update={"document_version_id": version.id})


def _parse_case(row: dict[str, object], catalog: _Catalog) -> Case | None:
    request_fields = {key: row.pop(key) for key in _Input.model_fields if key in row}
    if request_fields.get("reviewed") is False or (
        request_fields.get("origin") == "trace" and not request_fields.get("reviewed")
    ):
        _Input.model_validate(request_fields)
        return None
    checked = _Labeled.model_validate({"request": request_fields, "annotation": row})
    request, annotation = checked.request, checked.annotation
    chunks = annotation.relevant_chunks
    targets = annotation.evidence or annotation.relevant_documents or chunks
    if annotation.answerable and not targets:
        raise ValueError("missing_target")
    if not annotation.answerable and targets:
        raise ValueError("unexpected_target")
    if len(
        {(item.chunk_set_id, item.chunk_id) for item in annotation.candidate_labels}
    ) != len(annotation.candidate_labels):
        raise ValueError("duplicate_candidate_label")
    for target in (*chunks, *annotation.candidate_labels):
        active = catalog.chunks.get(target.chunk_set_id)
        if active is None:
            raise _Stale("inactive_chunk_set")
        if target.chunk_id not in active:
            raise ValueError("unknown_chunk")
    evidence = tuple(catalog.evidence(span) for span in annotation.evidence)
    documents = tuple(catalog.version(key).id for key in annotation.relevant_documents)
    resolved = annotation.model_copy(
        update={"evidence": evidence, "relevant_documents": documents}
    )
    return Case(request.id, request.query, request.user_filters, resolved)


def load_dataset(
    path: Path | bytes,
    *,
    versions: Versions,
    manifest: Path | bytes | None = None,
    personal: Callable[[InputRows], Dataset] | None = None,
    chunk_sets: Iterable[ChunkSet] = (),
) -> Dataset:
    raw = path.read_bytes() if isinstance(path, Path) else path
    rows = dict(enumerate((read_row(line) for line in raw.splitlines()), 1))
    if personal and any(
        row and row.get("origin") == "personal" for row in rows.values()
    ):
        if manifest is not None:
            raise ValueError("personal evaluation cannot use aliases")
        return personal(rows)
    fingerprints = (
        manifest.read_bytes() if isinstance(manifest, Path) else manifest or b"{}"
    )
    dataset_hash = sha256(sha256(raw).digest() + fingerprints).hexdigest()
    return resolve_rows(
        dataset_hash, rows, versions, parse_manifest(fingerprints), chunk_sets
    )


def resolve_rows(
    dataset_hash: str,
    rows: InputRows,
    versions: Versions,
    fingerprints: Manifest,
    chunk_sets: Iterable[ChunkSet] = (),
) -> Dataset:
    catalog = _Catalog(versions, fingerprints, chunk_sets)
    counts = Counter(
        row["id"] for row in rows.values() if row and isinstance(row.get("id"), str)
    )
    cases: list[Case] = []
    issues: list[DatasetIssue] = []
    for line, row in rows.items():
        if row is None:
            issues.append(DatasetIssue(line, None, "invalid_json"))
            continue
        raw_id = row.get("id")
        case_id = raw_id if isinstance(raw_id, str) else None
        if case_id and counts[case_id] > 1:
            issues.append(DatasetIssue(line, case_id, "duplicate_id"))
            continue
        try:
            case = _parse_case(row, catalog)
            if case is None:
                issues.append(DatasetIssue(line, case_id, "needs_review", "pending"))
            else:
                cases.append(case)
        except ValidationError as exc:
            for error in exc.errors():
                loc = error["loc"]
                if loc and loc[0] in ("request", "annotation"):
                    loc = loc[1:]
                field = ".".join(map(str, loc))
                cause = error.get("ctx", {}).get("error", error["type"])
                issues.append(
                    DatasetIssue(line, case_id, safe_issue_reason(f"{field}: {cause}"))
                )
        except _Stale as exc:
            issues.append(DatasetIssue(line, case_id, str(exc), "stale"))
        except ValueError as exc:
            issues.append(DatasetIssue(line, case_id, str(exc)))
    return Dataset(
        dataset_hash, tuple(cases), tuple(issues), MappingProxyType(catalog.aliases)
    )
