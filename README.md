[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**Your local knowledge base for AI assistants.**

Turn your documents into a searchable knowledge base, connect it to AI assistants through MCP, and trace every retrieval back to its source.

## What can you look up?

| Try it with | Follow the evidence |
| --- | --- |
| Local technical docs | [Find a Git command](#quick-start) or check which Kubernetes controller fits your workload. |
| Personal notes | [Build a library](#your-own-library) and verify the retry limit after restarting. |
| AI coding assistant | [Ask Codex](#connect-codex) to justify a command with the original passage. |
| LLM Wiki | [Check a draft](#llm-wiki) against your sources before publishing it. |
| RAG engineering | [Diagnose a miss](#diagnose-a-miss) and compare retrieval settings on the same questions. |

## Dashboard preview

What would go into the next commit? Follow one search in the [installed Dashboard](#full-experience) from the Git page to the exact lines that explain `git diff --staged`.

| [1. Knowledge Base](docs/screenshots/en-library.png) | [2. Search results](docs/screenshots/en-results.png) |
| --- | --- |
| ![Knowledge Base with the indexed version of en/git-diff.md in demo.](docs/screenshots/en-library.png) | ![Playground returns the Git command for staged changes and a link to the search Trace.](docs/screenshots/en-results.png) |

| [3. Trace](docs/screenshots/en-trace.png) | [4. Citation](docs/screenshots/en-source.png) |
| --- | --- |
| ![The same Trace shows time spent on vector search, BM25, fusion and context selection.](docs/screenshots/en-trace.png) | ![An expanded citation shows the document version, character ranges and original English command example.](docs/screenshots/en-source.png) |

## Quick Start

Start each path at the root of this source checkout in Bash without `MKH__` overrides. This is a candidate build. Installation tests covered Linux x86_64 (Ubuntu on WSL2) and Chromium. Native Windows, macOS, ARM and other browsers are untested.

Allow network access for the initial dependencies, builds and local embedding model. Once prepared, search runs offline without a generative model, Agent, Codex or API key.

Use uv and Python 3.13. This source install includes the CLI and MCP server. The Dashboard requires a separate build.

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
```

Look for `"required": []`. Search the 59 English [tldr Git pages](src/mcp_knowledge_hub/showcase/git/NOTICE.txt) included in the package.

```bash
sample=$(mktemp)
knowledge-hub demo --dataset git --lang en | tee "$sample"
```

Check for `published`, then look in `answers` for **How do I show only staged changes with git diff?** In `en/git-diff.md`, “Show only staged (added, but not yet committed) changes” precedes `git diff --staged`. Plain `git diff` shows unstaged changes.

Each Demo creates a new `workspace`. Save the path. In this shell, reopen the citation and inspect the search Trace. Match `document_version_id`, `source_ranges` and `text` with the Demo evidence. Expect the same `trace_id` followed by `success`. Use `knowledge-hub trace show ID` for the full Trace.

```bash
workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
cd "$workspace"
python - "$sample" <<'PY'
import json, subprocess, sys
for answer in json.load(open(sys.argv[1]))["answers"]:
    subprocess.run(["knowledge-hub", "read", answer["evidence"]["evidence_id"]], check=True)
    trace = json.loads(subprocess.check_output(["knowledge-hub", "trace", "show", answer["trace_id"]]))
    print(trace["trace_id"], trace["status"])
PY
```

For a longer example, replace the Demo command above with `knowledge-hub demo --dataset kubernetes --lang en | tee "$sample"` and repeat the check. **Which workload provides stable network identities and persistent storage across Pod rescheduling?** Look for **StatefulSet** in `en/controllers/statefulset.md`. Find “Stable, unique network identifiers” and “Stable, persistent storage”, then check what “stable” means when a Pod is rescheduled.

Both snapshots ship with the package. Citations refer to the bundled pages, including the [cleaned Kubernetes v1.34 Workloads docs](src/mcp_knowledge_hub/showcase/kubernetes/NOTICE.txt) (20 per language). With no flags, `demo` selects English Git. Set `--lang` to `en`, `zh-CN` or `ja` for a single language, or `all` for a mixed collection.

## Full Experience

Choose one route in a fresh Bash at the repository root. Use a trusted machine and network. The Dashboard can manage local data. Only publish the loopback port.

### Docker

Use Docker on Linux as a non-root user, with Python 3 to read the Demo output. Build locally with your user ID so the container can prepare the model in your cache. After setup, mount that cache read-only.

```bash
image=$(docker build -q --build-arg HUB_UID="$(id -u)" .)
cache="$HOME/.cache/mcp-knowledge-hub"
mkdir -p "$cache"
mount="$cache:/home/hub/.cache/mcp-knowledge-hub"
docker run --rm -v "$mount" "$image" prepare-model --download
volume=$(docker volume create)
hub=(docker run --rm -v "$mount:ro" -v "$volume:/data")
sample=$(mktemp)
"${hub[@]}" "$image" demo --dataset git --lang en | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

Keep the printed volume name and container path. To reopen, reuse them as `volume` and `workspace` with the same mounts and start command.

### Wheel

Use Python 3.13, uv, GNU Make, Node 22 and [the pinned pnpm version](frontend/package.json). Start with a clean `dist` directory. Build the interface and install the wheel outside the checkout.

```bash
make wheel
app=$(mktemp -d "$HOME/hub-app-XXXXXXXX")
cp dist/mcp_knowledge_hub-*.whl "$app/"
cd "$app"
uv venv --python 3.13
source .venv/bin/activate
uv pip install mcp_knowledge_hub-*.whl
knowledge-hub prepare-model --download
knowledge-hub demo --dataset git --lang en | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### Verify a search

Open <http://127.0.0.1:18008/>. The sidebar starts in English and remembers your language selection. The language selector changes labels while preserving the query, Trace and original evidence.

1. In **Knowledge Base**, select `demo`, then `git-diff.md`. Check the source is `en/git-diff.md` and note its **Version**.
2. In **Playground**, select `demo`, enter `How do I show only staged changes with git diff?` and click **Run search**. Find `git diff --staged` and note its position among the returned passages.
3. Follow **Trace** next to **Search results**. Match the ID in the link to the one in the header. Every search has its own ID, including the CLI search.
4. Scroll to **Context**. Expand **Context citation** with the same number. Compare **Document version** and the `[start, end)` character ranges with the evidence printed when starting this workspace. Switch languages with the citation open. The command and its explanation should stay in English.

Stop with Ctrl+C. For the wheel, restart from the same `workspace` with the installed environment active.

## Diagnose a miss

If the command is missing, check **Candidate ranking** in that Trace. Did either vector search or BM25 find the page? Did its rank drop after fusion? Did the final context exclude or truncate it? A successful search only confirms that the operation ran. Check the cited text for each required fact.

For a controlled comparison, keep the index and tuning questions fixed. Change one setting, then compare both Traces for each question alongside coverage and latency. Save independent questions for the final check. These walkthrough queries were chosen for reliable hits. They cannot predict overall retrieval quality.

## Your own library

Use the source checkout after Quick Start. In a fresh Bash at the repository root, create a new directory for a single UTF-8 note. If `~/my-hub` already exists, stop and choose a new name throughout. The [local configuration](examples/config/local.yaml) keeps the Chroma index in `data/local` under the configuration directory. Keep that workspace separate from the source folder `notes`. The in-memory index from `init` lasts only one process.

```bash
source .venv/bin/activate
(
  set -e
  mkdir "$HOME/my-hub"
  cp examples/config/local.yaml "$HOME/my-hub/config.yaml"
  cd "$HOME/my-hub"
  mkdir notes
  printf '%s\n' 'After a timeout, retry at most twice.' > notes/network.md
  knowledge-hub ingest notes
)
```

After `published`, search the `default` collection and read the first citation. Then close the shell, open a new one at the repository root and repeat **only this block**. Look for the same sentence, version and source ranges both times. The single-note example checks reproducibility with the selected model. It doesn't measure cross-language retrieval quality.

```bash
source .venv/bin/activate
cd "$HOME/my-hub"
knowledge-hub search "How many retries are allowed after a timeout?" --collection default | tee result.json
ref=$(python -c 'import json; print(json.load(open("result.json"))["context"][0]["evidence_id"])')
knowledge-hub read "$ref"
```

### Update and sync

Edit `notes/network.md` and rerun `knowledge-hub ingest notes` from `~/my-hub`. Keep the same source directory. Ingest keeps documents missing from disk. To see what a full sync would remove, preview first.

```bash
knowledge-hub sync notes --dry-run
```

Check `scan_complete` and every path in `changes.missing`. Only when the scan is complete and those deletions are intended, run `knowledge-hub sync notes`. It scans again. An empty folder can remove every document from this source and revoke all their past citations.

## Connect Codex

Start with the public Demo. Codex CLI requires sign-in and may send queries and retrieved passages to its model, which can incur charges. Check permission before sharing personal data. Local searches keep the index and Trace history in the workspace. Protect it, your notes and `result.json` as private files.

For a minimal Stdio connection, add this section to the Codex user configuration (normally `~/.codex/config.toml`) after replacing both paths. Use the absolute path from `command -v knowledge-hub` in the activated environment and the Git Demo’s local `workspace` directory containing `config.yaml`. Restart Codex after changing the configuration.

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> Search the `demo` collection for “How do I show only staged changes with git diff?” Read the cited source. Give the command, quote its description and include the document version and search `trace_id`. Flag missing evidence.

Verify the command and description against `en/git-diff.md`. After disconnecting, use `knowledge-hub trace show ID` in the same workspace. Previous tests covered Codex CLI 0.179.0 over Stdio and Streamable HTTP with the original Chinese manuals. This Git task and the Wiki workflow below are examples.

## LLM Wiki

Keep original notes in `notes` and Wiki drafts outside it. After checking permission to share those notes, change `cwd` to the absolute path of `~/my-hub` and restart the client. Ask it to search `default` for the retry limit and draft a Wiki entry with a quote, document version and citation ID. Disconnect the client and check the citation with `knowledge-hub read ID` from `~/my-hub`. Leave unsupported claims open for review.

The Hub's MCP tools are read-only. Review edits and publish through your Wiki's own permissions. After updating your notes, reimport them and verify the citations again.

## Optional features

- Change models or combine vector search with keyword search. Optional `zh` and `ja` dependencies provide additional tokenizers. The walkthrough needs neither.
- For generated answers, configure a model provider. For follow-up retrieval, the `agent` extra installs `mcp-knowledge-hub-agent`. Review what the provider will receive before enabling it.
- Evaluate your own labeled JSONL with `knowledge-hub evaluate --dataset PATH`. Automatic recommendations, configuration changes and rollback are future work.

## Troubleshooting

Run `knowledge-hub doctor` in the directory containing `config.yaml`.

| Symptom | Next step |
| --- | --- |
| Missing model | Run `knowledge-hub prepare-model --download` with the same CLI and user, then `knowledge-hub prepare-model --check`. For offline use, copy the entire model revision directory to the `cache` path shown by `knowledge-hub prepare-model`. |
| `BUSY` | Stop the server and disconnect MCP clients using that workspace before importing. |
| Dashboard won't open | Check the printed port, launch from the Demo workspace and use the Docker or wheel build. |
| No hits | Verify the import says `published`, select `demo` for the bundled pages or `default` for your note, and retry the exact sample query. |
