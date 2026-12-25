import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from threading import Event

import yaml

from ..application.catalog import Catalog
from ..application.retrieval import read_evidence
from ..bootstrap import Registry, resolve_config
from ..bootstrap.showcase import stage_evaluation
from ..contracts import ContractError
from ..infrastructure.model_files import BGE_FILES


@dataclass(frozen=True)
class Example:
    query: str
    source_key: str
    expected: tuple[str, ...]


MICRO = (
    Example("超时重试次数", "guide.md", ("演示服务发生超时时最多重试两次。",)),
    Example("触发告警的条件", "ops.md", ("连续三次探测失败后触发告警。",)),
)


SHOWCASE = {
    "git": {
        "en": Example(
            "How do I show only staged changes with git diff?",
            "en/git-diff.md",
            ("git diff --staged",),
        ),
        "zh-CN": Example(
            "git diff 如何只显示已暂存的更改？",
            "zh-CN/git-diff.md",
            ("git diff --staged",),
        ),
        "ja": Example(
            "git diff でステージ済みの変更だけを表示するには？",
            "ja/git-diff.md",
            ("git diff --staged",),
        ),
    },
    "kubernetes": {
        "en": Example(
            "Which workload provides stable network identities and persistent storage across Pod rescheduling?",
            "en/controllers/statefulset.md",
            (
                "Stable, unique network identifiers.",
                "Stable, persistent storage.",
                "across Pod (re)scheduling",
            ),
        ),
        "zh-CN": Example(
            "Pod 重新调度之后还要保留稳定的网络标识和持久存储，该用哪种工作负载？",
            "zh-CN/controllers/statefulset.md",
            ("稳定的、唯一的网络标识符。", "稳定的、持久的存储。", "Pod 调度或重调度"),
        ),
        "ja": Example(
            "Pod が再スケジュールされても安定したネットワーク識別子と永続ストレージが必要な場合、どのワークロードを使いますか？",
            "ja/controllers/statefulset.md",
            (
                "安定した一意のネットワーク識別子",
                "安定した永続ストレージ",
                "または再スケジュール",
            ),
        ),
    },
}


@dataclass(frozen=True)
class Showcase:
    dataset: str
    lang: str

    def stage(self, workspace: Path) -> tuple[Path, tuple[Example, ...]]:
        corpus = workspace / "corpus"
        source = Path(__file__).parents[1] / "showcase" / self.dataset
        choices = SHOWCASE[self.dataset]
        languages = tuple(choices) if self.lang == "all" else (self.lang,)
        for language in languages:
            shutil.copytree(source / language, corpus / language)
        return corpus, tuple(choices[language] for language in languages)


def demo(showcase: Showcase | None) -> int:
    if missing := BGE_FILES.required(BGE_FILES.cache_path()):
        print(
            json.dumps(
                {
                    "code": "MODEL_UNAVAILABLE",
                    "safe_message": BGE_FILES.unavailable(missing),
                }
            )
        )
        return 1
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    parent = base.absolute() / "mcp-knowledge-hub"
    parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(mkdtemp(prefix="demo-", dir=parent))
    samples = Path(__file__).parents[1] / "samples"
    profile = yaml.safe_load((samples / "demo.yaml").read_text())
    profile["workspace"] = str(workspace)
    config_file = workspace / "config.yaml"
    config_file.write_text(yaml.safe_dump(profile))
    config = resolve_config(config_file, environ={})
    details = {}
    if showcase is None:
        corpus, examples = samples / "corpus", MICRO
    else:
        corpus, examples = showcase.stage(workspace)
        details["evaluation"] = stage_evaluation(
            workspace, showcase.dataset, showcase.lang
        )
    with Registry(config) as registry, registry.workspace() as store:
        ingest = registry.ingest(store, corpus, "demo")
        answers = []
        if ingest.status != "published":
            print(ingest.model_dump_json())
            return 1
        allowed = config.retrieval.allowed_collections
        catalog = Catalog(store.manifest, allowed, Event())
        for example in examples:
            result = registry.search(store, example.query, "demo")
            if isinstance(result, ContractError) or result.status != "success":
                print(result.model_dump_json())
                return 1
            hit = next(
                (
                    item
                    for item in result.context
                    if all(text in item.text for text in example.expected)
                    and catalog.source(item.evidence_id).document.source_key
                    == example.source_key
                ),
                None,
            )
            if hit is None:
                error = ContractError(
                    code="EVIDENCE_UNAVAILABLE",
                    stage="demo",
                    trace_id=result.trace_id,
                    retryable=False,
                    safe_message=f"Expected passage missing from {example.source_key}",
                )
                print(error.model_dump_json())
                return 1
            evidence = read_evidence(store, hit.evidence_id, allowed)
            if isinstance(evidence, ContractError):
                print(evidence.model_dump_json())
                return 1
            answers.append(
                {
                    "query": example.query,
                    "source_key": example.source_key,
                    "trace_id": result.trace_id,
                    "evidence": evidence.model_dump(mode="json"),
                }
            )
    print(
        json.dumps(
            {
                "workspace": str(workspace),
                "ingest": ingest.model_dump(mode="json"),
                "answers": answers,
                **details,
            },
            ensure_ascii=False,
        )
    )
    return 0
