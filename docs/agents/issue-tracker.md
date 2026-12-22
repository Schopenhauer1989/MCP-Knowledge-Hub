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

From the repository root, run `uv run --locked python -m tools.progress TASK STATE` to sync the ticket, [task sheet](../../planning/tasks.csv), milestone and [generated handbook](../../README.md#本地检查). Add `--dry-run` to validate and preview the diff. The command runs the [tracker check](../../tests/test_issue_tracker.py) before and after writing. For manual edits run `uv run --locked pytest -q tests/test_issue_tracker.py`.

1. Set `in-progress` when starting a ticket whose dependencies are all `completed`. Switch to `verifying` for acceptance.
2. After review and fixes, use `uv run --locked python -m tools.progress TASK list`. Ticket and milestone numbers are independent. Mark only verified items, for example `verifying --ticket-items 1,3 --milestone-items 1`. Record gaps under `## Comments` and keep the task `verifying` or `blocked` until resolved.
3. Review the observations, reproduction commands, conclusions and limits in a redacted Markdown file outside the checkout or in ignored scratch space. Run any task-specific checks on the same commit. Recheck observations if the implementation changes.

### Record acceptance

From a clean checkout, use the reviewed implementation and fix hashes and the remaining verified item numbers. Both checklists must be complete after the update.

```sh
uv run --locked python -m tools.progress TASK accept \
  --manual /path/to/observations.md --commits HASH[,HASH...] \
  --ticket-items 1,2 --milestone-items 1
```

`accept` runs `make check`, ties the evidence to the checked HEAD and commits only the tracker changes, regenerated handbook and new `docs/verification/TASK.md`. Use `--dry-run` to run the checks and preview the diff without recording it. For CI coverage, use `--all` with [cached models](../14-deployment.md#本地向量模型). For individual suites, use `--offline` for local models and AC04 or repeat `--check` for Make targets with JUnit output. Each target runs once. Suites can overlap.

**Under a worktree lock**, add `--prepare DIR` to the acceptance command in the task checkout. Choose a new directory outside both checkouts. This copies the observations and prepares scripts without running checks or committing. From the original checkout, use absolute paths with the worktree helper.

```sh
python3 /path/to/worktree.py finish --record DIR/record.sh TASK_PATH -- bash DIR/check.sh
```

Keep the directory for retries. If integration is blocked, run `bash DIR/check.sh` in the clean task checkout. A later `finish` can reuse a successful check in that same checkout. The generated scripts bind the report to HEAD, check targets, scripts, observations and environment. Changing any of these requires fresh checks. Use a new preparation directory to force a full run.

After recording, the helper calls the check script again. It validates the tracker alone when the commit contains exactly the generated tracker and handbook edits and default evidence. Other changes require the full suite. The evidence keeps the implementation's verified HEAD.

**For separate verification**, `TASK verify` accepts the same checks and optional `--manual`. It prints a report or creates a new file with `--evidence PATH`. To record previously reviewed evidence, use `TASK completed --commits HASH[,HASH...] --evidence PATH` with any remaining verified items and commit the tracker update separately. In a Git checkout completion requires the evidence to match HEAD. Source archives only validate historical commit formats.

## Milestone acceptance

After all tickets are complete, review the combined changes and fix findings on the integration branch. For each interaction spanning tickets, check the shared scenario on the combined result at the confirmed public boundaries. Record the observed outcome once and link it from the participating tickets when needed.

Run `uv run --locked python -m tools.progress M3 accept --all` from the clean reviewed checkout, substituting the target milestone. Supply redacted review observations with `--manual PATH` unless the review is already filed at `docs/verification/M3-review.md`. Use `--dry-run` to run checks and preview the evidence. The command runs the [CI suites](../13-testing.md#公共契约回归) with cached models and commits the versioned report and handbook. Existing ticket evidence stays intact.

Use `M3 summary` to inspect accepted versions. Each record covers its own verified commit. Consult the [acceptance matrix](../../planning/acceptance-criteria.md) separately for release requirements and unverified Live services.

## Wayfinding

- Keep the map at `.scratch/<effort>/map.md` and one child ticket per file under `.scratch/<effort>/issues/`.
- Put the question in the child ticket body. Use `Type:` with `research`, `prototype`, `grilling`, or `task`.
- Record dependencies on a `Blocked by: NN, NN` line. A ticket is unblocked once all listed tickets are resolved.
- Pick the first open, unblocked, unclaimed ticket by number. Set `Status: claimed` before starting.
- To resolve a ticket, append `## Answer`, set `Status: resolved`, and add a summary and link under `## Decisions so far` in the map.
