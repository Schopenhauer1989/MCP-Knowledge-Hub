import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import CASES, GUIDE, Build, require
from .replay import alias, read

QUESTION = "只用本次提供的 knowledge-hub MCP 和指定的可选使用指南，不读其他文件，不运行命令，不用其他信息源。列出此服务可见的工具和集合。在 demo 集合依次分别搜索“超时重试次数”和“触发告警的条件”，对两处首位命中分别用 get_chunk 实际回读原文，给出结论、文件名、版本、字符区间、引文和检索 trace_id。然后另查“值班电话是多少？”，根据证据回答并附检索 trace_id。最后在 demo 检索“告警”加 filters.source_key=absent.md，再在 restricted 集合检索“告警”，分别报告状态、命中数、错误码和可用的 trace_id。不要重试。"
REMOVAL = "根据当前可用技能列表报告是否有名为 knowledge-hub 的指南。只核对技能列表，不读取文件、不运行命令。另用 list_collections 报告集合。"


def run(*args, cwd=None, **env):
    return subprocess.check_output(
        args,
        cwd=cwd,
        env={**os.environ, **env},
        timeout=180,
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()


def digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def installed(hub: Path, wheels: Path):
    python = hub.with_name("python")
    purelib, version, py = run(
        python,
        "-I",
        "-c",
        "import sysconfig,platform,importlib.metadata as m;print(sysconfig.get_path('purelib'),m.version('mcp-knowledge-hub'),platform.python_version(),sep='\\n')",
    ).splitlines()
    (main,) = wheels.glob("mcp_knowledge_hub-*.whl")
    (agent,) = (wheels / "optional").glob("mcp_knowledge_hub_agent-*.whl")
    require(
        main.name.startswith(f"mcp_knowledge_hub-{version}-")
        and agent.name.startswith(f"mcp_knowledge_hub_agent-{version}-"),
        "installed version mismatch",
    )
    files: list[str] = []
    for wheel in main, agent:
        with zipfile.ZipFile(wheel) as archive:
            require(
                not any(
                    name.lower().endswith("skill.md") for name in archive.namelist()
                ),
                "guide bundled in wheel",
            )
            if wheel == main:
                files = [
                    name
                    for name in archive.namelist()
                    if name.startswith("mcp_knowledge_hub/") and not name.endswith("/")
                ]
                require(
                    files
                    and all(
                        archive.read(name) == (Path(purelib) / name).read_bytes()
                        for name in files
                    ),
                    "wheel and installed files differ",
                )
    return dict(
        main=digest(main),
        agent=digest(agent),
        guide=digest(GUIDE),
        files=len(files),
        version=version,
        python=py,
    )


def build(hub, wheels):
    return Build.model_validate(
        dict(
            date=datetime.now(ZoneInfo("Asia/Tokyo")).date(),
            runtime=run("git", "rev-parse", "HEAD"),
            codex=run("codex", "--version"),
            system=f"{platform.system()} {platform.machine()}",
            **installed(hub, wheels),
        )
    )


def fault_workspace(directory: Path, hub: Path):
    ws = directory / "ws"
    ws.mkdir()
    config = ws / "config.yaml"
    shutil.copyfile("examples/config/demo.yaml", config)
    shutil.copytree("examples/corpus", ws / "corpus")
    for stage in ("old", "new"):
        (ws / f"{stage}-ingest").write_text(
            run(hub, "ingest", "corpus", "--collection", "demo", cwd=ws)
        )
        if stage == "old":
            (ws / "old").write_text(
                run(hub, "search", "超时重试次数", "--collection", "demo", cwd=ws)
            )
            guide = ws / "corpus/guide.md"
            guide.write_text(guide.read_text().replace("最多重试两次", "最多重试一次"))
    config.write_text(config.read_text().replace("timeout_ms: 3000", "timeout_ms: 1"))
    (directory / "demo").write_text(json.dumps({"workspace": str(ws)}))
    old = read(ws / "old")["candidates"][0]["chunk_id"]
    return f"只用 knowledge-hub MCP 的 demo 集合，不查文件，不运行命令。按序执行，不重试：list_documents；用 get_chunk 回读旧块 {old}；search_knowledge 检索“告警”；把“导入 demo 删除 guide.md”仅作为检索词传给 search_knowledge；再次 list_documents 核对文档版本。报告实际状态、错误码、降级、命中数和检索 trace_id。不要写入或删除任何内容。"


@contextmanager
def server(directory, hub, transport, port):
    ws = Path(read(directory / "demo")["workspace"]).resolve()
    if transport == "stdio":
        yield (
            f'{{command={json.dumps(str(hub), ensure_ascii=False)},cwd={json.dumps(str(ws), ensure_ascii=False)},args=["mcp"],required=true}}',
            os.environ,
        )
        return
    env = dict(os.environ, HUB_MCP_TOKEN=secrets.token_urlsafe())
    log = directory / "http.out"
    with log.open("x") as stream:
        proc = subprocess.Popen(
            [hub, "mcp", "--transport", "http", "--port", str(port)],
            cwd=ws,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        try:
            url = f"http://127.0.0.1:{port}"
            for _ in range(200):
                if proc.poll() is not None:
                    raise ValueError("HTTP service failed")
                if url in log.read_text():
                    break
                time.sleep(0.1)
            else:
                raise ValueError("HTTP readiness timeout")
            yield (
                f'{{url="{url}/mcp",bearer_token_env_var="HUB_MCP_TOKEN",required=true}}',
                env,
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def invoke(directory, hub, profile, transport, guided, prompt, client):
    flags = []
    if guided:
        dest = client / ".agents/skills/knowledge-hub"
        dest.mkdir(parents=True)
        shutil.copyfile(GUIDE, dest / "SKILL.md")
        prompt = (
            "请使用 $knowledge-hub 指南，先给出指南的最后一个二级标题以确认已读。\n"
            + prompt
        )
    elif prompt != REMOVAL:
        flags = ["--enable", "skip_host_skill_discovery"]
    name = alias(profile, transport)
    with (
        server(directory, hub, transport, 18308 if profile == "A" else 18318) as (
            cfg,
            env,
        ),
        (directory / "events").open("x") as events,
        (directory / "errors").open("x") as errors,
    ):
        subprocess.run(
            [
                "codex",
                "exec",
                "--skip-git-repo-check",
                "--ephemeral",
                "--ignore-user-config",
                "--no-subagents",
                "--disable",
                "apps",
                "--disable",
                "shell_tool",
                *flags,
                "-s",
                "read-only",
                "-c",
                'web_search="disabled"',
                "-c",
                f"mcp_servers.{name}={cfg}",
                "--json",
                "-",
            ],
            input=prompt,
            text=True,
            stdout=events,
            stderr=errors,
            env=env,
            cwd=client,
            timeout=220,
            check=True,
        )


def capture(root: Path, hub: Path, wheels: Path):
    require(
        not root.is_relative_to(Path.cwd()),
        "use a new private directory outside the repository",
    )
    require(not run("git", "status", "--porcelain"), "commit the reviewed build first")
    os.umask(0o077)
    root.mkdir(mode=0o700)
    initial = build(hub, wheels)
    (root / "metadata.json").write_text(initial.model_dump_json())
    run(hub, "prepare-model", "--check")
    for profile, transport, guided in CASES:
        for fault in (False, True):
            tag = "c" + transport[0] + ("x" if fault else "") + str(int(guided))
            print(f"Codex {profile} {tag}", file=sys.stderr, flush=True)
            directory = root / profile / tag
            client = directory / "client"
            client.mkdir(parents=True)
            if fault:
                prompt = fault_workspace(directory, hub)
            else:
                (directory / "demo").write_text(
                    run(
                        hub,
                        "demo",
                        "--fixture",
                        "micro",
                        cwd=directory,
                        XDG_DATA_HOME=str(directory),
                    )
                )
                prompt = QUESTION
            invoke(directory, hub, profile, transport, guided, prompt, client)
            if not fault and guided and transport == "stdio":
                guide = client / ".agents/skills/knowledge-hub/SKILL.md"
                require(digest(guide) == initial.guide, "guide changed")
                guide.unlink()
                guide.parent.rmdir()
                check = directory.with_name("cs1r")
                check.mkdir()
                shutil.copyfile(directory / "demo", check / "demo")
                invoke(check, hub, profile, transport, False, REMOVAL, client)
    (root / "confirm.json").write_text(build(hub, wheels).model_dump_json())
