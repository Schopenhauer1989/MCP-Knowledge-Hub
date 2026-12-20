import argparse
import csv
import os
import sys
from difflib import unified_diff
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from .issue_tracker import (
    PROGRESS,
    SHEET,
    check_tracker,
    implementation_tickets,
    milestone_sections,
    task_rows,
    ticket_fields,
    ticket_parts,
    tracker_files,
)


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


def propose(
    root: Path,
    files: dict[Path, str],
    task: str,
    progress: str,
    commits: str | None,
    evidence: str | None,
) -> dict[Path, str]:
    ticket = implementation_tickets(files).get(task)
    section = milestone_sections(files).get(task)
    if not ticket or not section or not section.text:
        raise ValueError(f"{task}: missing ticket or milestone section")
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
    changes = {
        ticket.path: update_ticket(files[ticket.path], header, updates),
        section.path: update_milestone(files[section.path], section.line, label),
        root / SHEET: update_sheet(files[root / SHEET], task, progress, evidence),
    }
    check_tracker(root, files | changes)
    return {path: text for path, text in changes.items() if files[path] != text}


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
        description="Synchronize ticket, task sheet and milestone progress"
    )
    parser.add_argument("task", help="milestone task ID, e.g. M0-05")
    parser.add_argument("progress", choices=PROGRESS)
    parser.add_argument("--commits", metavar="HASH[,HASH...]")
    parser.add_argument("--evidence", metavar="REPO_PATH")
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
    changes = propose(
        root, files, args.task, args.progress, args.commits, args.evidence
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
