import argparse
import csv
import os
import re
import sys
from difflib import unified_diff
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import handbook, milestones
from .acceptance import commit_acceptance, prepare_hooks, reviewed_head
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
from .prepared import PreparedCheck, verify_milestone
from .verification import (
    LOCAL_EXTRA_CHECKS,
    OFFLINE_CHECK,
    check_scope,
    clean_head,
    current_head,
    manual_section,
    verified_heads,
    verify,
)


def unmet_dependencies(row: dict[str, str], completed: set[str]) -> list[str]:
    return [key for key in row.get("depends_on", "").split() if key not in completed]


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
        completed = {
            key
            for key, (item, _) in rows.items()
            if item["status"] == PROGRESS["completed"]
        }
        if missing := unmet_dependencies(row, completed):
            raise ValueError(f"{task} blocked by {', '.join(missing)}")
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
    *,
    proof: Path | None = None,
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
    check_tracker(root, files | changes, proposed_evidence=proof)
    changes = {path: text for path, text in changes.items() if files[path] != text}
    if changes and progress == "completed" and proof is None:
        check_verified_head(root, evidence)
    refresh_handbook(root, files, changes)
    return changes


def refresh_handbook(
    root: Path, files: dict[Path, str], changes: dict[Path, str]
) -> None:
    output = root / handbook.OUTPUT
    if changes and output.is_file() and (root / handbook.TEMPLATE).is_file():
        files[output] = output.read_text(encoding="utf-8")
        updated = handbook.build(root, files | changes)
        if updated != files[output]:
            changes[output] = updated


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


def apply(
    root: Path,
    files: dict[Path, str],
    changes: dict[Path, str],
    *,
    acceptance: tuple[str, str, Path] | None = None,
) -> None:
    written = []
    try:
        for path, text in changes.items():
            if path not in files:
                create_evidence(path, text)
                written.append(path)
                continue
            if path.resolve() != path or path.read_bytes() != files[path].encode(
                "utf-8"
            ):
                raise ValueError(
                    f"refusing to overwrite a link or concurrent change: {path}"
                )
            replace(path, text)
            written.append(path)
        check_tracker(root)
        if acceptance:
            task, head, proof = acceptance
            tracked = [path for path in written if path != root / handbook.OUTPUT]
            commit_acceptance(root, task, head, tracked, proof)
    except BaseException:
        for path in reversed(written):
            if not path.is_file() or path.read_bytes() != changes[path].encode("utf-8"):
                continue
            if path in files:
                replace(path, files[path])
            else:
                path.unlink()
        raise


def new_evidence(root: Path, name: str) -> Path:
    path = Path(name)
    output = root / path
    if (
        path.is_absolute()
        or output.resolve() != output
        or output.suffix != ".md"
        or output.exists()
        or output.is_symlink()
    ):
        raise ValueError("expected a new repository-relative Markdown evidence file")
    return output


def create_evidence(output: Path, draft: str) -> None:
    if output.resolve() != output:
        raise ValueError(f"refusing to write evidence through a link: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    stream = output.open("x", encoding="utf-8", newline="")
    try:
        with stream:
            stream.write(draft)
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def preview(root: Path, files: dict[Path, str], changes: dict[Path, str]) -> None:
    for path, text in changes.items():
        name = str(path.relative_to(root))
        sys.stdout.writelines(
            unified_diff(
                files.get(path, "").splitlines(True),
                text.splitlines(True),
                name,
                name,
                n=0,
            )
        )


def accept(root: Path, files: dict[Path, str], args: argparse.Namespace) -> None:
    if not args.commits or not args.manual:
        raise ValueError("accept requires --commits and --manual")
    head = reviewed_head(root, args.commits)
    evidence = args.evidence or f"docs/verification/{args.task}.md"
    proof = new_evidence(root, evidence)
    changes = propose(
        root,
        files,
        args.task,
        "completed",
        args.commits,
        evidence,
        args.ticket_items,
        args.milestone_items,
        proof=proof,
    )
    if args.prepare:
        prepare_hooks(
            root, args, head, manual_section(args.task, args.manual), evidence=evidence
        )
        return
    prepared = None
    if args.from_report:
        prepared = PreparedCheck(
            root, args.task, args.manual, args.checks, args.from_report
        )
        draft = prepared.read(head)
    else:
        draft = verify(root, args.task, checks=args.checks, manual=args.manual)
    if clean_head(root) != head or verified_heads(draft) != [head]:
        raise ValueError("Verified-HEAD must match the current HEAD")
    changes[proof] = draft
    if args.dry_run:
        preview(root, files, changes)
        return
    apply(root, files, changes, acceptance=(args.task, head, proof))
    if prepared:
        changes.pop(root / handbook.OUTPUT, None)
        prepared.recorded(head, changes, proof)
    print(f"{args.task} completed in {current_head(root)}")


def milestone_rows(
    tracker: list[dict[str, str]], milestone: str
) -> list[dict[str, str]]:
    rows = [row for row in tracker if row["id"].partition("-")[0] == milestone]
    if not rows:
        raise ValueError(f"unknown milestone {milestone!r}, expected e.g. M2")
    return rows


def boundary_status(header: str) -> str:
    sections = re.split(r"^##[ \t]+测试边界[ \t]*$", header, flags=re.M)
    if len(sections) == 1:
        return "缺失"
    scope = re.split(r"^##[ \t]+", sections[1], maxsplit=1, flags=re.M)[0]
    if (
        len(sections) == 2
        and "待确认" not in scope
        and re.match(
            r"\s*用户已确认（\d{4}-\d{2}-\d{2}[^）\n]*）[ \t]*\n\s*[-*] \S", scope
        )
    ):
        return "已确认"
    return "待确认"


def summary(root: Path, files: dict[Path, str], milestone: str) -> None:
    tracker = check_tracker(root, files)
    rows = milestone_rows(tracker, milestone)
    completed = {row["id"] for row in tracker if row["status"] == PROGRESS["completed"]}
    done = sum(row["id"] in completed for row in rows)
    print(f"{milestone}  已完成 {done}/{len(rows)}  未完成 {len(rows) - done}")
    if done == len(rows):
        for line in milestones.summary_lines(root, milestone):
            print(line)
    tickets = implementation_tickets(files)
    related = {milestone}
    ready = []
    details = []
    for row in rows:
        task = row["id"]
        title = " ".join(row.get("title", "").split())
        parts = [task, row["status"], title, row["evidence"]]
        missing = unmet_dependencies(row, completed)
        if missing:
            related.update(key.partition("-")[0] for key in missing)
            parts.append("未完成依赖 " + "、".join(missing))
        if ticket := tickets.get(task):
            header = ticket_parts(ticket.text)[0]
            scope = boundary_status(header)
            parts.extend([str(ticket.path.relative_to(root)), "测试边界" + scope])
            triage = re.findall(r"^Status: (.+)$", header, flags=re.M)
            if triage != ["ready-for-agent"]:
                parts.append(triage[0] if len(triage) == 1 else "分诊状态不明")
            elif (
                not missing
                and scope == "已确认"
                and row["status"] == PROGRESS["pending"]
            ):
                ready.append(task)
        else:
            parts.append("缺工单")
        details.append("  ".join(filter(None, parts)))
    for line in milestones.other_acceptances(root, related):
        print(line)
    print("可启动工单  " + ("、".join(ready) or "无"))
    print(*details, sep="\n")


def run_milestone(root: Path, files: dict[Path, str], args: argparse.Namespace) -> None:
    rows = milestone_rows(check_tracker(root, files), args.task)
    pending = [row["id"] for row in rows if row["status"] != PROGRESS["completed"]]
    if pending:
        raise ValueError("incomplete tasks: " + ", ".join(pending))
    if (
        not args.all
        or args.ticket_items
        or args.milestone_items
        or args.commits is not None
        or args.evidence is not None
    ):
        raise ValueError(
            "use MILESTONE verify --all or MILESTONE accept --all [--manual PATH] [--dry-run | --prepare DIR]"
        )
    head = clean_head(root)
    proof = new_evidence(root, f"{milestones.EVIDENCE}/{args.task}/{head}.md")
    notes = milestones.observations(root, args.task, rows, args.manual)
    if args.prepare:
        prepare_hooks(
            root,
            args,
            head,
            manual_section(args.task, args.manual) if args.manual else notes,
        )
        return
    prepared = None
    if report := args.prepared_report or args.from_report:
        prepared = PreparedCheck(
            root,
            args.task,
            args.manual or report.with_name("observations.md"),
            args.checks,
            report,
            milestone_notes=notes,
        )
        if args.prepared_report:
            prepared.run()
            return
        draft = prepared.read(head)
    else:
        draft = verify_milestone(root, args.task, head, args.checks, notes)
    if clean_head(root) != head or verified_heads(draft) != [head]:
        raise ValueError("Verified-HEAD must match the current HEAD")
    if milestones.observations(root, args.task, rows, args.manual) != notes:
        raise ValueError("review observations changed during verification")
    if args.progress == "verify":
        sys.stdout.write(draft)
        return
    changes = {proof: draft}
    refresh_handbook(root, files, changes)
    if args.dry_run:
        preview(root, files, changes)
        return
    apply(root, files, changes, acceptance=(args.task, head, proof))
    if prepared:
        prepared.recorded(head, {proof: draft}, proof)
    print(f"{args.task} accepted at {head}  {proof.relative_to(root)}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Use M2 summary for milestone progress, TASK list for checklists, verify for evidence or accept to verify and commit completion"
    )
    parser.add_argument(
        "task",
        help="task ID (M0-05) or milestone ID for summary, verify --all or accept --all (M2)",
    )
    parser.add_argument(
        "progress", choices=[*PROGRESS, "list", "summary", "scope", "verify", "accept"]
    )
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
        help="also run a Make check with JUnit output during verify or accept (repeatable)",
    )
    parser.add_argument(
        "--offline",
        dest="checks",
        action="append_const",
        const=OFFLINE_CHECK,
        help=f"also run make {OFFLINE_CHECK} with verify or accept",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="select all local Make suites (cached models required). Use TASK scope --all to compare with candidate CI",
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
        help="new Markdown path for verify or accept, existing evidence for progress updates",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and print the diff without writing",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--prepare",
        type=Path,
        metavar="DIR",
        help="accept: create worktree check and record scripts in a new external directory",
    )
    modes.add_argument(
        "--from-report",
        type=Path,
        metavar="PATH",
        help="accept: record a trusted report from the locked check step instead of running checks",
    )
    modes.add_argument("--prepared-report", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.all:
        args.checks = [*LOCAL_EXTRA_CHECKS, *args.checks]
    milestone = re.fullmatch(r"M[0-9]+", args.task)
    if args.prepared_report and (
        args.progress != "verify"
        or (not milestone and not args.manual)
        or args.evidence
    ):
        parser.error(
            "--prepared-report requires verify without --evidence and a manual file for tickets"
        )
    if (args.prepare or args.from_report) and args.progress != "accept":
        parser.error("--prepare and --from-report require accept")
    if args.prepare and args.dry_run:
        parser.error("--prepare cannot be used with --dry-run")
    if not __debug__:
        parser.error("tracker validation requires Python assertions")
    root = Path.cwd()
    files = tracker_files(root)
    if args.progress == "scope":
        if any(
            (
                args.ticket_items,
                args.milestone_items,
                args.commits,
                args.evidence,
                args.manual,
                args.dry_run,
            )
        ):
            parser.error("scope accepts only check selection flags")
        if milestone:
            milestone_rows(check_tracker(root, files), args.task)
        else:
            task_sections(files, args.task)
        print(check_scope(args.checks))
        return
    if args.progress in ("verify", "accept"):
        print(check_scope(args.checks), file=sys.stderr)
    if args.progress in ("verify", "accept") and milestone:
        if args.progress == "verify" and args.dry_run:
            parser.error("use MILESTONE verify --all [--manual PATH]")
        run_milestone(root, files, args)
        return
    if args.progress == "accept":
        accept(root, files, args)
        return
    if args.progress == "verify":
        if args.ticket_items or args.milestone_items or args.commits or args.dry_run:
            parser.error("verify does not accept tracker updates or --dry-run")
        task_sections(files, args.task)
        if args.prepared_report:
            PreparedCheck(
                root, args.task, args.manual, args.checks, args.prepared_report
            ).run()
            return
        output = None
        if args.evidence is not None:
            output = new_evidence(root, args.evidence)
        draft = verify(root, args.task, checks=args.checks, manual=args.manual)
        if output is None:
            sys.stdout.write(draft)
        else:
            create_evidence(output, draft)
        return
    if args.checks or args.manual is not None:
        parser.error(
            "--check, --offline, --all and --manual require TASK scope, verify or accept"
        )
    if args.progress in {"summary", "list"}:
        if (
            args.ticket_items
            or args.milestone_items
            or args.commits is not None
            or args.evidence is not None
        ):
            parser.error(f"{args.progress} does not accept updates")
        if args.progress == "summary":
            if args.dry_run:
                parser.error("summary is read-only")
            summary(root, files, args.task)
            return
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
        preview(root, files, changes)
    else:
        apply(root, files, changes)
        print(f"{args.task} {args.progress} ({len(changes)} files updated)")


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, ValueError, OSError, csv.Error, KeyError) as exc:
        sys.exit(f"progress: {exc}")
