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

Quick Start uses reliable hits. How much evidence do we actually get across a set of questions? Try the two comparisons below in the activated CLI. Use only the tuning split. Keep the independent acceptance questions for a final check.

### Run a pair

Run once with `dataset=git`, then again with `dataset=kubernetes`. Save both printed paths. Use `cd` to enter each workspace for the checks below. Each pair reuses one index and the same questions. Check the defaults in `config.yaml`. The environment variable changes one setting for one command. `--variable` declares the change. Nothing updates your saved configuration.

```bash
dataset=git
lang=en
(
  set -e
  sample=$(mktemp)
  knowledge-hub demo --dataset "$dataset" --lang "$lang" > "$sample"
  workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
  cd "$workspace"
  pwd
  knowledge-hub evaluate --showcase tuning --variant-id control > base.json
  case "$dataset" in
    git)
      MKH__RETRIEVAL__FUSION__RANK_CONSTANT=1 knowledge-hub evaluate --showcase tuning \
        --variant-id rrf1 --baseline base.json --variable retrieval.fusion.rank_constant > trial.json ;;
    kubernetes)
      MKH__RETRIEVAL__CONTEXT__MAX_TOKENS=512 knowledge-hub evaluate --showcase tuning \
        --variant-id short --baseline base.json --variable retrieval.context.max_tokens > trial.json ;;
  esac
)
```

### What changed in English?

| Final context | Git · RRF constant 60 → 1 | Kubernetes · token budget 4096 → 512 |
| --- | --- | --- |
| MRR | 0.833 → 0.875 | 0.688 → 0.656 |
| Hit (questions) | 16 → 16 | 12 → 11 |
| Full Hit (questions) | 15 → 16 | 11 → 6 |
| Recall | 96.88% → 100% | 71.88% → 55% |
| Evidence coverage | 96.88% → 100% | 71.88% → 55% |
| Total context tokens | 32,119 → 31,119 | 36,434 → 10,240 |
| Request P99 (ms) | 293 → 298 | 350 → 348 |

All 20 requests per run succeeded. Quality uses the same 16 positives, four each for exact terms, paraphrases, contrasts and multi-evidence questions. A target needs its entire annotated span. Hit requires at least one target. Full Hit requires all of them. MRR averages the reciprocal rank of the first hit (zero for a miss). Recall averages the fraction of targets hit per question. Coverage gives partial credit for visible characters. Four unanswerable questions count toward cost only. Retrieval alone gives no refusal score.

Git's reciprocal rank rose on one exact and one multi-evidence question and fell on another multi-evidence question. Shorter Kubernetes contexts lost five full hits (one exact, one contrast, three multi-evidence) and gained none. Other cases stayed level on those measures.

### Follow both Traces

Check `trial.json` against `base.json`. Expect matching `snapshot_id` and `dataset_hash`, only the declared path in `comparison.changed`, and empty `comparison.incompatible` and `comparison.excluded`. Check `issues`, `quality_exclusions`, case status and `comparison.new_failures` separately. Execution failures and incompatible runs cannot establish a ranking loss.

Skip incompatible metrics and null deltas. Use only each metric's paired `cases` and `common` count under `comparison.metrics`. Look for `custom.context.evidence.*` and `custom.request.latency_p99_ms`. Sum `cases[id].tokens_used` in each report over the paired latency IDs. Group by `showcase.groups[].ids`. This extracts one paired row and finds the BM25 chunk overlapping the target in each run.

```bash
python - <<'PY'
import json
r = json.load(open("trial.json"))
case, i = ("history-08-en", 0) if r["showcase"]["dataset"] == "git" else ("updates-07-en", -1)
metric = r["comparison"]["metrics"]["custom.context.evidence.recall"]
row = next(x for x in metric["cases"] if x["case_id"] == case)
print(row)
target = r["showcase"]["targets"][case]["evidence"][i]
print(target)
for name in ("base", "trial"):
    hits = json.load(open(name + ".json"))["cases"][case]["stages"]["bm25"]["hits"]
    for h in hits:
        if h["document_version_id"] == target["document_version_id"] and any(
            s["start"] < target["end_char"] and s["end"] > target["start_char"]
            for s in h["source_ranges"]
        ):
            print(name, h["chunks"][0]["chunk_id"])
PY
```

Use `baseline_trace_id` with the base chunk, then `trace_id` with the trial chunk. Substitute your IDs.

```bash
knowledge-hub trace show TRACE_ID
knowledge-hub trace show TRACE_ID --chunk-id CHUNK_ID
knowledge-hub read EVIDENCE_ID
```

Read `stages.bm25.reference.evidence_id` for the original chunk, then `stages.context.reference.evidence_id` if present. Match the document version and union of visible `source_ranges` against the target's half-open character interval. Inspect `events[].fusion` for route contributions and `events[].context.hits` for truncation. No reranker ran. If neither route returned a matching chunk, the Trace only establishes a miss within the cutoffs.

- **Git · `history-08-en`** asks for merged branches and a commit count. Both runs put `git for-each-ref --merged HEAD refs/heads/` first in BM25 and outside the dense top 30. RRF adds `1/(constant + rank)` per returning route. With 60, this single vote ranked 23rd and missed the fusion cutoff of 20. With 1, it ranked second in fusion and context, exposing `[364,409)` around the target `[365,407)`. The `git rev-list` count moved from first to third. Both facts now appear, but reciprocal rank fell from 1 to ½.
- **Kubernetes · `updates-07-en`** asks whether a stalled Deployment rolls back automatically. Dense rank 13, BM25 rank 2 and fusion rank 4 stayed fixed. The merged group was first both times. With 4096 tokens, `[39963,40239)` included “Kubernetes takes no action” in the target `[39972,40103)`. With 512, `max_tokens` cut the group at 39961. Four of five facts survived. A rank alone can hide this loss.

The table shows one offline run per setting. A repeat in fresh workspaces reproduced both examples, but Git MRR was 0.865 → 0.906.

We used wheel 0.1.0, Ubuntu 22.04 on WSL2, i7-14650HX, RAM-backed workspace, Python 3.13.14, Chroma 1.5.9, Xenova/bge-small-zh-v1.5 revision `75c43b069aac4d136ba6bc1122f995fedcfd2781`. Dense and BM25 each return up to 30 chunks, fusion 20, context five groups. No query cache or warmup, concurrency one. At 20 requests P99 is the slowest request. Rankings and timing can vary. This small sample cannot establish a general gain.

## Turn a miss into a regression check

In either comparison workspace above, run `knowledge-hub diagnose trial.json` to find incomplete cases. Add `--case-id updates-07-en` in Kubernetes to inspect the rollback passage. Compare with `knowledge-hub diagnose base.json --case-id updates-07-en`. Check visible ranges even when ranks agree.

Use the English Git Demo and the tuning question `history-08-en`. **For my release notes, how can I list local branches merged into HEAD and count commits since tag v2.0?** Set Top-K to 1 to leave room for just one result. Look for `git for-each-ref --merged HEAD refs/heads/` in `git-for-each-ref.md` (A) and `git rev-list {{tag_name}}..HEAD --count` in `git-rev-list.md` (B). The steps below assume A is missing. If your ranking differs, mark the actual omission.

Choose either route. Both use the same local workspace. Stop the server before using the CLI there. No generation or Agent is needed. **Saving feedback leaves out the query.** You can stop after diagnosing the original search.

### Dashboard

1. In **Playground**, select `demo`, enter the question above, set Top-K to 1 and **Run search**. Open **Search feedback** → **Missing evidence**. Choose A from the search snapshot, highlight just the command, click **Add selection**, then **Save feedback** → **Diagnose**.
2. To retest, choose **Use for evaluation** → **Preview consent**. Check the question, filters and ranges before **Save for review**. From **Traces** → **Saved feedback** you can also supply a historical question manually. Leave unknown filters marked as unknown.
3. Under **Evaluation** → **Review questions**, select the candidate. Use **Edit question** to add the required command from B, then **Submit for review**. Read both passages, check **Verified this passage** for each and **Approve** only if they answer the question.
4. Open **Personal tuning set**, select this question in `demo`, set Top-K to 1 and **Evaluate tuning set**. In **Run diagnosis**, filter by the reported stage and click the question ID. Compare coverage of A and B in this new Trace. To save a separate copy, use **Preview export** → **Download JSONL**.

### CLI

In the Git Demo directory with the CLI active, replace `TRACE` with the returned `trace_id`.

```bash
query='For my release notes, how can I list local branches merged into HEAD and count commits since tag v2.0?'
MKH__RETRIEVAL__CONTEXT__TOP_K=1 knowledge-hub search "$query" --collection demo
knowledge-hub trace documents TRACE
```

Use each file’s `document_id` and `document_version_id` for `DOC_A VER_A` and `DOC_B VER_B`. Verify both commands before marking. Ranges count Unicode code points from zero and exclude the end. Use the returned `feedback_id` for `MARK`.

```bash
knowledge-hub trace select TRACE --range DOC_A VER_A 365 407 --range DOC_B VER_B 638 677
knowledge-hub feedback missing TRACE --range DOC_A VER_A 365 407
knowledge-hub feedback list --trace-id TRACE
knowledge-hub feedback diagnose MARK
```

Preview saving this public question. Here `{}` means no filters. Omit `filters` if unknown.

```bash
printf -v draft '{"query":"%s","filters":{}}' "$query"
knowledge-hub candidate from-feedback MARK <<< "$draft"
```

Only if you agree, use the preview’s `confirmation` for `TOKEN`. Take `ID` from `candidate_id`. The mark covers A alone. Add B to the question, keeping both versions.

```bash
knowledge-hub candidate from-feedback MARK --confirm TOKEN <<< "$draft"
knowledge-hub candidate show ID
knowledge-hub candidate review ID <<JSON
{"revision":1,"action":"edit","query":"$query","filters":{},"answerable":true,
 "ranges":[{"document_id":"DOC_A","document_version_id":"VER_A","start":365,"end":407},
           {"document_id":"DOC_B","document_version_id":"VER_B","start":638,"end":677}]}
JSON
knowledge-hub candidate show ID
```

Compare `originals` in order and check `candidate.revision` before approval. These commands assume a new question edited once. Look for it under `usable`.

```bash
knowledge-hub candidate review ID <<'JSON'
{"revision":2,"action":"approve","originals":["git for-each-ref --merged HEAD refs/heads/","git rev-list {{tag_name}}..HEAD --count"]}
JSON
knowledge-hub candidate tuning-set --collection demo
MKH__RETRIEVAL__CONTEXT__TOP_K=1 knowledge-hub evaluate --personal --collection demo --case-id ID > personal.json
knowledge-hub diagnose personal.json
knowledge-hub diagnose personal.json --case-id ID
```

Expect one incomplete positive case. The summary counts each once at the earliest confirmed failure across routes. Check `counts`, `incomplete`, `n_valid` and each passage. An irrelevant result alone cannot establish that the collection has no answer. Missing records limit diagnosis. A stage suggests what to inspect, without proving the cause or changing settings.

### Control what you keep and send

- Feedback stays local until deleted. Trace expiry limits replay. Approved questions can become unusable when evidence changes. Recheck no-answer cases when the searched scope changes.
- `knowledge-hub candidate export tuning.jsonl --collection demo --case-id ID` previews a private copy including the question, filters and evidence locations. To create it, repeat with `--confirm TOKEN` from that preview. Protect shell history, reports and downloads. Remove copies yourself.
- Run `knowledge-hub evaluate --dataset tuning.jsonl --collection demo` in the original workspace. Reloading requires its original feedback database to verify the signed rows. The collection and evidence are checked again.
- Before deleting a linked mark, choose **Withdraw source** in review or run `knowledge-hub candidate withdraw ID ID` for this single source. Check the impact before **Confirm withdrawal** or repeating with its own `--confirm TOKEN`. This deletes the question. A merged question may return to review. Separately use **Delete feedback** or `knowledge-hub feedback delete MARK`.

### Optional model-generated questions

For cached Ollama on the same loopback interface, update the matching keys in `config.yaml`. Keep the Demo’s existing embedding and vector store entries under `active` and `providers`. Use the actual model tag, revision, context size and supported capabilities. Restart the server for Dashboard changes.

```yaml
features: {generation: true, agent: false}
active: {llm: questions}
models:
  local: {name: "MODEL_TAG", revision: "REVISION"}
providers:
  llm:
    questions:
      provider: ollama
      model_ref: local
      endpoint: http://127.0.0.1:11434/v1
      capabilities: {structured_output: true}
      context_tokens: 4096
question_generation: {output_tokens: 512}
```

Under **Evaluation** → **Generate questions**, select a short public passage, language, question type and count. Choose **Preview generation**, or preview one keyword question from A in the CLI.

```bash
knowledge-hub candidate generate <<'JSON'
{"collection":"demo","selections":[{"document_id":"DOC_A","document_version_id":"VER_A","span":{"start":365,"end":407}}],
 "language":"en","kind":"keyword","count":1}
JSON
```

Check the model, endpoint, selections, batch count and outgoing messages each time. Only then choose **Start generation** or repeat the same input with `knowledge-hub candidate generate --confirm TOKEN`. Remote models require separate permission to send data (CLI `--allow-remote`) and may cost money. You cannot recall sent material. Inspect new candidates via **Review questions** or `knowledge-hub candidate list` and `knowledge-hub candidate show ID`. Verify evidence before approval.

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
