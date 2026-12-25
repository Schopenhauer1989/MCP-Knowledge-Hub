from dataclasses import dataclass
from pathlib import Path

SHOWCASE_ROOT = Path(__file__).parent


@dataclass(frozen=True)
class Example:
    query: str
    source_key: str
    expected: tuple[str, ...]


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


DEFAULT_DATASET = "git"
DEFAULT_LANGUAGE = "en"
DATASETS = tuple(SHOWCASE)
LANGUAGES = tuple(SHOWCASE[DEFAULT_DATASET])
