[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**Your local knowledge base for AI assistants.**

Turn your documents into a searchable knowledge base, connect it to AI assistants through MCP, and trace every retrieval back to its source.

| Start here | What you'll do |
| --- | --- |
| [Quick Start](#quick-start) | Search two manuals from the command line and verify both passages. |
| [Full Experience](#full-experience) | Build the Dashboard with Docker or a wheel and follow a search to its source. |

![Knowledge Base shows guide.md and ops.md in demo, with the indexed version of guide.md selected.](docs/screenshots/en-library.png)

Store and search documents locally. Check the exact version and passage behind each citation, or inspect a Trace to see how it ranked. You can change models and combine vector and keyword search.

Start each path at the root of this source checkout in Bash without `MKH__` overrides. This is a candidate build. [Installation tests](docs/verification/M6-07.md) covered Linux x86_64 (Ubuntu on WSL2) and Chromium. Native Windows, macOS, ARM and other browsers are untested.

Allow network access for the initial dependencies, builds and local embedding model. Once prepared, search runs offline without a generative model, Agent, Codex or API key.

## Quick Start

Use uv and Python 3.13. This source install includes the CLI and MCP server. The Dashboard requires a separate build.

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
sample=$(mktemp)
knowledge-hub demo | tee "$sample"
```

Look for `"required": []` in the model check and `published` in the Demo. Each run creates a new `workspace`. Keep this path for later. Check both entries in `answers` against the Chinese manuals.

| Query | Original passage | Meaning |
| --- | --- | --- |
| 超时重试次数 | 演示服务发生超时时最多重试两次。 | At most two retries after a timeout. |
| 触发告警的条件 | 连续三次探测失败后触发告警。 | Three consecutive failed probes trigger an alert. |

In the same shell, use each answer's `evidence.evidence_id` to read the passage and `trace_id` to inspect the search. Compare `text` and `document_version_id` with the Demo. Both Traces should show `success`.

```bash
workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
cd "$workspace"
python - "$sample" <<'PY'
import json, subprocess, sys
for answer in json.load(open(sys.argv[1]))["answers"]:
    subprocess.run(["knowledge-hub", "read", answer["evidence"]["evidence_id"]], check=True)
    subprocess.run(["knowledge-hub", "trace", "show", answer["trace_id"]], check=True)
PY
```

## Full Experience

Choose one route in a fresh shell. Use a trusted machine and network. The Dashboard can manage local data. Only publish the loopback port.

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
"${hub[@]}" "$image" demo | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

Keep the printed volume name and container path. To reopen, reuse them as `volume` and `workspace` with the same mounts and start command. See [container storage](docs/14-deployment.md#容器与持久卷).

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
knowledge-hub demo | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### Verify a search

Open <http://127.0.0.1:18008/> while the server runs. In **Knowledge Base**, filter by `demo` and select `guide.md`. Note its **Version**, as in the preview above.

In **Playground**, select `demo`, enter `超时重试次数` and click **Run search**.

![The first result for 超时重试次数 in demo is the connection section of the user guide. The Trace link is on the right.](docs/screenshots/en-results.png)

Follow **Trace** beside **Search results**. Check that the ID at the top matches the link you opened. Each search gets its own ID.

![Trace details for the same search show successful vector search, BM25 search, fusion and context selection.](docs/screenshots/en-trace.png)

Scroll down to **Context** and expand **Context citation #1**. Match **Document version** to the version of `guide.md` you noted. The original Chinese passage confirms a maximum of two retries on timeout.

![The first citation shows the guide version, source ranges and the sentence 演示服务发生超时时最多重试两次。](docs/screenshots/en-source.png)

Stop with Ctrl+C. For the wheel, restart from the same `workspace` with the wheel environment active.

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

Check `scan_complete` and every path in `changes.missing`. Only when the scan is complete and those deletions are intended, run `knowledge-hub sync notes`. It [scans again](docs/05-ingestion.md#缓存失效与同步). An empty folder can remove every document from this source and revoke all their past citations.

## Connect Codex

Start with the public Demo. Codex CLI requires sign-in and may send queries and retrieved passages to its model, which can incur charges. Check permission before sharing personal data. Local searches keep the index and Trace history in the workspace. Protect it, your notes and `result.json` as private files.

For a minimal Stdio connection, add this section to the Codex user configuration (normally `~/.codex/config.toml`) after replacing both paths. Use the absolute path from `command -v knowledge-hub` in the activated environment and the Demo's `workspace` containing `config.yaml`. Restart Codex after changing the configuration.

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> Search the `demo` collection for `超时重试次数` and `触发告警的条件`. Read back each source. Report the retry limit and alert condition with the original Chinese passages and each search's `trace_id`.

Check the quotes against the table above. Run `knowledge-hub trace show ID` in that workspace with each returned ID. For your own notes, switch `cwd` to the absolute path of `~/my-hub` and ask for `default`. See [session-only setup](docs/15-external-skill.md#仅本次连接) and [tested Codex CLI 0.179.0 configurations](docs/verification/M6-08-clients.md). Those results apply only to the listed candidate builds and transports.

## Optional features

- [Configure a generative model](docs/07-agent-runtime.md#basic-rag) for answers and [enable the Agent](docs/07-agent-runtime.md#启用有界问答) for follow-up retrieval. Review provider settings before sending evidence.
- [Evaluate retrieval](docs/09-evaluation.md#对照流程) on labeled JSONL questions using `knowledge-hub evaluate --dataset PATH`. Compare evidence coverage and latency across runs. The fixture scoring script is for development only.

## Troubleshooting

Run `knowledge-hub doctor` in the directory containing `config.yaml`. More [deployment and diagnostics](docs/14-deployment.md) details are available in Chinese.

| Symptom | Next step |
| --- | --- |
| Missing model | Run `knowledge-hub prepare-model --download` with the same CLI and user, then `knowledge-hub prepare-model --check`. For an offline machine, [copy the cache](docs/14-deployment.md#本地向量模型). |
| `BUSY` | Stop the server and disconnect MCP clients using that workspace before importing. |
| Dashboard won't open | Check the printed port, launch from the Demo workspace and use the Docker or wheel build. |
| No hits | Verify the import says `published`, select `demo` for the manuals or `default` for your note, and retry the exact sample query. |

---

[Developer guide (Chinese)](DEVELOPMENT.md) · Project status, specifications, offline handbook and sample scoring.
