# Skunkworks

The control center for orchestrating software work (ideation → planning → architecture → delivery). Claude Code always runs from here; target repos in `~/repos` (and elsewhere, via `/add-dir`) are worked on as additional directories.

## Layout

- `.claude/skills/<name>/SKILL.md`: skills, each callable as `/<name>`
- `.claude/agents/`: the custom agents (implementer, reviewer, verifier, researcher, architect, challenger); roster in `docs/agents.md`
- `.claude/hooks/`: the guard hook and its MCP allowlist (subagents can't act outward), and the agent-launch hook (denies general-purpose, fork and `claude` agents and model-policy slips, reminds otherwise)
- `.claude/settings.json`: project settings, including access to the folder that holds this repo (`~/repos`)
- `templates/workspace/`: templates for workspace files
- `scripts/`: python3 scripts (shared helpers in `common.py`, board with its `runs.py`, `staleness.py` and `leftovers.py`, grant, ledger, review manifests, review plan, review status, item id reservation, shared records, agent log, status line, session check, session board, slots, local-config changes, docs check, skills lint, leak check, test runner, test sandbox, viewer and its page in `scripts/viewer/`)
- `tests/`: unit tests, fixtures and skill scenarios ([docs/testing.md](docs/testing.md))
- `.github/workflows/`, `ci/templates/`, `renovate.json`: the shared CI workflows, caller templates and Renovate config (docs/ci.md)
- `templates/repo/`: templates for what goes into target repos (commit messages, PR descriptions)
- `docs/process.md`: the method (phases, gates, sizing, shared phase skill steps, parallel sessions)
- `docs/criteria.md`: every condition skills branch on, with calibration rules
- `docs/agents.md`: the agent roster, parallelism, briefs and reports, the guard on subagents and the agent-launch checks
- `docs/workspace.md`: the workspace layout, records and log vocabulary
- `docs/skills.md`: every skill, its arguments and the skills it calls
- `docs/how-to.md`: recipes for common tasks
- `docs/contributing.md`: how to change this repo
- the full docs index: [README.md](README.md#where-next)
- `workspace/`: **gitignored** local planning data

## Rules

- **Be succinct and direct in everything.** Write the shortest complete version of code, comments, docs, specs and replies. Code comments: none by default; only a non-obvious why (constraint, workaround, external reason), never what the code does, since comments drift from the code; a target repo's own convention overrides. No restating, hedging or filler.
- Specs, plans, notes and logs live only in `workspace/`; target repos receive only their own code, tests and docs ([containment rule](docs/workspace.md#the-containment-rule)).
- When working in a target repo, use absolute paths (`git -C <repo>`, or `cd` in the same command), and follow that repo's own `CLAUDE.md`. Read it explicitly, because files in additional directories may not load automatically.
- Build bottom-up: a new composite workflow should call existing skills, not duplicate them.
- Skills that create workspace files start from `templates/workspace/`.
- Every change updates the docs it affects, in the same change, and passes `python3 -I scripts/test.py` (unit tests, skills lint, docs check, leak check, records lint) before it's committed. [docs/contributing.md](docs/contributing.md) is the guide.
- Every PR Claude opens gets a full `/review` pass at its head, and after every later push, before it's reported ready or merged ([criteria.md](docs/criteria.md#merge-rule)).
- **Reviews are exhaustive.** Any review, audit or verification covers its whole scope and reports coverage; partial work is reported as incomplete ([criteria.md](docs/criteria.md#complete-coverage)).
- Every question to the user follows [docs/criteria.md#questions](docs/criteria.md#questions), and every recorded or applied answer follows [#answers](docs/criteria.md#answers).
- Skills never define their own thresholds or conditions. They link to [docs/criteria.md](docs/criteria.md), so calibrating it updates every skill.

## Compact instructions

When compacting, keep: the active item and its phase, unmerged PRs, decisions pending with the user, the active grants, and any outward action authorized but not yet taken. A SessionStart hook re-adds what is waiting on the user and the active grants (`board.py --waiting`).
