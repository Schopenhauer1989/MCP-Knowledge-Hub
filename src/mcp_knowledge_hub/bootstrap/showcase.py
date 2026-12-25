import json
from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from ..application.comparison import Report, fingerprint
from ..application.dataset import Manifest, Versions, parse_manifest, resolve_rows
from ..contracts.base import decode_json
from ..contracts.dataset import DatasetIssue
from ..contracts.evaluation import EvaluationBatch
from ..contracts.storage import Snapshot
from ..observability.redaction import identifier
from ..showcase import DATASETS, LANGUAGES
from .evaluation import evaluate
from .schema import Evaluation

ROOT = Path(__file__).parents[1] / "showcase"


def _bundle(dataset: str):
    source = ROOT / dataset / "evaluation"
    aliases: Manifest = {}
    lines = []
    for group in sorted(source.glob("*.jsonl")):
        entries = parse_manifest(group.with_suffix(".manifest.json").read_bytes())
        for alias, entry in entries.items():
            if aliases.setdefault(alias, entry) != entry:
                raise ValueError("conflicting showcase alias")
        lines.append(group.read_bytes().rstrip(b"\n") + b"\n")
    return b"".join(lines), aliases


def stage_evaluation(workspace: Path, dataset: str, lang: str):
    questions = workspace / f"{dataset}.{lang}.jsonl"
    manifest = questions.with_suffix(".manifest.json")
    raw, aliases = _bundle(dataset)
    questions.write_bytes(raw)
    entries = {key: entry.model_dump() for key, entry in aliases.items()}
    manifest.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return {
        "questions": str(questions),
        "manifest": str(manifest),
        "dataset": dataset,
        "lang": lang,
        "command": "knowledge-hub evaluate --showcase tuning",
    }


def _tags(row: dict) -> dict[str, str]:
    pairs = row.get("tags")
    if not isinstance(pairs, list) or not all(
        isinstance(t, str) and ":" in t for t in pairs
    ):
        return {}
    tags = dict(tag.split(":", 1) for tag in pairs)
    return tags if len(tags) == len(pairs) else {}


def _invalid(row: dict, original: dict, aliases: Manifest) -> str | None:
    lang = _tags(original)["lang"]
    if (
        not original["answerable"]
        and not str(row.get("reference_answer") or "").strip()
    ):
        return "missing_audit"
    evidence = row.get("evidence")
    if not isinstance(evidence, list):
        return "missing_target"
    for span in evidence:
        alias = span.get("document_version_id") if isinstance(span, dict) else None
        if not isinstance(alias, str) or alias not in aliases:
            return "unknown_version"
        path = aliases[alias].relative_path
        if not all(key.startswith(lang + "/") for key in (alias, path)):
            return "wrong_target_language"
        if alias != path:
            return "alias_mismatch"
    if row != original:
        return "unreviewed_case"
    return None


def _index_questions(bundle: bytes, raw: bytes):
    reviewed = {}
    for question in map(json.loads, bundle.splitlines()):
        if question["id"] in reviewed:
            raise ValueError("duplicate showcase id")
        reviewed[question["id"]] = question
    rows = {}
    topics = defaultdict(set)
    by_id = defaultdict(list)
    for line, value in enumerate(raw.splitlines(), 1):
        row = decode_json(value)
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("invalid showcase question")
        rows[line] = row
        tags = _tags(row)
        by_id[row["id"]].append(row)
        if "topic" in tags and "split" in tags:
            topics[tags["topic"]].add(tags["split"])

    leaked = {
        item["id"]
        for item in rows.values()
        if len(topics[_tags(item).get("topic", "")]) > 1
    }
    return reviewed, rows, leaked, by_id


def _pair(source: dict, matches: list[dict], original: dict | None, aliases: Manifest):
    if not matches or original is None:
        return source, "missing_equivalent"
    if len(matches) > 1:
        return source, "ambiguous_equivalent"
    target = matches[0]
    if reason := _invalid(target, original, aliases):
        return (
            source,
            "unreviewed_equivalent" if reason == "unreviewed_case" else reason,
        )
    return {
        **target,
        "id": source["id"],
        "query": source["query"],
        "user_filters": source.get("user_filters", {}),
    }, None


type Groups = dict[tuple[str, str], dict[int, str]]


@dataclass(frozen=True)
class Selection:
    dataset: str
    lang: str
    split: str
    source: str

    @property
    def mode(self):
        if self.lang == "all":
            return "mixed"
        return "mono" if self.lang == self.source else "cross"

    def target(self, language: str):
        return self.lang if self.mode == "cross" else language

    @classmethod
    def open(cls, workspace: str, split: str, source: str | None):
        (path,) = (
            path
            for dataset in DATASETS
            for lang in (*LANGUAGES, "all")
            if (path := Path(workspace) / f"{dataset}.{lang}.jsonl").is_file()
        )
        dataset, lang = path.stem.split(".")
        return (
            path,
            path.with_suffix(".manifest.json"),
            cls(dataset, lang, split, source or lang),
        )

    def load(self, path: Path, manifest: Path, versions: Versions, snapshot: Snapshot):
        paths = {m.document.source_key for m in snapshot.members}
        actual = {key.partition("/")[0] for key in paths}
        expected = set(LANGUAGES) if self.lang == "all" else {self.lang}
        corpus = ROOT / self.dataset
        allowed = {
            p.relative_to(corpus).as_posix()
            for lang in expected
            for p in (corpus / lang).rglob("*.md")
        }
        if actual != expected or not paths <= allowed:
            raise ValueError("showcase collection mismatch")
        raw, fingerprints = path.read_bytes(), manifest.read_bytes()
        aliases = parse_manifest(fingerprints)
        bundle, published = _bundle(self.dataset)
        reviewed, rows, leaked, by_id = _index_questions(bundle, raw)
        selected = {}
        groups: Groups = defaultdict(dict)
        issues = []
        for line, row in rows.items():
            key = row["id"]
            original = reviewed.get(key)
            tags = _tags(original or row)
            source = tags.get("lang", "")
            if source not in LANGUAGES or tags.get("split") != self.split:
                continue
            if self.source != "all" and source != self.source:
                continue
            groups[source, tags["type"] if original else "unknown"][line] = identifier(
                key
            )
            if len(by_id[key]) > 1:
                reason = "duplicate_id"
            elif key in leaked:
                reason = "topic_leakage"
            elif row.get("reviewed") is False:
                issues.append(DatasetIssue(line, key, "needs_review", "pending"))
                continue
            else:
                reason = (
                    _invalid(row, original, aliases) if original else "unreviewed_case"
                )
            if not reason and self.mode == "cross":
                target_id = f"{tags['parallel']}-{self.lang}"
                if target_id in leaked:
                    reason = "topic_leakage"
                else:
                    row, reason = _pair(
                        row, by_id[target_id], reviewed.get(target_id), aliases
                    )
            if reason:
                issues.append(DatasetIssue(line, key, reason))
            elif any(
                aliases[span["document_version_id"]]
                != published.get(span["document_version_id"])
                for span in row["evidence"]
            ):
                issues.append(DatasetIssue(line, key, "fingerprint_mismatch", "stale"))
            else:
                selected[line] = {
                    **row,
                    "tags": [*row["tags"], f"mode:{self.mode}", f"source:{source}"],
                }

        version = fingerprint(
            [
                sha256(raw).hexdigest(),
                sha256(fingerprints).hexdigest(),
                self.lang,
                self.split,
                self.source,
            ]
        )
        data = resolve_rows(version, selected, versions, aliases)
        return replace(data, issues=tuple(issues) + data.issues), groups

    async def summary(
        self,
        batch: EvaluationBatch,
        config: Evaluation,
        groups: Groups,
        snapshot: Snapshot,
    ):
        details = []
        for (source, kind), members in groups.items():
            samples = tuple(s for s in batch.samples if s.case_id in members.values())
            issues = tuple(i for i in batch.issues if i.line in members)
            subset = batch.model_copy(update={"samples": samples, "issues": issues})
            metrics = await evaluate(subset, config)
            details.append(
                {
                    "source": source,
                    "target": self.target(source),
                    "type": kind,
                    "ids": list(members.values()),
                    "total": len(members),
                    "metrics": {
                        name: metric.model_dump(
                            include={"value", "status", "reason", "n_valid"}
                        )
                        for name, metric in metrics.items()
                    },
                }
            )
        languages = {
            m.chunk_set.document_version_id: m.document.source_key.partition("/")[0]
            for m in snapshot.members
        }
        targets = {}
        for sample in batch.samples:
            tags = dict(tag.split(":", 1) for tag in sample.annotation.tags)
            targets[sample.case_id] = {
                "id": f"{tags['parallel']}-{tags['lang']}",
                "evidence": [
                    span.model_dump(exclude={"text"})
                    for span in sample.annotation.evidence
                ],
            }
            if self.mode == "mixed":
                targets[sample.case_id]["other_language_ranks"] = {
                    stage: [
                        rank
                        for rank, hit in enumerate(result.hits, 1)
                        if languages[hit.document_version_id] != tags["lang"]
                    ]
                    for stage, result in sample.stages.items()
                }
        return {
            "dataset": self.dataset,
            "mode": self.mode,
            "split": self.split,
            "groups": details,
            "targets": targets,
        }


class ShowcaseReport(Report):
    showcase: dict
