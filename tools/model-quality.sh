set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
root=$PWD
hub=$root/.venv/bin/knowledge-hub
cd "$work"
cp "$root/examples/config/local.yaml" config.yaml
"$hub" ingest "$root/examples/corpus" --collection demo >/dev/null
args=(evaluate --dataset "$root/examples/cases.jsonl" --manifest "$root/examples/manifest.json" --collection demo)
"$hub" "${args[@]}" --variant-id control > base.json
MKH__RETRIEVAL__CONTEXT__MAX_TOKENS=32 "$hub" "${args[@]}" --variant-id short --baseline base.json --variable retrieval.context.max_tokens > short.json
python3 - <<'PY'
import json
with open("short.json") as report:
    metric = json.load(report)["comparison"]["metrics"]["custom.context.evidence.hit_rate"]
print("BGE Dense, context budget reduced to 32 tokens, evidence hit rate")
for key in ("baseline", "current", "delta", "unit", "common"):
    print(f"- {key}: {metric[key]}")
PY
