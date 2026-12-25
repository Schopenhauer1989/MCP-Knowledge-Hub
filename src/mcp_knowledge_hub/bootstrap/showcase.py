import json
from pathlib import Path


def stage_evaluation(workspace: Path, dataset: str, lang: str):
    source = Path(__file__).parents[1] / "showcase" / dataset / "evaluation"
    questions = workspace / f"{dataset}.{lang}.jsonl"
    manifest = questions.with_suffix(".manifest.json")
    aliases = {}
    with questions.open("xb") as output:
        for group in sorted(source.glob("*.jsonl")):
            entries = json.loads(group.with_suffix(".manifest.json").read_bytes())
            for alias, entry in entries.items():
                if aliases.setdefault(alias, entry) != entry:
                    raise ValueError("conflicting showcase alias")
            output.write(group.read_bytes().rstrip(b"\n") + b"\n")
    manifest.write_text(json.dumps(aliases, indent=2) + "\n", encoding="utf-8")
    return {
        "questions": str(questions),
        "manifest": str(manifest),
        "dataset": dataset,
        "lang": lang,
        "command": "knowledge-hub evaluate --showcase tuning",
    }
