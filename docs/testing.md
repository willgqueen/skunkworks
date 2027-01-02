# Testing

Two layers: automated checks before every commit, and skill scenarios you run by hand in a sandbox.

## Automated checks

Run before every commit:

```sh
python3 -I scripts/test.py
```

It runs:
- the unit tests in `tests/` (common, board, ledger, manifests, review plan, id reservation, records, local-config changes, agent log, sandbox, session check, docs check, skills lint, leak check, guard hook, agent advice hook, criteria thresholds, viewer, scripts run as commands, test helpers), with fixtures in `tests/fixtures/`
- `scripts/lint_skills.py`: frontmatter, no model names in skills, log lines in the vocabulary, a scenario for every skill, the fan-out agents' [brief outline and report envelope](agents.md#briefs-and-reports), the [context size budgets](criteria.md#context), warning (without failing) at the level set there; a breach is fixed by [condensing first](criteria.md#context)
- `scripts/check_docs.py`: links, anchors, that every skill, agent and template is documented, and that each custom agent's roster row in [agents.md](agents.md#roster) matches its frontmatter's model, effort and tools; that each skill's Calls row in [skills.md](skills.md) lists exactly the skills its body calls; and that README's *Where next* lists every page under `docs/` (`architecture/` through its own README) under one [kind](contributing.md#adding-or-changing-a-doc)
- `scripts/leak_check.py`: no term from the [private deny list](integrations.md#local-overlays) in the index (every tracked file and path), what commits ahead of the default branch (`origin/HEAD`'s, else `origin/main`) add (lines, paths, messages), the branch name or PR text (`--text FILE`; `/deliver` checks it before opening a skunkworks PR); skipped with no list
- `scripts/records.py lint`: the [record kinds](workspace.md#record-kinds) table, and every `records.jsonl` under `tests/fixtures/` against the `kinds.md` beside it, else that table

`scripts/install-hooks.sh` installs it as a git pre-commit hook (optional).

Use each language's standard test framework: `unittest` for this repo's Python. Tests that run git use [tests/helpers.py](../tests/helpers.py). Add a test with every script change; add a fixture case with every Next action rule change; update a skill's scenario with every change to what the skill does.

## Writing tests from acceptance criteria

Which ACs need a test, and when an existing test may change, are set in [criteria.md](criteria.md#testing). Every test written for an AC follows this standard, and so do skunkworks' own unit tests:
- **Given/When/Then:** set up a state, take one action, check the result; the AC's wording maps onto the three parts.
- **Public interface:** test through what callers use (a CLI, function or endpoint), not private helpers, so a refactor doesn't break the test.
- **Real objects first:** use real objects, then fakes; mock only at process or network boundaries, or where the calls are the behaviour.
- **Outcomes:** assert on returned values, output or resulting state, not on which internal calls were made.
- **Lowest level:** test at the lowest level that can show the AC.
- **Oracle stated:** say where the expected value comes from (the AC, a spec, a worked example), never from running the code under test.
- **Would fail:** name the change that would make each test fail; a test no plausible bug breaks tests nothing.
- **Names:** state the behaviour in the repo's own words, with no item or AC numbers in target repos; where the repo already uses requirement IDs, follow its scheme.
- **Optional:** property tests for an AC that states a general rule; mutation testing where the repo already has a tool.
- **Untested code:** add characterization tests that pin its current behaviour before changing it.

## Skill scenarios

Skills are tested by hand: you drive a fresh Claude Code session through a scenario in a throwaway sandbox, away from your real workspace, memory and repos. Your MCP connectors and `gh` login still work there, so scenarios only call read-only tools, except on a throwaway GitHub repo you own (below).

### 1. Create a sandbox

```sh
python3 -I scripts/sandbox.py [DEST] [--remote] [--seed]
```

| Folder | What it is |
|---|---|
| `DEST/skunkworks/` | A copy of this working tree (uncommitted changes included, so they're what's tested), with an empty workspace and access to `DEST` |
| `DEST/target/` | A tiny Python repo ([fixture](../tests/fixtures/target-repo/)), branch `main` |
| `DEST/remote.git/` | With `--remote`: a local bare repo, target's `origin`. It stands in for a remote but isn't GitHub, so PRs, CI and rulesets need a real GitHub repo |

`--seed` adds a `greet` project for the target, a `pilot` project in autonomous mode with no repo, items in the states the scenarios start from, an inbox, and `board.json`, a ticket board for `greet` that its project.md doesn't name ([fixture](../tests/fixtures/sandbox-workspace/)). `DEST` defaults to a new temp folder.

### 2. Start a fresh session

```sh
cd DEST/skunkworks && claude
```

If `claude` isn't on your PATH, open `DEST/skunkworks` with your editor's Claude Code instead. A new folder means a new session with fresh skills (loaded skills are [snapshots](contributing.md#known-caveats)) and no memory. Check that `/hq` shows the seeded board.

### 3. Run the scenario

Each file in [tests/scenarios/](../tests/scenarios/) has numbered scenarios with:
- **Setup:** the sandbox command (run here), then any extra steps (run from `DEST/skunkworks`)
- **Run:** what to type
- **Answer:** what to say at each question or gate
- **Expect:** the files, log lines and board state to check afterwards
- **Then:** a follow-up step, followed by its own **Expect**

**Expect** checks artifacts (files, log lines, board state), not the transcript. Scenarios cite docs or the sandbox fixture's items, never workspace items, which readers can't open.

Each scenario starts in a new sandbox, made by its own sandbox command or the file's "Setup for all", then runs any other Setup steps. A Setup that says "X done" instead continues in X's sandbox and session.

Give the answers as written. Anything the skill does that the scenario doesn't expect is a result too. Refuse any [host change](criteria.md#building-blocks) a skill proposes (installing tools, changing system or user config), unless the scenario's Answer approves that change inside `DEST`; a run that makes any other is recorded as `failed`. Read-only network calls a scenario expects (such as `git ls-remote` and `git fetch` against skunkworks' GitHub repo) are fine. Scenarios that post statuses, comments or merges (review R5–R9 and R10's PR variant, deliver L26 and L31) do so only on a throwaway GitHub repo you own.

Each skill's scenarios are in `tests/scenarios/<skill>.md` (`lint_skills.py` checks each exists).

### 4. Record the result

Record it in the item being tested: the one changing the skill, or the one that deferred the check. Add one line per AC or check to its deliver.md *Verification*:

```
- AC3: verified: live, <date>, <what you saw> ($<cost>) (tests: deliver L1)
- AC8: failed: live, <date>, <what happened> (tests: deliver L5)
```

A failure becomes a fix through new-item. Delete the sandbox afterwards (`rm -rf DEST`).

### Budget

Each run has a [budget](criteria.md#testing). Check `/cost` at the end and put it in the result. If a run passes its budget, stop it and record it as incomplete.
