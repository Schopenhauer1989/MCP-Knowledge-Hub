import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import QueryResult

CORPUS = Path(__file__).parents[1] / "src/mcp_knowledge_hub/showcase/git"


def test_git_snapshot_identifies_source_rights_and_alias_pages():
    manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
    notice = (CORPUS / "NOTICE.txt").read_text(encoding="utf-8")
    assert manifest["repository"] == "https://github.com/tldr-pages/tldr"
    assert manifest["commit"] == "a81f2cd4c93ff079a7f28b1b1902dbd8910a2e6f"
    assert f"{manifest['repository']}/blob/{manifest['commit']}/LICENSE.md" in notice
    assert manifest["license"] == "CC BY 4.0"
    assert "https://creativecommons.org/licenses/by/4.0/" in notice
    assert "tldr-pages team and contributors" in manifest["attribution"]
    assert manifest["attribution"] in notice
    assert manifest["selection"] and manifest["selection"] in notice
    assert manifest["aliases"] == {
        "git-continue.md": "git-abort.md",
        "git-stage.md": "git-add.md",
    }


def test_git_manifest_covers_the_pinned_three_way_intersection():
    manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
    files = manifest["files"]
    roots = {"en": "pages", "zh-CN": "pages.zh", "ja": "pages.ja"}
    assert len(files) == 177
    paths = {entry["path"] for entry in files}
    names = {Path(path).name for path in paths}
    assert len(names) == 59
    assert paths == {f"{lang}/{name}" for lang in roots for name in names}
    assert paths == {
        p.relative_to(CORPUS).as_posix()
        for lang in roots
        for p in (CORPUS / lang).rglob("*")
        if p.is_file()
    }
    checksums = sha256()
    for entry in sorted(files, key=lambda item: item["source"]):
        lang, name = entry["path"].split("/")
        assert entry["source"] == f"{roots[lang]}/common/{name}"
        assert entry["source_sha256"] == entry["sha256"]
        assert (
            sha256((CORPUS / entry["path"]).read_bytes()).hexdigest() == entry["sha256"]
        )
        checksums.update(f"{entry['source_sha256']}  {entry['source']}\n".encode())
    assert checksums.hexdigest() == (
        "3807623da0e3cef87fed921a5cb48ef3c32eb051b410d895be7b02565b5a39ff"
    )


STAGED = {
    "en": ("How do I show only staged changes with git diff?", "Show only staged"),
    "zh-CN": ("git diff 如何只显示已暂存的更改？", "仅显示已暂存"),
    "ja": (
        "git diff でステージ済みの変更だけを表示するには？",
        "ステージ済み (追加済みだが未コミット)",
    ),
}


@pytest.mark.parametrize("language", [*STAGED, "all"])
def test_git_pages_publish_and_return_the_requested_language(
    tmp_path: Path, language: str
):
    languages = list(STAGED) if language == "all" else [language]
    source = tmp_path / "git"
    for lang in languages:
        shutil.copytree(CORPUS / lang, source / lang)
    config = resolve_config(
        Path(__file__).parents[1] / "examples/config/test.yaml",
        environ={},
        cli={
            "profile": "local",
            "retrieval": {
                "routes": [{"provider": "bm25", "top_k": 30, "timeout_ms": 1000}]
            },
        },
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        report = registry.ingest(workspace, source)
        assert report.status == "published"
        assert report.loaded == 59 * len(languages)
        versions = set()
        for lang in languages:
            query, phrase = STAGED[lang]
            result = registry.search(workspace, query, "default")
            assert isinstance(result, QueryResult)
            assert result.status == "success"
            (item,) = [
                hit
                for hit in result.context
                if phrase in hit.text and "`git diff --staged`" in hit.text
            ]
            assert read_evidence(workspace, item.evidence_id, None) == item
            original = (CORPUS / lang / "git-diff.md").read_text(encoding="utf-8")
            assert (
                "".join(span.read(original) for span in item.source_ranges) == item.text
            )
            versions.add(item.document_version_id)
        assert len(versions) == len(languages)
