import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.comparison import Report
from mcp_knowledge_hub.application.dataset import load_dataset
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.bootstrap.benchmark import benchmark
from mcp_knowledge_hub.interfaces.cli import DEFAULT_PROFILE
from mcp_knowledge_hub.plugins.loaders import Loader

ROOT = Path(__file__).parents[1] / "src/mcp_knowledge_hub/showcase"
LANGUAGES = ("en", "zh-CN", "ja")
TYPES = ("exact", "natural", "contrast", "multi", "unanswerable")
GROUPS = sorted(ROOT.glob("*/evaluation/*.jsonl"))


def test_showcase_includes_all_six_annotation_groups():
    assert {(path.parents[1].name, path.stem) for path in GROUPS} == {
        ("git", "working-tree"),
        ("git", "history"),
        ("git", "remotes"),
        ("kubernetes", "selection"),
        ("kubernetes", "updates"),
        ("kubernetes", "jobs"),
    }


@pytest.mark.parametrize("path", GROUPS, ids=lambda path: path.stem)
def test_showcase_annotations_match_localized_sources(path, tmp_path):
    corpus = path.parents[1]
    manifest = path.with_suffix(".manifest.json")
    loader = Loader(collection_id="demo", source_root=corpus)
    aliases = json.loads(manifest.read_text(encoding="utf-8"))
    versions = {key: loader.load(key)[1] for key in aliases}
    dataset = load_dataset(path, versions=versions, manifest=manifest)
    assert not dataset.issues
    by_version = {v.id: (key, v.normalized_text) for key, v in versions.items()}
    counts = Counter()
    references = defaultdict(set)
    for case in dataset.cases:
        labels = case.annotation
        tags = dict(tag.split(":", 1) for tag in labels.tags)
        language, kind = tags["lang"], tags["type"]
        assert tags["dataset"] == corpus.name
        assert case.id == f"{tags['parallel']}-{language}"
        assert tags["topic"] and tags["split"] in ("tuning", "acceptance")
        counts[language, kind] += 1
        if kind == "unanswerable":
            assert not labels.answerable and not labels.evidence
            assert labels.reference_answer and labels.reference_answer.strip()
            continue
        assert labels.answerable and labels.evidence
        if kind == "multi":
            assert len(set(labels.evidence)) >= 2
        for span in labels.evidence:
            source, text = by_version[span.document_version_id]
            references[source].add(case.id)
            assert source.startswith(language + "/"), case.id
            assert span.text and text[span.start : span.end] == span.text, case.id
    assert counts == {(lang, kind): 2 for lang in LANGUAGES for kind in TYPES}

    assert references.keys() == aliases.keys()
    changed = next(iter(aliases))
    aliases[changed]["normalized_sha256"] = "0" * 64
    stale = tmp_path / manifest.name
    stale.write_text(json.dumps(aliases))
    revised = load_dataset(path, versions=versions, manifest=stale)
    assert {issue.case_id for issue in revised.issues} == references[changed]
    assert all(issue.status == "stale" for issue in revised.issues)
    assert {case.id for case in revised.cases} == {
        case.id for case in dataset.cases
    } - references[changed]


@pytest.mark.parametrize(
    "corpus", sorted({p.parents[1] for p in GROUPS}), ids=lambda p: p.name
)
def test_showcase_scores_only_visible_evidence_from_the_right_version(tmp_path, corpus):
    source = tmp_path / "pages"
    for lang in LANGUAGES:
        shutil.copytree(corpus / lang, source / lang)
    profile = tmp_path / "config.yaml"
    profile.write_text(DEFAULT_PROFILE)
    config = resolve_config(
        profile,
        environ={},
        cli={
            "workspace": str(tmp_path / "data"),
            "retrieval": {
                "routes": [{"provider": "bm25", "top_k": 30, "timeout_ms": 3000}]
            },
        },
    )
    loader = Loader(collection_id="demo", source_root=source)
    with Registry(config) as registry, registry.workspace() as workspace:
        assert registry.ingest(workspace, source, "demo").status == "published"
        for path in sorted((corpus / "evaluation").glob("*.jsonl")):
            manifest = path.with_suffix(".manifest.json")
            report = benchmark(
                registry,
                config,
                path,
                manifest,
                "demo",
                (),
                "default",
                False,
                None,
                opened=workspace,
            )
            assert isinstance(report, Report)
            check_full_hits(path, loader, report)


def check_full_hits(path, loader, report: Report):
    assert not report.issues
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert report.quality_exclusions == {
        row["id"]: "unanswerable" for row in rows if not row["answerable"]
    }
    assert set(report.cases) == {row["id"] for row in rows}
    metric = report.metrics["custom.context.evidence.full_hit_rate"]
    assert metric.n_valid == 24
    assert all(case.status == "success" for case in report.cases.values())
    for row in rows:
        key = row["id"]
        if not row["answerable"]:
            assert key not in metric.case_values
            continue
        visible = defaultdict(set)
        for hit in report.cases[key].stages["context"].hits:
            for span in hit.source_ranges:
                visible[hit.document_version_id].update(range(span.start, span.end))
        full = all(
            visible[loader.version_id(Path(e["document_version_id"]))].issuperset(
                range(e["start_char"], e["end_char"])
            )
            for e in row["evidence"]
        )
        assert metric.case_values[key] == full, key
