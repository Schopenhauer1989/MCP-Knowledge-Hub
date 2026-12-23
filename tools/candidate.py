import json
import sys
from fnmatch import fnmatchcase
from pathlib import Path

MAKE_GATES = {
    "check": "Static checks and offline tests",
    "check-optional-install": "Optional isolation",
    "check-tokenizers": "Tokenizers",
    "check-embedding-offline": "Offline models and AC04",
}
GATES = (
    *MAKE_GATES.values(),
    "Dashboard contracts",
    "Prepare and validate pinned model artifacts",
    "Regression and MCP transports",
    "Chromium",
    "Wheels",
    "Image",
    "AC19 review",
    "Clean wheel",
    "Docker recovery",
)


def main():
    (job,) = [item for item in json.load(sys.stdin)["jobs"] if item["name"] == "check"]
    _, sha, run, attempt = sys.argv
    for field, value in {
        "head_sha": sha,
        "head_branch": "integration/m6-release",
        "run_id": int(run),
        "run_attempt": int(attempt),
        "conclusion": "success",
    }.items():
        if job[field] != value:
            sys.exit(f"{field}: expected {value}")
    for required in GATES:
        outcomes = [
            step["conclusion"] for step in job["steps"] if step["name"] == required
        ]
        if outcomes != ["success"]:
            sys.exit(f"{required}: {outcomes or 'missing'}")

    manifest = Path("tools/candidate.sha256").read_text()
    paths = [line.split("  ")[1] for line in manifest.splitlines()]
    for expected in (
        "dist/mcp_knowledge_hub-*.whl",
        "dist/optional/mcp_knowledge_hub_agent-*.whl",
        "uv.lock",
        "examples/skills/knowledge-hub/SKILL.md",
        "docs/verification/M6-08-clients.md",
        "docs/verification/M6-08-clients.json",
        "docs/verification/M3-live.md",
        "planning/acceptance-criteria.md",
    ):
        if sum(fnmatchcase(path, expected) for path in paths) != 1:
            sys.exit(f"expected one reviewed {expected}")

    print("## M6 候选工程检查通过，未授权发布")
    print(f"版本 `{sha}` · [Actions {run} 第 {attempt} 次]({job['html_url']})")
    print("\n```text")
    print(manifest, end="")
    print("```")


if __name__ == "__main__":
    main()
