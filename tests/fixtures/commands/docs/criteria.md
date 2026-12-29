# Criteria

## Building blocks

- **Generated files** (only scripts write them): `CHANGELOG.md`.

## Size

- the files can be named: ≤6 files in one module

## Operating modes

- **Run limits:** a grant run stops when its last **2** progress entries are all `blocked` or `failed` (K), **2** `parked` entries have come (park breaker) or **6** hours have passed (T). It starts at most **1** backlog item (starts cap).

## Context

- **Stale item:** no log line in the last 30 days.
- **Stale project.md:** last refreshed more than 25 days ago.
- **Stale memory:** a memory file last modified more than **15** days ago.
- **Aged deferral:** a `check deferred to` line more than **10** days old.
- **Inbox triage due:** at least **3** entries, or an `on:` date older than **7** days. Entries kept within the last **5** days count toward neither.
- **Consolidation due:** a project's open top-level items reach **2**, and the last tidy was at least **3** days ago; or the last tidy was at least **12** days ago.
- **Sessions:** a session silent for **180** minutes is stale (claim TTL).
- **Stalled agent run:** no report **30** minutes after its brief.
- **Size budgets:** `CLAUDE.md` at most **200 lines**, each `SKILL.md` at most **500 lines**, each skill description at most **1,536 characters**, `docs/criteria.md` at most **30,000 characters**; lint warns at **90%**.
- **Hand off:** context fill reaches **50%**.

## Agents and parallelism

- **Model policy:** a skill spawning a custom agent for an L item passes `model: opus`.
- **Review scaling:**
  - M: two finders: correctness; tests

## Calibration

**When:** after 2 items have reached `done` and at least 5 days have passed, or when the same trigger has fired 2 times.

| Date | Change |
|---|---|
| {{date-15d}} | Initial values set |
| {{date-1d}} | `CLAUDE.md` size budget 100 → 200 |
