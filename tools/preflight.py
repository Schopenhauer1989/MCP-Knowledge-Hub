import argparse
import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import yaml


class Observation(NamedTuple):
    resource: str
    ready: bool
    detail: str


def probe(*command: str, cwd: Path | None = None) -> str | None:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            timeout=12,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=dict(
                os.environ,
                COREPACK_ENABLE_NETWORK="0",
                COREPACK_ENABLE_DOWNLOAD_PROMPT="0",
                COREPACK_DEFAULT_TO_LATEST="0",
                npm_config_offline="true",
                npm_config_manage_package_manager_versions="false",
                GH_PROMPT_DISABLED="1",
                GH_NO_UPDATE_NOTIFIER="1",
                GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
            ),
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def version(command: str, cwd: Path | None = None) -> str | None:
    raw = probe(command, "--version", cwd=cwd)
    match = re.search(r"\b(?:v)?(\d+\.\d+\.\d+)\b", raw or "")
    return match[1] if match else None


def codex() -> Iterable[Observation]:
    cli = version("codex")
    yield Observation("codex", bool(cli), cli or "安装 Codex CLI 并检查 PATH")
    signed_in = cli is not None and probe("codex", "login", "status") is not None
    yield Observation(
        "codex.login",
        signed_in,
        "CLI 报告已登录，未验证额度" if signed_in else "在本机检查 codex login status",
    )


def docker() -> Iterable[Observation]:
    cli = version("docker")
    yield Observation("docker", bool(cli), cli or "检查 Docker CLI 与 PATH")
    daemon = (
        cli is not None
        and probe("docker", "version", "--format", "{{.Server.Version}}") is not None
    )
    yield Observation(
        "docker.daemon", daemon, "可访问" if daemon else "检查 daemon、上下文与权限"
    )
    build = cli is not None and probe("docker", "build", "--help") is not None
    buildx = cli is not None and probe("docker", "buildx", "version") is not None
    ready = bool(daemon and build and (buildx or os.getenv("DOCKER_BUILDKIT") != "1"))
    detail = "Buildx" if buildx else "仅检测到 docker build，需可用的传统构建器"
    yield Observation(
        "docker.build",
        ready,
        detail + "，未构建镜像" if ready else "检查 Docker 构建器与 DOCKER_BUILDKIT",
    )


def models() -> Iterable[Observation]:
    from mcp_knowledge_hub.infrastructure.model_files import MODELS

    for model in MODELS.values():
        missing = model.required(model.cache_path())
        yield Observation(
            f"models.{model.key}",
            not missing,
            model.revision
            if not missing
            else f"{len(missing)} 项缺失或校验失败，运行 knowledge-hub prepare-model --model {model.key} --check",
        )


def frontend() -> Iterable[Observation]:
    root = Path("frontend")
    node = version("node")
    workflow = yaml.safe_load(Path(".github/workflows/check.yml").read_bytes())
    (major,) = [
        str(step["with"]["node-version"])
        for step in workflow["jobs"]["check"]["steps"]
        if "node-version" in step.get("with", {})
    ]
    yield Observation(
        "frontend.node",
        bool(node and node.split(".")[0] == major),
        f"{node or '未找到'}，CI 主版本 {major}",
    )
    manifest = json.loads((root / "package.json").read_bytes())
    expected = manifest["packageManager"].removeprefix("pnpm@")
    pnpm = version("pnpm", root)
    yield Observation(
        "frontend.pnpm", pnpm == expected, f"{pnpm or '未找到'}，需 {expected}"
    )
    importers = [
        doc["importers"]["."]
        for doc in yaml.safe_load_all((root / "pnpm-lock.yaml").read_bytes())
    ]
    (importer,) = [item for item in importers if "devDependencies" in item]
    pins = [
        item["packageManagerDependencies"]["pnpm"]["version"]
        for item in importers
        if "packageManagerDependencies" in item
    ]
    aligned = pins == [expected] and all(
        {k: v["specifier"] for k, v in importer[group].items()} == manifest[group]
        for group in ("dependencies", "devDependencies")
    )
    yield Observation(
        "frontend.lock",
        aligned,
        "直接依赖一致" if aligned else "核对 package.json 与 pnpm-lock.yaml",
    )
    playwright = importer["devDependencies"]["@playwright/test"]["version"]
    modules = root / "node_modules"
    metadata = (
        modules
        / ".pnpm"
        / f"playwright-core@{playwright}"
        / "node_modules/playwright-core/browsers.json"
    )
    ready = metadata.is_file() and (modules / ".bin/playwright").is_file()
    yield Observation(
        "frontend.playwright",
        ready,
        playwright if ready else "运行 pnpm --dir frontend install --frozen-lockfile",
    )
    if not ready:
        yield Observation(
            "frontend.chromium", False, "需已安装的 Playwright 才能核对缓存修订"
        )
        return
    browsers = json.loads(metadata.read_bytes())["browsers"]
    (revision,) = [
        b["revision"] for b in browsers if b["name"] == "chromium-headless-shell"
    ]
    custom = os.getenv("PLAYWRIGHT_BROWSERS_PATH")
    cache = Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright"
    if custom:
        cache = metadata.parent / ".local-browsers" if custom == "0" else root / custom
    directory = cache / f"chromium_headless_shell-{revision}"
    installed = any(
        path.is_file() and os.access(path, os.X_OK)
        for path in directory.glob("*/chrome-headless-shell")
    )
    yield Observation(
        "frontend.chromium",
        installed,
        f"headless shell {revision}"
        if installed
        else "运行 pnpm --dir frontend exec playwright install chromium",
    )


def github() -> Iterable[Observation]:
    if not shutil.which("gh"):
        yield Observation("github", False, "需要已认证的 gh CLI")
        return
    endpoint = "repos/{owner}/{repo}"
    visible = probe("gh", "api", "--method", "GET", endpoint, "--jq", ".id")
    ready = bool(visible and visible.isdecimal())
    yield Observation(
        "github.repo",
        ready,
        "仓库可读" if ready else "核对 origin、gh 登录与仓库读取权限",
    )
    if ready:
        state = probe(
            "gh",
            "api",
            "--method",
            "GET",
            endpoint + "/actions/workflows/check.yml",
            "--jq",
            ".state",
        )
        yield Observation(
            "github.actions",
            state == "active",
            "工作流可读且已启用，未验证写权限"
            if state == "active"
            else "核对 Actions 读取权限及工作流状态",
        )


PROBES = {
    "models": models,
    "frontend": frontend,
    "docker": docker,
    "codex": codex,
    "github": github,
}


def main():
    parser = argparse.ArgumentParser(
        description="只读预检。无参数检查本地资源。显式选择 github 时通过 gh 读取仓库和工作流。"
    )
    parser.add_argument(
        "resources", nargs="*", metavar="RESOURCE", help=", ".join(PROBES)
    )
    args = parser.parse_args()
    selected = dict.fromkeys(
        args.resources or [name for name in PROBES if name != "github"]
    )
    if selected.keys() - PROBES.keys():
        parser.error("unknown resource")
    failed = False
    for name in selected:
        try:
            for item in PROBES[name]():
                print("OK" if item.ready else "CHECK", item.resource, item.detail)
                failed |= not item.ready
        except (
            ImportError,
            OSError,
            KeyError,
            TypeError,
            ValueError,
            AttributeError,
            yaml.YAMLError,
        ):
            print("CHECK", name, "配置或依赖不可读，请核对本地环境")
            failed = True
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
