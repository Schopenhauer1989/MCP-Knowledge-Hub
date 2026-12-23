import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

TOKEN = secrets.token_urlsafe()
TEXT = "演示服务发生超时时最多重试两次。"
QUERY = "超时重试次数"


AUDIT = """
import runpy
import shutil
import sys

def audit(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        print(event, file=sys.stderr)
        raise RuntimeError(event)

sys.addaudithook(audit)
runpy.run_path(shutil.which("knowledge-hub"), run_name="__main__")
"""


def cli(*args, code=0, **env):
    program = (
        [sys.executable, "-I", "-c", AUDIT]
        if args[0] == "diagnostics"
        else ["knowledge-hub"]
    )
    result = subprocess.run(
        [*program, *args],
        capture_output=True,
        text=True,
        env={**os.environ, "HUB_MCP_TOKEN": TOKEN, **env},
        timeout=60,
    )
    assert result.returncode == code, (args[0], result.returncode)
    assert "socket." not in result.stderr
    return json.loads(result.stdout)


async def verify(session: ClientSession, version: str):
    await session.initialize()
    tools = (await session.list_tools()).tools
    assert len(tools) == 7 and all(tool.name != "ask_knowledge" for tool in tools)
    found = await session.call_tool(
        "search_knowledge", {"collection": "demo", "query": QUERY}
    )
    data = found.structuredContent
    assert data and data["status"] == "success"
    hit = data["results"][0]
    assert hit["document_version_id"] == version and [19, 49] in hit["source_ranges"]
    result = await session.call_tool(
        "read_document",
        {
            "document_id": hit["document_id"],
            "document_version_id": version,
            "start": 19,
            "end": 35,
        },
    )
    read = result.structuredContent
    assert read and read["document_version_id"] == version
    assert read["text"] == TEXT and read["source_ranges"] == [[19, 35]]
    return data["trace_id"]


async def transports(url, version):
    command = StdioServerParameters(command="knowledge-hub", args=["mcp"])
    async with stdio_client(command) as streams, ClientSession(*streams) as client:
        first = await verify(client, version)
    async with (
        httpx.AsyncClient(headers={"Authorization": "Bearer " + TOKEN}) as transport,
        streamable_http_client(url + "/mcp", http_client=transport) as (
            reader,
            writer,
            _,
        ),
        ClientSession(reader, writer) as client,
    ):
        second = await verify(client, version)
    assert first != second
    return first, second


def diagnostics(version):
    case = {
        "id": "release-sentinel",
        "query": QUERY,
        "answerable": True,
        "evidence": [
            {
                "document_version_id": version,
                "start_char": 19,
                "end_char": 35,
                "text": TEXT,
            }
        ],
    }
    Path("cases.jsonl").write_text(json.dumps(case) + "\n")
    args = ("evaluate", "--dataset", "cases.jsonl", "--collection", "demo")
    report = cli(*args)
    hit_rate = report["metrics"]["custom.context.evidence.hit_rate"]
    assert hit_rate["status"] == "success" and hit_rate["n_valid"] == 1
    report["cases"][case["id"]]["reason"] = "Authorization: Bearer " + TOKEN
    Path("report.json").write_text(json.dumps(report))
    assert cli("diagnostics", "export", "--confirm", "--report", "report.json")[
        "written"
    ]
    data = json.loads(Path("diagnostics.json").read_text())
    assert data["evaluation"] == {"success": 1}
    payload = json.dumps(data, ensure_ascii=False)
    assert all(
        secret not in payload
        for secret in ("sentinel", TEXT, QUERY, TOKEN, "Authorization", str(Path.cwd()))
    )
    print(
        "custom hit rate",
        hit_rate["value"],
        "and redacted diagnostics",
        data["evaluation"],
        flush=True,
    )
    for name in ["ragas", "deepeval"]:
        error = cli(
            *args,
            code=2,
            MKH__EVALUATION__EVALUATORS=json.dumps(
                [{"provider": name, "enabled": True}]
            ),
        )
        assert "disable" in error["error"] and "custom" in error["error"]
    error = cli(
        "doctor", code=2, MKH__FEATURES__AGENT="true", MKH__FEATURES__GENERATION="true"
    )
    assert "install the agent extra" in error["error"]


@contextmanager
def listener():
    with subprocess.Popen(
        ["knowledge-hub", "start"],
        env={**os.environ, "HUB_MCP_TOKEN": TOKEN},
        text=True,
        stdout=subprocess.PIPE,
    ) as server:
        try:
            assert server.stdout
            url = server.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:")
            session = httpx.get(url + "/api/v1/session", headers={"X-Hub-Session": "1"})
            yield url, session.raise_for_status().json()["workspace_id"]
        finally:
            server.terminate()
            assert server.wait(15) == 0


def run(demo):
    assert not shutil.which("node")
    assert all(
        find_spec(name) is None
        for name in [
            "mcp_knowledge_hub_agent",
            "ragas",
            "deepeval",
            "jieba",
            "sudachipy",
            "sudachidict_core",
        ]
    )
    assert demo["ingest"]["loaded"] == 2
    os.chdir(demo["workspace"])
    evidence = demo["answers"][0]["evidence"]
    version = evidence["document_version_id"]
    assert TEXT in evidence["text"]
    print(
        "version",
        version,
        "ranges",
        [(s["start"], s["end"]) for s in evidence["source_ranges"]],
        flush=True,
    )
    with listener() as (url, workspace):
        if sys.argv[1:]:
            subprocess.run([*sys.argv[1:], url], check=True, timeout=60)
        traces = asyncio.run(transports(url, version))
    with listener() as (_, reopened):
        assert workspace == reopened
    for trace in traces:
        assert cli("trace", "show", trace)["status"] == "success"
    assert cli("read", evidence["evidence_id"]) == evidence
    print("Stdio and HTTP", traces, flush=True)
    diagnostics(version)


if __name__ == "__main__":
    run(json.loads(Path("demo.json").read_text()))
