import os
import subprocess
import sys
from pathlib import Path

from tests.redaction import SENTINEL, assert_redacted


def probe(tmp_path: Path, *resources: str):
    binaries = tmp_path / "bin"
    binaries.mkdir(exist_ok=True)
    executable = binaries / "probe"
    executable.write_text(f"""#!{sys.executable}
import os
import sys
from pathlib import Path
cmd = Path(sys.argv[0]).name
args = sys.argv[1:]
with Path(os.environ['CALLS']).open('a') as log:
    print(cmd, *args, file=log)
print('SECRET-SENTINEL',file=sys.stderr)
if cmd=="codex" and args==['login','status']:
    print('SECRET-SENTINEL')
    sys.exit(1)
if cmd=="gh":
    if args[:3]!=['api','--method','GET']: sys.exit(2)
    print('active' if args[-1]=='.state' else '123')
elif cmd=='pnpm':
    assert os.environ['COREPACK_ENABLE_NETWORK']=='0'
    print('12.30.1')
else:
    print('22.0.0')
""")
    executable.chmod(0o700)
    for name in ("docker", "node", "pnpm", "codex", "gh"):
        path = binaries / name
        if not path.exists():
            path.symlink_to(executable)
    log = tmp_path / "calls"
    log.write_text("")
    result = subprocess.run(
        [sys.executable, "-m", "tools.preflight", *resources],
        env=dict(
            os.environ,
            PATH=str(binaries),
            CALLS=str(log),
            HOME=str(tmp_path),
            HUB_MCP_TOKEN=SENTINEL,
        ),
        capture_output=True,
        text=True,
    )
    assert_redacted(result.stdout, result.stderr, sentinels=(SENTINEL, str(tmp_path)))
    return result, log.read_text().splitlines()


def test_preflight_keeps_going_without_login_models_or_network(tmp_path):
    result, calls = probe(tmp_path)
    assert result.returncode == 1
    assert (
        "CHECK models.bge" in result.stdout
        and not (tmp_path / ".cache/mcp-knowledge-hub").exists()
    )
    assert "OK frontend.lock" in result.stdout
    assert "OK docker.daemon" in result.stdout
    assert "CHECK codex.login" in result.stdout
    assert all(
        c
        in (
            "docker --version",
            "docker version --format {{.Server.Version}}",
            "docker build --help",
            "docker buildx version",
            "node --version",
            "pnpm --version",
            "codex --version",
            "codex login status",
        )
        for c in calls
    )


def test_github_preflight_only_issues_requested_read_queries(tmp_path):
    result, calls = probe(tmp_path, "github", "github")
    assert result.returncode == 0 and "OK github.actions" in result.stdout
    assert len(calls) == 2 and all(c.startswith("gh api --method GET ") for c in calls)
    result, calls = probe(tmp_path, "unknown")
    assert result.returncode == 2 and not calls
