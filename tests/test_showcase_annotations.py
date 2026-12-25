import json
from collections import Counter
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.dataset import load_dataset
from mcp_knowledge_hub.plugins.loaders import Loader

ROOT = Path(__file__).parents[1] / "src/mcp_knowledge_hub/showcase"
LANGUAGES = ("en", "zh-CN", "ja")
TYPES = ("exact", "natural", "contrast", "multi", "unanswerable")
GROUPS = sorted(
    {ROOT / "git/evaluation/working-tree.jsonl", *ROOT.glob("*/evaluation/*.jsonl")}
)


@pytest.mark.parametrize("path", GROUPS, ids=lambda path: path.stem)
def test_showcase_annotations_match_localized_sources(path):
    corpus = path.parents[1]
    manifest = path.with_suffix(".manifest.json")
    loader = Loader(collection_id="demo", source_root=corpus)
    versions = {key: loader.load(key)[1] for key in json.loads(manifest.read_text())}
    dataset = load_dataset(path, versions=versions, manifest=manifest)
    assert not dataset.issues
    by_version = {v.id: (key, v.normalized_text) for key, v in versions.items()}
    counts = Counter()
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
            assert source.startswith(language + "/"), case.id
            assert span.text and text[span.start : span.end] == span.text, case.id
    assert counts == {(lang, kind): 2 for lang in LANGUAGES for kind in TYPES}
