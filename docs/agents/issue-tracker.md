# Issue tracker

Share only `spec.md`, `map.md` and Markdown tickets under `issues/` in each `.scratch/<feature-slug>/` directory. Git ignores other scratch data. Keep private inputs and logs out of shared files.

- Use one directory per feature at `.scratch/<feature-slug>/`.
- Store the spec in `.scratch/<feature-slug>/spec.md`.
- Store each implementation issue in its own file at `.scratch/<feature-slug>/issues/<NN>-<slug>.md`. Start numbering at `01`.
- Record triage state on a `Status:` line near the top of the issue using the values in [Triage labels](triage-labels.md).
- Append comments under `## Comments`.

## Publish or fetch a ticket

To publish, create the spec or issue at its designated path, creating directories as needed. To fetch, read the referenced file. When the feature is known and only a ticket number is given, look up that number in the feature's `issues/` directory.

## Implementation progress

Keep `Status:` for triage. Track implementation separately with `Progress:` using the [milestone states](../../planning/milestones.md#状态约定). Use `pending` (待开发), `in-progress` (进行中), `verifying` (待验证), `blocked` (受阻) or `completed` (通过). A dependency is satisfied when its progress is `completed`.

1. When starting an unblocked ticket, set `Progress: in-progress`. Switch to `verifying` for acceptance.
2. After review and fixes, run `make check` and the ticket-specific checks. Tick only verified criteria. Record failures and unverified items under `## Comments`.
3. Mark `Progress: completed` once every criterion passes. Record the implementation and fix hashes on `Commits:` and the repository-relative evidence path on `Verification:`. For outstanding criteria, keep `verifying` or use `blocked` with the blocker and next step.
4. Mirror progress and evidence in the corresponding [task sheet](../../planning/tasks.csv) row and milestone task section. Run `uv run --locked pytest -q tests/test_issue_tracker.py` after editing all three records. Commit the tracker update separately so it can reference the reviewed commits.

For milestone tickets, start the title with the ticket number and task ID, as in `# 03: M0-03`. Put checkboxes under `## 验收条件`. For completed tasks, list comma-separated commit hashes on `Commits:` and link the milestone's `通过` label to the same file as `Verification:` and the CSV evidence column. The [tracker check](../../tests/test_issue_tracker.py) runs in `make check` and accepts pending plan entries without tickets. It checks hash format only so it also works in shallow clones and source archives.

## Wayfinding

- Keep the map at `.scratch/<effort>/map.md` and one child ticket per file under `.scratch/<effort>/issues/`.
- Put the question in the child ticket body. Use `Type:` with `research`, `prototype`, `grilling`, or `task`.
- Record dependencies on a `Blocked by: NN, NN` line. A ticket is unblocked once all listed tickets are resolved.
- Pick the first open, unblocked, unclaimed ticket by number. Set `Status: claimed` before starting.
- To resolve a ticket, append `## Answer`, set `Status: resolved`, and add a summary and link under `## Decisions so far` in the map.
