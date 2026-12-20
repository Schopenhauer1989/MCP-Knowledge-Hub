# Issue tracker

Issues and specs are stored as Markdown under `.scratch/`.

- Use one directory per feature at `.scratch/<feature-slug>/`.
- Store the spec in `.scratch/<feature-slug>/spec.md`.
- Store each implementation issue in its own file at `.scratch/<feature-slug>/issues/<NN>-<slug>.md`. Start numbering at `01`.
- Record triage state on a `Status:` line near the top of the issue using the values in [Triage labels](triage-labels.md).
- Append comments under `## Comments`.

## Publish or fetch a ticket

To publish, create the spec or issue at its designated path, creating directories as needed. To fetch, read the referenced file. When the feature is known and only a ticket number is given, look up that number in the feature's `issues/` directory.

## Wayfinding

- Keep the map at `.scratch/<effort>/map.md` and one child ticket per file under `.scratch/<effort>/issues/`.
- Put the question in the child ticket body. Use `Type:` with `research`, `prototype`, `grilling`, or `task`.
- Record dependencies on a `Blocked by: NN, NN` line. A ticket is unblocked once all listed tickets are resolved.
- Pick the first open, unblocked, unclaimed ticket by number. Set `Status: claimed` before starting.
- To resolve a ticket, append `## Answer`, set `Status: resolved`, and add a summary and link under `## Decisions so far` in the map.
