import json
import os
from pathlib import Path
from tempfile import mkdtemp

import yaml

from ..application.retrieval import read_evidence
from ..bootstrap import Registry, resolve_config
from ..contracts import ContractError
from ..infrastructure.model_files import BGE_FILES


def demo() -> int:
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
    with Registry(config) as registry, registry.workspace() as store:
        ingest = registry.ingest(store, samples / "corpus", "demo")
        answers = []
        if ingest.status != "published":
            print(ingest.model_dump_json())
            return 1
        for query in ("超时重试次数", "触发告警的条件"):
            result = registry.search(store, query, "demo")
            if (
                isinstance(result, ContractError)
                or result.status != "success"
                or not result.context
            ):
                print(result.model_dump_json())
                return 1
            evidence = read_evidence(
                store,
                result.context[0].evidence_id,
                config.retrieval.allowed_collections,
            )
            if isinstance(evidence, ContractError):
                print(evidence.model_dump_json())
                return 1
            answers.append(
                {
                    "query": query,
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
            },
            ensure_ascii=False,
        )
    )
    return 0
