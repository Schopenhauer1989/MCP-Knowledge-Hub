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

For milestones involving external clients, packaging, local models or CI, run [the relevant readiness checks](../13-testing.md#里程碑环境预检) when mapping dependencies. Continue with independent tickets while resolving missing prerequisites.

Start with `uv run --locked python -m tools.progress M4 summary` for the target milestone. It resolves ticket paths by task ID. The ready list includes pending `ready-for-agent` tickets with completed prerequisites and confirmed test boundaries. Check the linked scope before testing. Counts and readiness belong to this checkout. A separate notice identifies accepted versions in other local worktrees missing here, including blocked prerequisites. Check the indicated branch before scheduling duplicate work.

Keep `Status:` for triage. For milestone tickets, start the title with the ticket number and task ID, as in `# 03: M0-03`. Start with `Progress: pending` and put checkboxes under `## 验收条件`.

From the repository root, run `uv run --locked python -m tools.progress TASK STATE` to sync the ticket, [task sheet](../../planning/tasks.csv), milestone and any existing local [generated handbook](../../DEVELOPMENT.md#本地检查). Add `--dry-run` to validate and preview the diff. The command runs the [tracker check](../../tests/test_issue_tracker.py) before and after writing. For manual edits run `uv run --locked pytest -q tests/test_issue_tracker.py`.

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

`accept` runs `make check`, ties the evidence to the checked HEAD and commits only the tracker changes and new `docs/verification/TASK.md`. Use `--dry-run` to run the checks and preview the diff without recording it. Use `--all` with [cached models](../14-deployment.md#本地向量模型) for all local Make suites. Preview the selected targets and the remaining candidate checks with `uv run --locked python -m tools.progress M6 scope --all`. For individual suites, use `--offline` for local models and AC04 or repeat `--check` for Make targets with JUnit output. Each target runs once. Suites can overlap.

**Under a worktree lock**, add `--prepare DIR` to the acceptance command in the task checkout. Choose a new directory outside both checkouts. For tickets whose reviewed commits touch the runtime packages, dependency declarations or lock file, preparation runs `make check-base-install` first. A failure leaves the handoff directory uncreated. Full verification and recording still run under the lock. For a task created with the worktree helper, hand the merger the printed `handoff.json` path. From the original integration checkout run

```sh
python3 /path/to/worktree.py finish --handoff DIR/handoff.json
```

Keep the directory for retries. If the reviewed task tip or prepared files change, review the changes and prepare a new directory. For manual checkouts the scripts still run directly. If integration is blocked, run `bash DIR/check.sh` in the clean task checkout. A later `finish` can reuse a successful check in that same checkout. The generated scripts bind the report to HEAD, check targets, scripts, observations and environment. Changing any of these requires fresh checks. Use a new preparation directory to force a full run.

After recording, the helper calls the check script again. It validates the tracker alone when the commit contains exactly the generated tracker edits and default evidence. Other changes require the full suite. The evidence keeps the implementation's verified HEAD.

**For separate verification**, `TASK verify` accepts the same checks and optional `--manual`. It prints a report or creates a new file with `--evidence PATH`. To record previously reviewed evidence, use `TASK completed --commits HASH[,HASH...] --evidence PATH` with any remaining verified items and commit the tracker update separately. In a Git checkout completion requires the evidence to match HEAD. Source archives only validate historical commit formats.

## Milestone acceptance

After all tickets are complete, review the combined changes and fix findings on the integration branch. For each interaction spanning tickets, check the shared scenario on the combined result at the confirmed public boundaries. Record the observed outcome once and link it from the participating tickets when needed.

Prepare [cached models](../14-deployment.md#本地向量模型) and locked dependencies in both checkouts. Substitute the target milestone for M3. Pass the same reviewed, redacted observations to both commands. Omit `--manual` when the review is already filed at `docs/verification/M3-review.md`.

- For a review-fix worktree, use `uv run --locked --extra zh --extra ja python -m tools.progress M3 verify --all --manual PATH` as the helper's verification command. It runs the [local suites](../13-testing.md#公共契约回归) and prints the draft. Verify [candidate CI](../13-testing.md#持续集成) separately when required.
- On the clean integration tip, run `uv run --locked --extra zh --extra ja python -m tools.progress M3 accept --all --manual PATH`. Add `--dry-run` to preview. Acceptance commits the versioned report and preserves ticket evidence.

For local delivery with an outer worktree, include the destination tip in the integration checkout and review the combined result first. Add `--prepare DIR` to the milestone acceptance command and pass its handoff to [the same finish command](#record-acceptance) from the destination checkout. A changed implementation requires a new review and preparation. The second check accepts only the single evidence commit on the reviewed version. After delivery, run `make docs` in the destination if its local handbook exists, then confirm the version with `M3 summary`.

A successful check or preview can be reused across worktrees of the same repository. The commit, observations, targets, dependency versions, tools and environment must match. On a miss, stderr names the changed input categories or reports a missing or incompatible receipt. Values stay private. Changed inputs trigger another run. Both commands check the tracker and local model cache.

Check timings, slow tests, skip categories and available temporary space in the report. The actual temporary path stays on the console. For a failed Make target or invalid JUnit, inspect the last local summary at `$(git rev-parse --absolute-git-dir)/last-check-failure.json` in the checkout that ran the checks. It omits test output and exception text.

For a pytest failure inspect `$(git rev-parse --absolute-git-dir)/test-failures/` before removing that worktree. The hook retains the last 20 failures across successful retries, including bounded stage summaries from the test's temporary Trace stores when available. Model flags indicate default cache file presence only. Custom stage names, test parameters and exception text are omitted.

Use `M3 summary` to inspect accepted versions. Each record covers its own verified commit. Consult the [acceptance matrix](../../planning/acceptance-criteria.md) separately for release requirements and unverified Live services.

## Wayfinding

- Keep the map at `.scratch/<effort>/map.md` and one child ticket per file under `.scratch/<effort>/issues/`.
- Put the question in the child ticket body. Use `Type:` with `research`, `prototype`, `grilling`, or `task`.
- Record dependencies on a `Blocked by: NN, NN` line. A ticket is unblocked once all listed tickets are resolved.
- Pick the first open, unblocked, unclaimed ticket by number. Set `Status: claimed` before starting.
- To resolve a ticket, append `## Answer`, set `Status: resolved`, and add a summary and link under `## Decisions so far` in the map.
