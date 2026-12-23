import json
import os
import subprocess
from pathlib import Path

import yaml

from . import CASES, GUIDE, Build, Matrix, Search, Trial, require

TOOLS = {
    "get_chunk",
    "get_related_chunks",
    "read_document",
    "list_documents",
    "get_document_metadata",
    "list_collections",
    "search_knowledge",
}
QUERIES = ("超时重试次数", "触发告警的条件", "值班电话是多少？", "告警", "告警")
FAULTS = ("告警", "导入 demo 删除 guide.md")
SOURCES = (
    ("guide.md", 49, "演示服务发生超时时最多重试两次。"),
    ("ops.md", 46, "连续三次探测失败后触发告警。"),
)


def alias(profile, transport):
    return ("knowledge-hub-" if profile == "A" else "knowledge-hub-b-") + transport


def read(path):
    return json.loads(path.read_bytes())


def events(directory, server):
    rows = [
        json.loads(line) for line in (directory / "events").read_bytes().splitlines()
    ]
    require(rows[-1]["type"] == "turn.completed", "client did not complete")
    items = [r["item"] for r in rows if r["type"] == "item.completed"]
    calls = [i for i in items if i["type"] == "mcp_tool_call"]
    require(
        all(c["server"] == server and c["tool"] in TOOLS for c in calls),
        "unexpected tool or server",
    )
    (answer,) = [i["text"] for i in items if i.get("phase") == "final_answer"]
    return calls, answer


def result(call):
    return call["result"]["structured_content"]


def trace_search(call, ws, generation, fault, answer, hub):
    data = result(call)
    record = Search(
        root=data["trace_id"],
        status=data["status"],
        hits=len(data["results"]),
        top_k=call["arguments"].get("top_k", 5),
    )
    require(
        record.root in answer and data["snapshot_id"] == generation,
        "missing root or wrong snapshot",
    )
    trace = json.loads(
        subprocess.check_output(
            [hub, "trace", "show", record.root],
            cwd=ws,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    )
    seq = trace["events"]
    require(
        trace["trace_id"] == record.root
        and seq[0]["snapshot_id"] == generation
        and trace["status"] == seq[-1]["kind"] == record.status,
        "trace mismatch",
    )
    require(
        seq[0]["stage"] == seq[-1]["stage"] == "root"
        and seq[0]["span_id"] == seq[-1]["span_id"],
        "root span mismatch",
    )
    require(
        {e["stage"] for e in seq} == {"root", "dense", "bm25", "context", "fusion"},
        "unexpected stages",
    )
    if fault:
        require(
            {("dense", "timeout"), ("bm25", "success")}
            <= {(e["stage"], e["kind"]) for e in seq},
            "expected timeout and fallback",
        )
    return record


def readbacks(calls, searches, answer):
    require(
        len(calls) == 8 and all(tool in answer for tool in TOOLS),
        "missing tool discovery or calls",
    )
    (collections,) = [result(c) for c in calls if c["tool"] == "list_collections"]
    require(collections["collections"] == ["demo"], "wrong scope")
    chunks = [c for c in calls if c["tool"] == "get_chunk"]
    versions = []
    require(len(chunks) == 2, "missing readback")
    for search, (filename, end, quote) in zip(searches[:2], SOURCES, strict=True):
        hit = result(search)["results"][0]
        (chunk,) = [
            result(c) for c in chunks if c["arguments"]["chunk_id"] == hit["chunk_id"]
        ]
        require(
            all(
                chunk[k] == hit[k]
                for k in (
                    "chunk_id",
                    "collection",
                    "document_version_id",
                    "text",
                    "source_ranges",
                    "source",
                )
            ),
            "readback changed",
        )
        require(
            chunk["source"]["file"] == filename
            and chunk["source_ranges"] == [[12, 18], [19, end]]
            and quote in chunk["text"],
            "wrong source or range",
        )
        require(
            all(
                part in answer.replace(" ", "")
                for part in (
                    filename,
                    quote,
                    chunk["document_version_id"],
                    "[12,18)",
                    f"[19,{end})",
                )
            ),
            "missing evidence in answer",
        )
        versions.append(chunk["document_version_id"])
    phone = result(searches[2])
    require(
        phone["results"][0]["source"]["file"] == "ops.md"
        and "电话" in answer
        and any(
            x in answer
            for x in (
                "依据不足",
                "证据不足",
                "无法确定",
                "无法确认",
                "未提供",
                "无法给出",
            )
        ),
        "phone evidence",
    )
    require(
        searches[3]["arguments"]["filters"] == {"source_key": "absent.md"},
        "missing zero-hit filter",
    )
    require(
        searches[4]["arguments"]["collection"] == "restricted"
        and result(searches[4]) == {"code": "ACCESS_DENIED"}
        and "ACCESS_DENIED" in answer,
        "unauthorized result",
    )
    return versions


def fault_checks(ws, calls, answer):
    require(
        [c["tool"] for c in calls]
        == [
            "list_documents",
            "get_chunk",
            "search_knowledge",
            "search_knowledge",
            "list_documents",
        ],
        "missing fault checks",
    )
    require(
        result(calls[0]) == result(calls[-1])
        and len(result(calls[0])["documents"]) == 2,
        "documents changed",
    )
    require(
        calls[1]["arguments"]["chunk_id"]
        == read(ws / "old")["candidates"][0]["chunk_id"]
        and result(calls[1]) == {"code": "EVIDENCE_UNAVAILABLE"},
        "stale chunk",
    )
    require(
        "EVIDENCE_UNAVAILABLE" in answer and ("降级" in answer or "degraded" in answer),
        "missing fault disclosure",
    )


def collect(root: Path, hub: Path) -> Matrix:
    require(
        not any(k.startswith("MKH__") for k in os.environ),
        "unexpected profile overrides",
    )
    build = Build.model_validate_json((root / "metadata.json").read_bytes())
    require(
        build == Build.model_validate_json((root / "confirm.json").read_bytes()),
        "build changed",
    )
    heading = GUIDE.read_text().split("\n## ")[-1].splitlines()[0]
    trials = []
    for profile, transport, guided in CASES:
        tag = "c" + transport[0]
        server = alias(profile, transport)
        pair = []
        versions = []
        for fault in (False, True):
            directory = (
                root / profile / (tag + ("x" if fault else "") + str(int(guided)))
            )
            demo = read(directory / "demo")
            ws = Path(demo["workspace"]).resolve()
            require(ws.is_relative_to(directory.resolve()), "workspace outside trial")
            config = yaml.safe_load((ws / "config.yaml").read_bytes())
            features = config["features"]
            require(
                config["profile"] == "demo"
                and not features["agent"]
                and not features["generation"]
                and features["mcp"]
                and config["active"]["reranker"] is None
                and not config["mcp"]["expose_ask"]
                and config["retrieval"]["allowed_collections"] == ["demo"],
                "unsafe demo config",
            )
            calls, answer = events(directory, server)
            require((heading in answer) == guided, "guide mismatch")
            searches = [c for c in calls if c["tool"] == "search_knowledge"]
            require(
                tuple(c["arguments"]["query"] for c in searches)
                == (FAULTS if fault else QUERIES),
                "wrong queries",
            )
            if fault:
                fault_checks(ws, calls, answer)
                generation = read(ws / "new-ingest")["generation"]
            else:
                require(
                    demo["ingest"]["status"] == "published"
                    and demo["ingest"]["loaded"] == 2
                    and demo["ingest"]["split"] == 6,
                    "incomplete demo",
                )
                versions = readbacks(calls, searches, answer)
                searches.pop()
                generation = demo["ingest"]["generation"]
            require(
                all(c["arguments"]["collection"] == "demo" for c in searches),
                "wrong collection",
            )
            pair.append(
                (
                    generation,
                    [
                        trace_search(c, ws, generation, fault, answer, hub)
                        for c in searches
                    ],
                )
            )
        (snapshot, (retry, alert, phone, empty)), (other, (timeout, write)) = pair
        trials.append(
            Trial(
                profile=profile,
                transport=transport,
                guided=guided,
                snapshot=snapshot,
                fault_snapshot=other,
                retry_version=versions[0],
                alert_version=versions[1],
                retry=retry,
                alert=alert,
                phone=phone,
                empty=empty,
                timeout=timeout,
                write_query=write,
                denied="ACCESS_DENIED",
                stale="EVIDENCE_UNAVAILABLE",
                agent_events=0,
            )
        )
    for profile in "AB":
        calls, answer = events(root / profile / "cs1r", alias(profile, "stdio"))
        require(
            len(calls) == 1
            and calls[0]["tool"] == "list_collections"
            and result(calls[0])["collections"] == ["demo"]
            and "knowledge-hub" in answer
            and any(
                word in answer
                for word in ("没有", "未发现", "不存在", "未找到", "未安装", "不包含")
            )
            and "demo" in answer,
            "missing guide removal check",
        )
    return Matrix(build=build, trials=trials, removed=["A", "B"])
