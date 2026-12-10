# Domain docs

This repository uses a single-context domain layout.

## Consumer rules

- Read `GLOSSARY.md` at the repository root before naming or changing domain concepts. If it does not exist yet, proceed without creating it preemptively; `/domain-modeling` creates it when terms are resolved.
- Read relevant architecture decision records (ADRs) under `docs/adr/` before changing an area. If no relevant ADR exists, proceed without flagging the absence; create ADRs when a consequential decision is made.
- Use glossary terms consistently and surface conflicts with existing ADRs rather than silently overriding them.

## File layout

- `GLOSSARY.md` — project vocabulary, at repository root.
- `docs/adr/` — architecture decisions, at repository root.
