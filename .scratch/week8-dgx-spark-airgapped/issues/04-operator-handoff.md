# 04: Install and hand off the DGX Spark deployment

Type: task
Status: resolved
Blocked by: 01, 02, 03

**What to build:** An operator can follow a safe guided install and find the frozen Engineer 2 contracts and verified PST mock fixture.

- [x] Wizard gates destructive or deployment steps and keeps secret entry hidden.
- [x] Backup, restore, and maintenance cadence are documented for operators.
- [x] Handoff summary indexes the frozen contracts and sample PST output.

## Answer

Added the guided installer and explicit backup/restore script, along with an operator cadence and integration-contract handoff index. The generated PST mock fixture matches a fresh UTF-8 `pst_extractor.py --mock` run.
