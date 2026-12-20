import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRESS = {
    "pending": "待开发",
    "in-progress": "进行中",
    "verifying": "待验证",
    "blocked": "受阻",
    "completed": "通过",
}


def tracker_text(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").split("\n")
    fence = ""
    for index, line in enumerate(lines):
        marker = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip(" \t"):
                fence = ""
        elif marker and (marker[1].startswith("~") or "`" not in marker[2]):
            fence = marker[1]
        else:
            continue
        lines[index] = ""
    return "\n".join(lines)


def milestone_sections(root: Path) -> dict[str, tuple[Path, str]]:
    sections = {}
    for path in (root / "planning/tasks").glob("*.md"):
        parts = re.split(r"^## (M\d+-\d+)\s*$", tracker_text(path), flags=re.M)
        for task, body in zip(parts[1::2], parts[2::2], strict=True):
            assert task not in sections, f"{path}: duplicate section {task}"
            sections[task] = path, body.strip()
    return sections


def implementation_tickets(root: Path) -> dict[str, str]:
    tickets = {}
    for path in (root / ".scratch").glob("*/issues/*.md"):
        text = tracker_text(path)
        title = re.match(r"# \d+:\s*(M\d+-\d+)\b", text)
        if not title:
            continue
        task = title[1]
        assert task not in tickets, f"{path}: duplicate ticket {task}"
        tickets[task] = text
    return tickets


def assert_complete(task: str, source: str, text: str) -> None:
    boxes = re.findall(r"^\s*[-*] \[(.)\]", text, re.M)
    assert boxes and all(mark.lower() == "x" for mark in boxes), (
        f"{task}: missing or incomplete {source} checklist"
    )


def check_milestone(root: Path, path: Path, section: str, row: dict[str, str]) -> None:
    task, status, evidence = row["id"], row["status"], row["evidence"]
    assert section, f"{task}: empty milestone section"
    label = section.splitlines()[0].rsplit(" · ", 1)[-1]
    link = re.fullmatch(r"\[([^]]+)\]\(([^)]+)\)", label)
    assert status in PROGRESS.values(), f"{task}: unknown status {status}"
    assert (link[1] if link else label) == status, f"{task}: milestone status differs"
    assert bool(evidence) == bool(link), f"{task}: milestone evidence differs"
    if link:
        target = (root / evidence).resolve()
        assert not Path(evidence).is_absolute() and target.is_relative_to(root), (
            f"{task}: evidence outside repository"
        )
        assert target.is_file(), f"{task}: missing evidence {evidence}"
        assert (path.parent / link[2]).resolve() == target, (
            f"{task}: wrong evidence link"
        )
    if status == "通过":
        assert_complete(task, "milestone", section)


def ticket_fields(task: str, header: str) -> dict[str, str]:
    fields = {}
    for line in header.split("\n"):
        name, sep, value = line.partition(":")
        if not sep or name not in {"Progress", "Verification", "Commits"}:
            continue
        assert name not in fields, f"{task}: duplicate {name}"
        assert value.startswith(" ") and value.strip(), f"{task}: invalid {name}"
        fields[name] = value[1:]
    return fields


def check_ticket(text: str, row: dict[str, str]) -> None:
    task, status, evidence = row["id"], row["status"], row["evidence"]
    header, *sections = re.split(
        r"^ {0,3}(?:##[ \t]+验收条件(?:[ \t]+#+)?|验收条件[ \t]*\n {0,3}-+)[ \t]*$",
        text,
        maxsplit=1,
        flags=re.M,
    )
    fields = ticket_fields(task, header)
    assert PROGRESS.get(fields.get("Progress", "")) == status, (
        f"{task}: ticket Progress disagrees with {status}"
    )
    assert fields.get("Verification", "") == evidence, f"{task}: wrong Verification"
    if status == "通过":
        assert evidence, f"{task}: missing evidence"
        assert re.fullmatch(
            r"[a-f0-9]{7,40}(?:, *[a-f0-9]{7,40})*", fields.get("Commits", "")
        ), f"{task}: missing or invalid Commits"
        assert sections, f"{task}: missing 验收条件"
        criteria = re.split(
            r"^ {0,3}(?:##(?:[ \t]|$)|(?![-*+]\s)\S[^\n]*\n {0,3}-+[ \t]*$)",
            sections[0],
            maxsplit=1,
            flags=re.M,
        )[0]
        assert_complete(task, "ticket", criteria)


def check_tracker(root: Path) -> None:
    sections = milestone_sections(root)
    tickets = implementation_tickets(root)
    with (root / "planning/tasks.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    ids = [row["id"] for row in rows]
    assert ids and len(ids) == len(set(ids)), (
        "missing or duplicate task IDs in tasks.csv"
    )
    assert set(ids) == sections.keys(), (
        f"mismatched milestone IDs: {set(ids) ^ sections.keys()}"
    )
    assert tickets.keys() <= set(ids), (
        f"tickets missing from tasks.csv: {tickets.keys() - set(ids)}"
    )
    for row in rows:
        task = row["id"]
        path, section = sections[task]
        check_milestone(root, path, section, row)
        if task in tickets:
            check_ticket(tickets[task], row)
        else:
            assert row["status"] == "待开发", f"{task}: missing implementation ticket"


def test_implementation_progress_and_evidence_match():
    check_tracker(ROOT)
