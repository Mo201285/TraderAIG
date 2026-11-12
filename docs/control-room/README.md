# TraderAIG Control Room

The Control Room integrates the DocoTradeAIG review package with the primary
repository at `C:\projac\TraderAIG`. It provides navigable audit/spec/decision
snapshots and a small, validated tactical task ledger.

## Authority and freshness

- `PROJECT_MAP.md` remains the sole strategic roadmap and decision log.
- Repository code, tests, and current runtime evidence remain the source of
  implementation truth.
- `ledger/tasks.yaml` tracks tactical work only; it does not duplicate or
  replace milestones in `PROJECT_MAP.md`.
- The imported documents are preserved as source snapshots. Their claims are
  historical and unverified against the current worktree until a task records
  fresh evidence. An imported `pending` task means "revalidate", not "a defect
  has been confirmed".
- The snapshot metadata records the repository revision used at import and
  states that the source audit commit was not recorded. Do not describe the
  snapshot as a current audit.

## Contents

- [Audits](./audits/) — repository-reality findings and subsystem audits.
- [Specifications](./specs/) — ForTraders and Tournament Hub target models.
- [Decisions](./decisions/) — provisional execution-authority decision record.
- [Acceptance gates](./gates/) — explicit completion criteria.
- [Sprint material](./sprints/) — historical plans, backlogs, and worklogs.
- [Source index](./SOURCE_INDEX.md) — original DocoTradeAIG navigation index.
- [Snapshot manifest](./ledger/manifest.yaml) — provenance and freshness limits.
- `ledger/snapshot.sha256` — integrity check for unchanged imported documents.
- [Task ledger](./ledger/tasks.yaml) and [blockers](./ledger/blockers.yaml).

## Daily workflow

Run from the repository root:

```powershell
python scripts\control_room.py validate
python scripts\control_room.py next
python scripts\control_room.py show S1-A1
python scripts\control_room.py start S1-A1
python scripts\control_room.py review S1-A1 --evidence docs/control-room/audits/EXECUTION_AUTHORITY_PROOF.md
python scripts\control_room.py done S1-A1
```

`review` requires an existing evidence path in the repository; `done` requires
that review evidence, completed dependencies, and resolved linked blockers.
Evidence must be refreshed and attributable to the current work before closure.
For a blocker, use `python scripts\control_room.py block <TASK_ID> --blocker-id
<ID> --reason "..."`; resolve it only with
`python scripts\control_room.py resolve-blocker <ID> --evidence <PATH>`, then
return the task to the ready queue with `python scripts\control_room.py unblock
<TASK_ID>`.

The validator is also run in CI. It checks ledger shape, references, dependency
integrity/cycles, repository paths, blocker links, evidence for closed work,
and hashes for the preserved document snapshots. It does not certify the
underlying audit conclusions.
