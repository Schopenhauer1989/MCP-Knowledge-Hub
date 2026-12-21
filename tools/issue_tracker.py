import csv
import re
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

SHEET = Path("planning/tasks.csv")
PROGRESS = {
    "pending": "待开发",
    "in-progress": "进行中",
    "verifying": "待验证",
    "blocked": "受阻",
    "completed": "通过",
}


def tracker_files(root: Path) -> dict[Path, str]:
    paths = [
        root / SHEET,
        *(root / "planning/tasks").glob("*.md"),
        *(root / ".scratch").glob("*/issues/*.md"),
    ]
    return {path: path.read_bytes().decode("utf-8") for path in paths}


def tracker_text(raw: str) -> str:
    lines = raw.replace("\r\n", "\n").split("\n")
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


@dataclass(frozen=True)
class Section:
    path: Path
    line: int
    text: str


def milestone_sections(files: dict[Path, str]) -> dict[str, Section]:
    sections = {}
    for path, raw in files.items():
        if path.parent.name != "tasks":
            continue
        text = tracker_text(raw)
        headings = list(re.finditer(r"^## (M\d+-\d+)[ \t]*$\s*", text, re.M))
        for i, heading in enumerate(headings):
            task = heading[1]
            end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
            assert task not in sections, f"{path}: duplicate section {task}"
            sections[task] = Section(
                path,
                text.count("\n", 0, heading.end()),
                text[heading.end() : end].strip(),
            )
    return sections


def implementation_tickets(files: dict[Path, str]) -> dict[str, Section]:
    tickets = {}
    for path, raw in files.items():
        if path.parent.name != "issues":
            continue
        text = tracker_text(raw)
        title = re.match(r"# \d+:\s*(M\d+-\d+)\b", text)
        if not title:
            continue
        task = title[1]
        assert task not in tickets, f"{path}: duplicate ticket {task}"
        tickets[task] = Section(path, 0, text)
    return tickets


@dataclass(frozen=True)
class ChecklistItem:
    line: int
    column: int
    mark: str
    label: str


def checklist(text: str, *, ticket: bool) -> list[ChecklistItem]:
    offset = 0
    if ticket:
        parts = ticket_parts(text)
        if len(parts) != 2:
            return []
        offset = text.count("\n") - parts[1].count("\n")
        text = parts[1]
    text = re.split(
        r"^ {0,3}(?:##(?:[ \t]|$)|(?![-*+]\s)\S[^\n]*\n {0,3}-+[ \t]*$)",
        text,
        maxsplit=1,
        flags=re.M,
    )[0]
    items = []
    for line, content in enumerate(text.split("\n"), offset):
        if match := re.match(r"^[ \t]*[-*] \[(.)\](.*)", content):
            items.append(
                ChecklistItem(line, match.start(1), match[1], match[2].strip())
            )
    return items


def assert_complete(task: str, source: str, text: str) -> None:
    items = checklist(text, ticket=source == "ticket")
    pending = [str(i) for i, item in enumerate(items, 1) if item.mark.lower() != "x"]
    assert items and not pending, (
        f"{task}: missing or incomplete {source} checklist"
        + (f" (unchecked: {', '.join(pending)})" if pending else "")
    )


def check_milestone(
    root: Path,
    path: Path,
    section: str,
    row: dict[str, str],
    proposed_evidence: Path | None,
) -> None:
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
        assert target == proposed_evidence or target.is_file(), (
            f"{task}: missing evidence {evidence}"
        )
        assert (path.parent / link[2]).resolve() == target, (
            f"{task}: wrong evidence link"
        )
    if status == PROGRESS["completed"]:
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


def ticket_parts(text: str) -> list[str]:
    return re.split(
        r"^ {0,3}(?:##[ \t]+验收条件(?:[ \t]+#+)?|验收条件[ \t]*\n {0,3}-+)[ \t]*$",
        text,
        maxsplit=1,
        flags=re.M,
    )


COMMIT_LIST = re.compile(r"[a-f0-9]{7,40}(?:, *[a-f0-9]{7,40})*")


def check_ticket(text: str, row: dict[str, str]) -> None:
    task, status, evidence = row["id"], row["status"], row["evidence"]
    header, *sections = ticket_parts(text)
    fields = ticket_fields(task, header)
    assert PROGRESS.get(fields.get("Progress", "")) == status, (
        f"{task}: ticket Progress disagrees with {status}"
    )
    assert fields.get("Verification", "") == evidence, f"{task}: wrong Verification"
    if status == PROGRESS["completed"]:
        assert evidence, f"{task}: missing evidence"
        assert COMMIT_LIST.fullmatch(fields.get("Commits", "")), (
            f"{task}: missing or invalid Commits"
        )
        assert sections, f"{task}: missing 验收条件"
        assert_complete(task, "ticket", text)


def task_rows(raw: str) -> csv.DictReader:
    reader = csv.DictReader(StringIO(raw.removeprefix("\ufeff"), newline=""))
    names = reader.fieldnames or []
    if not {"id", "status", "evidence"}.issubset(names) or len(set(names)) != len(
        names
    ):
        raise ValueError(f"{SHEET}: missing or duplicate columns")
    return reader


def check_tracker(
    root: Path,
    files: dict[Path, str] | None = None,
    *,
    proposed_evidence: Path | None = None,
) -> list[dict[str, str]]:
    if files is None:
        files = tracker_files(root)
    sections = milestone_sections(files)
    tickets = implementation_tickets(files)
    rows = list(task_rows(files[root / SHEET]))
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
        if "milestone" in row:
            assert row["milestone"] == task.partition("-")[0], (
                f"{task}: wrong milestone in {SHEET}"
            )
        section = sections[task]
        check_milestone(root, section.path, section.text, row, proposed_evidence)
        if task in tickets:
            check_ticket(tickets[task].text, row)
        else:
            assert row["status"] == PROGRESS["pending"], (
                f"{task}: missing implementation ticket"
            )
    return rows
