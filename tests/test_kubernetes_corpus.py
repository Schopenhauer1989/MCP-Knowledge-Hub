import json
import shutil
from hashlib import sha256
from pathlib import Path

from mcp_knowledge_hub.application.retrieval import read_evidence
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import QueryResult
from mcp_knowledge_hub.plugins.loaders import Loader

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "src/mcp_knowledge_hub/showcase/kubernetes"


def test_kubernetes_manifest_identifies_the_same_twenty_topics_in_three_languages():
    manifest = json.loads((CORPUS / "manifest.json").read_bytes())
    assert manifest["repository"] == "https://github.com/kubernetes/website"
    assert manifest["commit"] == "6328c9c8f33fb88f1aad816bc9e4911da9f3678b"
    assert manifest["license"] == "CC BY 4.0"
    notice = (CORPUS / "NOTICE.txt").read_text()
    assert "The Kubernetes Authors" in notice
    assert "https://creativecommons.org/licenses/by/4.0/" in notice
    assert f"{manifest['repository']}/blob/{manifest['commit']}/" in notice
    files = manifest["files"]
    assert len(files) == 60
    topics = {file["path"].split("/", 1)[1] for file in files}
    assert len(topics) == 20
    paths = {f"{lang}/{name}" for lang in ("en", "zh-CN", "ja") for name in topics}
    assert paths == {file["path"] for file in files}
    assert paths == {
        path.relative_to(CORPUS).as_posix() for path in CORPUS.rglob("*.md")
    }
    for file in files:
        lang, name = file["path"].split("/", 1)
        assert (
            file["source"] == f"content/{lang.lower()}/docs/concepts/workloads/{name}"
        )
        assert len(bytes.fromhex(file["source_sha256"])) == 32
        assert (
            file["sha256"] == sha256((CORPUS / file["path"]).read_bytes()).hexdigest()
        )


def test_kubernetes_pages_keep_visible_content_and_localized_sections():
    for path in CORPUS.rglob("*.md"):
        body = path.read_text(encoding="utf-8")
        assert body.startswith("# "), path
        for marker in (
            "<!--",
            "-->",
            "{{<",
            "{{%",
            "{#",
            "content_type:",
            "api_metadata:",
        ):
            assert marker not in body, path

    zh = CORPUS / "zh-CN"
    overview = (zh / "_index.md").read_text()
    assert overview.startswith("# 工作负载\n")
    assert "无论你的负载是由单个组件还是由多个一同工作的组件构成" in overview
    assert "Whether your workload" not in overview
    assert (
        "如果你正在编辑这部分内容" not in (zh / "pods/init-containers.md").read_text()
    )
    assert "DaemonSet Pod 适用的容忍度" in (zh / "controllers/daemonset.md").read_text()
    assert "## 回滚 Deployment\n" in (zh / "controllers/deployment.md").read_text()
    assert (
        "### 過去のリビジョンにロールバックする\n"
        in (CORPUS / "ja/controllers/deployment.md").read_text()
    )


def test_kubernetes_ingest_reads_localized_commands_and_tables(tmp_path):
    source = tmp_path / "workloads"
    samples = {
        "ja/controllers/deployment.md": (
            "kubectl rollout undo deployment.v1.apps/nginx-deployment --to-revision=2",
            "過去のリビジョンにロールバックする",
            "code",
        ),
        "zh-CN/controllers/daemonset.md": (
            "node.kubernetes.io/unreachable",
            "污点和容忍度",
            "table",
        ),
        "en/controllers/job.md": (
            "kubectl describe job pi",
            "Running an example Job",
            "code",
        ),
    }
    for path in samples:
        (source / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORPUS / path, source / path)
    loader = Loader(collection_id="demo", source_root=source)
    config = resolve_config(
        ROOT / "examples/config/test.yaml",
        environ={},
        cli={
            "profile": "local",
            "retrieval": {
                "routes": [{"provider": "bm25", "top_k": 30, "timeout_ms": 3000}]
            },
        },
    )
    with Registry(config) as registry, registry.workspace() as workspace:
        report = registry.ingest(workspace, source, "demo")
        assert report.status == "published"
        assert report.loaded == len(samples)
        for path, (query, heading, kind) in samples.items():
            _, version = loader.load(path)
            assert version.normalized_text == (CORPUS / path).read_text()
            assert any(
                block.kind == kind
                and block.heading_path[-1] == heading
                and query in block.range.read(version.normalized_text)
                for block in version.blocks
            )
            result = registry.search(workspace, query, "demo")
            assert isinstance(result, QueryResult)
            item = next(item for item in result.context if query in item.text)
            assert read_evidence(workspace, item.evidence_id, None) == item
            item.verify_source(version)
