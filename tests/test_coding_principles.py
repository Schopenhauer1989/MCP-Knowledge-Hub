import io
import subprocess
import sys
import tokenize
from pathlib import Path


def comment_lines(source: bytes) -> list[int]:
    return [
        token.start[0]
        for token in tokenize.tokenize(io.BytesIO(source).readline)
        if token.type == tokenize.COMMENT
    ]


def test_hashes_in_strings_are_not_comments():
    assert comment_lines(b'url = "page#fragment"\n# note\nx = 1  # note\n') == [2, 3]


def test_python_sources_have_no_comments():
    root = Path(__file__).resolve().parents[1]
    files = subprocess.check_output(
        [sys.executable, "-m", "ruff", "check", "--show-files", "."],
        cwd=root,
        text=True,
    )
    sources = [
        Path(name) for name in files.splitlines() if name.endswith((".py", ".pyi"))
    ]
    assert sources
    violations = [
        f"{path.relative_to(root)}:{line}"
        for path in sources
        for line in comment_lines(path.read_bytes())
    ]
    assert not violations, "Python comments found at " + ", ".join(violations)
