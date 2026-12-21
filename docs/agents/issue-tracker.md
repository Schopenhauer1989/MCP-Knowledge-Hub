# Issue tracker

Share only `spec.md`, `map.md` and Markdown tickets under `issues/` in each `.scratch/<feature-slug>/` directory. Git ignores other scratch data. Keep private inputs and logs out of shared files.

- Use one directory per feature at `.scratch/<feature-slug>/`.
- Store the spec in `.scratch/<feature-slug>/spec.md`.
- Store each implementation issue in its own file at `.scratch/<feature-slug>/issues/<NN>-<slug>.md`. Start numbering at `01`.
- Record triage state on a `Status:` line near the top of the issue using the values in [Triage labels](triage-labels.md).
- Append comments under `## Comments`.

## Publish or fetch a ticket

To publish, create the spec or issue at its designated path, creating directories as needed. To fetch, read the referenced file. When the feature is known and only a ticket number is given, look up that number in the feature's `issues/` directory.

## Test boundaries

For `to-tickets`, propose public test boundaries during ticket review and invite explicit confirmation alongside the breakdown. Use the optional section below before `## 验收条件`. Each bullet names the public interface, the observable behaviour and the exclusions.

```markdown
## 测试边界

待确认

- 通过……检查……。排除……。
```

After explicit user confirmation, label the approved bullets `用户已确认（YYYY-MM-DD）`. Keep new or changed bullets under `待确认` until the user approves them. Approval of the breakdown, triage status and progress alone do not confirm test boundaries. See [M0-02](../../.scratch/m0-foundation/issues/02-profile-resolution.md#测试边界).

For `implement` and `tdd`, read the ticket's `## 测试边界` before writing tests. Reuse unchanged user-confirmed boundaries without asking again. For missing, pending or changed boundaries, present only the outstanding scope and wait for user confirmation before testing it. Record the confirmed scope and date in the ticket.

## Implementation progress

Keep `Status:` for triage. For milestone tickets, start the title with the ticket number and task ID, as in `# 03: M0-03`. Start with `Progress: pending` and put checkboxes under `## 验收条件`.

From the repository root, run `uv run --locked python -m tools.progress TASK STATE` to sync the ticket, [task sheet](../../planning/tasks.csv) and milestone. Add `--dry-run` to validate and preview the diff. The command runs the [tracker check](../../tests/test_issue_tracker.py) before and after writing. For manual edits run `uv run --locked pytest -q tests/test_issue_tracker.py`.

1. Set `in-progress` when starting a ticket whose dependencies are all `completed`. Switch to `verifying` for acceptance.
2. After review and fixes, run `uv run --locked python -m tools.progress TASK verify` from a clean Git checkout. It runs `make check` and prints Markdown with the checked HEAD, environment and JUnit counts. Run any remaining checks on the same HEAD. If HEAD changes, verify the new commit.
   - Add `--offline` for the [offline model and AC04 checks](../14-deployment.md#本地向量模型). Repeat `--check` for additional `check-*` Make targets that write pytest reports to `JUNIT_XML`, for example `--check check-tokenizers`. Suites can overlap.
   - Use `--manual /path/to/observations.md` to replace the manual template with a reviewed, redacted Markdown section including observations, conclusions and limits. Keep the input outside the checkout or in ignored scratch space.
   - Add `--evidence docs/verification/TASK.md` to create a new file without overwriting earlier evidence. When integrating under a worktree lock, redirect stdout outside the checkout and bring the record into the completion step.
3. Run `uv run --locked python -m tools.progress TASK list` to see the numbered checklists. Ticket and milestone numbers are independent. Pass only verified numbers, for example `verifying --ticket-items 1,3 --milestone-items 1`. Record gaps and failures under `## Comments`. Keep `verifying` or use `blocked` with the blocker and next step.
4. Use `completed --commits HASH[,HASH...] --evidence PATH` with the reviewed implementation and fix hashes and repository-relative evidence path. You can tick the last verified items in the same command. Both lists must be complete. In a Git checkout the tool compares the evidence with HEAD when recording completion. The tracker check validates historical commit formats without requiring Git history, including in source archives. Commit the tracker update separately.

## Wayfinding

- Keep the map at `.scratch/<effort>/map.md` and one child ticket per file under `.scratch/<effort>/issues/`.
- Put the question in the child ticket body. Use `Type:` with `research`, `prototype`, `grilling`, or `task`.
- Record dependencies on a `Blocked by: NN, NN` line. A ticket is unblocked once all listed tickets are resolved.
- Pick the first open, unblocked, unclaimed ticket by number. Set `Status: claimed` before starting.
- To resolve a ticket, append `## Answer`, set `Status: resolved`, and add a summary and link under `## Decisions so far` in the map.
