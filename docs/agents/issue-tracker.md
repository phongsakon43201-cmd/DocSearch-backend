# Issue tracker: Local Markdown

Issues and plans for this repository live as Markdown files under `.scratch/`.

## Conventions

- One effort per directory: `.scratch/<feature-slug>/`.
- A spec, when present, is `.scratch/<feature-slug>/spec.md`.
- Each issue is `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01`.
- Each issue has `Type:`, `Status:`, and `Blocked by:` fields near the top. Types are `research`, `prototype`, `grilling`, or `task`.
- Comments and implementation findings can be appended under headings in the relevant issue.

## Wayfinding operations

- **Map**: `.scratch/<effort>/map.md`, with Destination, Notes, Decisions so far, Not yet specified, and Out of scope sections.
- **Child ticket**: one file per ticket under `.scratch/<effort>/issues/`; the ticket title is its heading and the question/scope is in the body.
- **Blocking**: `Blocked by: 01, 02` lists ticket numbers that must be resolved before this ticket is unblocked. A ticket is unblocked when every listed blocker has `Status: resolved`.
- **Frontier**: scan issue files by number for tickets that are open, unblocked, and unclaimed.
- **Claim**: set `Status: claimed` before starting work. An open, unassigned ticket is unclaimed.
- **Resolve**: append findings under `## Answer`, set `Status: resolved`, and add a short linked gist to the map's Decisions so far.
- For implementation milestones in a mapped roadmap, `Status: open` means unclaimed and available; `Status: blocked` means waiting on the listed tickets.
