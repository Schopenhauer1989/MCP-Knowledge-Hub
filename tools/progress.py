import argparse
import csv
import os
import re
import sys
from difflib import unified_diff
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from .issue_tracker import (
    PROGRESS,
    SHEET,
    Section,
    check_tracker,
    checklist,
    implementation_tickets,
    milestone_sections,
    task_rows,
    ticket_fields,
    ticket_parts,
    tracker_files,
)
from .verification import current_head, verified_heads, verify


def update_sheet(raw: str, task: str, progress: str, evidence: str) -> str:
    reader = task_rows(raw)
    rows = {}
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"{SHEET} line {reader.line_num}: wrong column count")
        key = row["id"]
        if key in rows:
            raise ValueError(f"duplicate row for {key}")
        rows[key] = (row, reader.line_num)
    if task not in rows:
        raise ValueError(f"missing row for {task}")
    row, end = rows[task]
    if progress not in {"pending", "blocked"}:
        for dependency in row.get("depends_on", "").split():
            if (
                dependency not in rows
                or rows[dependency][0]["status"] != PROGRESS["completed"]
            ):
                raise ValueError(f"{task} blocked by {dependency}")
    lines = StringIO(raw, newline="").readlines()
    ending = "\r\n" if lines[end - 1].endswith("\r\n") else "\n"
    start = end - 1 - sum(value.count("\n") for value in row.values())
    row.update(status=PROGRESS[progress], evidence=evidence)
    output = StringIO(newline="")
    csv.writer(output, lineterminator=ending).writerow(row.values())
    record = output.getvalue()
    if not lines[end - 1].endswith("\n"):
        record = record.removesuffix(ending)
    lines[start:end] = [record]
    return "".join(lines)


def update_ticket(raw: str, header: str, updates: dict[str, str]) -> str:
    lines = raw.splitlines(keepends=True)
    locations = {
        line.partition(":")[0]: i
        for i, line in enumerate(header.split("\n"))
        if ":" in line
    }
    if "Progress" not in locations:
        raise ValueError("ticket is missing Progress")
    for key, value in updates.items():
        if not value or len(value.splitlines()) != 1 or value.strip() != value:
            raise ValueError(f"invalid {key}")
        index = locations.get(key, locations["Progress"])
        line = lines[index]
        ending = line[len(line.rstrip("\r\n")) :]
        if key in locations:
            lines[index] = f"{key}: {value}{ending}"
        else:
            lines[index] = line + ending + f"{key}: {value}{ending}"
    return "".join(lines)


def update_milestone(raw: str, line: int, label: str) -> str:
    lines = raw.splitlines(keepends=True)
    title = lines[line].rstrip()
    prefix, separator, _ = title.rpartition(" · ")
    if not separator:
        raise ValueError("missing milestone status label")
    lines[line] = prefix + separator + label + lines[line][len(title) :]
    return "".join(lines)


def task_sections(files: dict[Path, str], task: str) -> tuple[Section, Section]:
    ticket = implementation_tickets(files).get(task)
    section = milestone_sections(files).get(task)
    if not ticket or not section or not section.text:
        raise ValueError(f"{task}: missing ticket or milestone section")
    return ticket, section


def item_numbers(value: str) -> tuple[int, ...]:
    if not re.fullmatch(r"[1-9][0-9]*(?:,[1-9][0-9]*)*", value):
        raise argparse.ArgumentTypeError(
            "expected comma-separated item numbers starting at 1"
        )
    numbers = tuple(map(int, value.split(",")))
    if len(set(numbers)) != len(numbers):
        raise argparse.ArgumentTypeError("duplicate item number")
    return numbers


def mark_items(
    raw: str, section: Section, numbers: tuple[int, ...], *, ticket: bool
) -> str:
    if not numbers:
        return raw
    items = checklist(section.text, ticket=ticket)
    lines = raw.split("\n")
    for number in numbers:
        if number > len(items):
            raise ValueError(
                f"{section.path}: no checklist item {number} ({len(items)} items)"
            )
        item = items[number - 1]
        if item.mark.lower() == "x":
            continue
        line = section.line + item.line
        col = item.column
        if item.mark != " " or lines[line][col - 1 : col + 2] != "[ ]":
            raise ValueError(f"{section.path}: invalid checkbox at line {line + 1}")
        lines[line] = lines[line][:col] + "x" + lines[line][col + 1 :]
    return "\n".join(lines)


def check_verified_head(root: Path, evidence: str) -> None:
    if not (root / ".git").exists():
        print(
            "progress: no Git checkout, cannot compare evidence with HEAD",
            file=sys.stderr,
        )
        return
    head = current_head(root)
    if verified_heads((root / evidence).read_text(encoding="utf-8")) != [head]:
        raise ValueError(
            f"{evidence}: expected one Verified-HEAD matching current HEAD ({head})"
        )


def propose(
    root: Path,
    files: dict[Path, str],
    task: str,
    progress: str,
    commits: str | None,
    evidence: str | None,
    ticket_items: tuple[int, ...] = (),
    milestone_items: tuple[int, ...] = (),
) -> dict[Path, str]:
    ticket, section = task_sections(files, task)
    if (ticket_items or milestone_items) and progress not in {
        "verifying",
        "blocked",
        "completed",
    }:
        raise ValueError("mark verified items when verifying, blocked or completed")
    header = ticket_parts(ticket.text)[0]
    fields = ticket_fields(task, header)
    updates = {"Progress": progress}
    if commits is not None:
        updates["Commits"] = commits
    if evidence is not None:
        updates["Verification"] = evidence
    else:
        evidence = fields.get("Verification", "")
    label = PROGRESS[progress]
    if evidence:
        relative = os.path.relpath(root / evidence, section.path.parent)
        label = f"[{label}]({Path(relative).as_posix()})"
    ticket_text = mark_items(files[ticket.path], ticket, ticket_items, ticket=True)
    milestone_text = mark_items(
        files[section.path], section, milestone_items, ticket=False
    )
    changes = {
        ticket.path: update_ticket(ticket_text, header, updates),
        section.path: update_milestone(milestone_text, section.line, label),
        root / SHEET: update_sheet(files[root / SHEET], task, progress, evidence),
    }
    check_tracker(root, files | changes)
    changes = {path: text for path, text in changes.items() if files[path] != text}
    if changes and progress == "completed":
        check_verified_head(root, evidence)
    return changes


def replace(path: Path, text: str) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(text.encode("utf-8"))
            stream.close()
            tmp.chmod(path.stat().st_mode)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def apply(root: Path, files: dict[Path, str], changes: dict[Path, str]) -> None:
    written = []
    try:
        for path, text in changes.items():
            if path.resolve() != path or path.read_bytes() != files[path].encode(
                "utf-8"
            ):
                raise ValueError(
                    f"refusing to overwrite a link or concurrent change: {path}"
                )
            replace(path, text)
            written.append(path)
        check_tracker(root)
    except BaseException:
        for path in reversed(written):
            replace(path, files[path])
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run TASK verify to generate an evidence draft, list checklists or synchronize tracker progress"
    )
    parser.add_argument("task", help="milestone task ID, e.g. M0-05")
    parser.add_argument("progress", choices=[*PROGRESS, "list", "verify"])
    for name in ("ticket", "milestone"):
        parser.add_argument(
            f"--{name}-items",
            type=item_numbers,
            metavar="N[,N...]",
            default=(),
            help=f"tick verified {name} items by number (see TASK list)",
        )
    parser.add_argument(
        "--check",
        dest="checks",
        action="append",
        default=[],
        metavar="check-TARGET",
        help="also run a Make check with JUnit output during TASK verify (repeatable)",
    )
    parser.add_argument(
        "--offline",
        dest="checks",
        action="append_const",
        const="check-embedding-offline",
        help="also run make check-embedding-offline with TASK verify",
    )
    parser.add_argument(
        "--manual",
        type=Path,
        metavar="PATH",
        help="use a reviewed Markdown file in place of the manual acceptance template",
    )
    parser.add_argument("--commits", metavar="HASH[,HASH...]")
    parser.add_argument(
        "--evidence",
        metavar="REPO_PATH",
        help="verify creates a new Markdown file instead of writing stdout. Progress updates link existing evidence",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and print the diff without writing",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("tracker validation requires Python assertions")
    root = Path.cwd()
    files = tracker_files(root)
    if args.progress == "verify":
        if args.ticket_items or args.milestone_items or args.commits or args.dry_run:
            parser.error("verify does not accept tracker updates or --dry-run")
        task_sections(files, args.task)
        output = None
        if args.evidence is not None:
            path = Path(args.evidence)
            output = root / path
            if (
                path.is_absolute()
                or output.resolve() != output
                or output.suffix != ".md"
                or output.exists()
                or output.is_symlink()
            ):
                parser.error(
                    "expected a new repository-relative Markdown evidence file"
                )
        draft = verify(root, args.task, checks=args.checks, manual=args.manual)
        if output is None:
            sys.stdout.write(draft)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as stream:
                stream.write(draft)
        return
    if args.checks or args.manual is not None:
        parser.error("--check, --offline and --manual require TASK verify")
    if args.progress == "list":
        if args.ticket_items or args.milestone_items or args.commits or args.evidence:
            parser.error("list does not accept updates")
        ticket, milestone = task_sections(files, args.task)
        for name, section in (("ticket", ticket), ("milestone", milestone)):
            for number, item in enumerate(
                checklist(section.text, ticket=name == "ticket"), 1
            ):
                print(f"{name} {number} [{item.mark}] {item.label}")
        return
    changes = propose(
        root,
        files,
        args.task,
        args.progress,
        args.commits,
        args.evidence,
        args.ticket_items,
        args.milestone_items,
    )
    if args.dry_run:
        for path, text in changes.items():
            name = str(path.relative_to(root))
            sys.stdout.writelines(
                unified_diff(
                    files[path].splitlines(True), text.splitlines(True), name, name, n=0
                )
            )
    else:
        apply(root, files, changes)
        print(f"{args.task} {args.progress} ({len(changes)} files updated)")


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, ValueError, OSError, csv.Error, KeyError) as exc:
        sys.exit(f"progress: {exc}")
