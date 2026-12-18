# Criteria

The single source for every condition that skills and the process branch on. Skills link here instead of restating rules.

Numbers marked *(provisional)* are starting guesses. They must be calibrated against real work; see [Calibration](#calibration).

## Building blocks

- **Public interface:** anything used from outside the module or repo that changes it: HTTP/RPC endpoints, CLI commands, flags and output, a library's exported API, config and env var formats, DB schema, event and message formats, on-disk file formats. Internal functions don't count.
- **Risk area:** stored data (schema, migrations, data backfills), auth, permissions and secrets, payments or money, deletion of user data, deploy and infra config, public interfaces.
- **Item risk:** item.md's `risk:` is `none` or a list of risk areas. Missing or blank means `none` on an S item and a risk area on M or L.
- **Generated files** (written only by scripts): `CHANGELOG.md`.
- **Hard to reverse:** undoing it takes more than reverting the commit. Data has been written or migrated, others already depend on a published interface, there are external side effects (a deploy, a release, sent messages), or other code will be built on top of the choice (framework, datastore, core abstraction).
- **Host change:** installing, upgrading or removing software, interpreters or packages outside a repo's worktree, or changing system or user configuration (shell profiles, global git config, system settings).
  - Not one: the repo's own setup, meaning packages its manifest or lockfile declares, installed into an environment made for the repo (a venv or `node_modules` in its worktree, or one its package manager keeps for it, like Poetry's), what their own install steps download, and the download caches its package manager fills.
  - One: installing into a shared interpreter or bin directory, a tool fetched on the fly (`npx -y`, `uvx`), or a toolchain the repo pins. Checks run with every tool or toolchain auto-fetch off that the tooling allows (for example `RUSTUP_AUTO_INSTALL=0`, `GOTOOLCHAIN=local`, `UV_PYTHON_DOWNLOADS=never`, `COREPACK_ENABLE_NETWORK=0`, `npm_config_yes=false`); a fetch that can't be turned off, such as `./gradlew`'s, is a host change to ask about.
  - It needs the user's explicit approval of that change (what, where, and how it's installed); deliver's per-item authorization never covers one.
- **Boring technology first:** a language, datastore, framework or runtime not already in the project's stack (project.md *Stack*) spends an innovation token, of about three per project *(provisional)*. Each must be justified by the product's real differentiator and recorded in the decision ([guide](architecture/language-and-framework-selection.md#boring-technology)).
- **On the standard CI:** the CI caller's three `uses:` lines (stack, `ci-workflow-lint.yml`, `ci-gate.yml`) call skunkworks' workflows from the owner of skunkworks' `origin`.
- **Owns its CI:** all three of those `uses:` lines call local `./.github/workflows/` files.
- **Partly owned:** a caller with at least one local `./.github/workflows/` `uses:` line that doesn't own its CI: some lines call skunkworks' workflows (from any owner), or a standard line is missing.
- **CI ownership:** a repo should [own its CI](ci.md#owning-your-ci) when any of these holds:
  - a stage the shared workflows must host needs secrets or an `environment` they can't receive, because it has to run inside their lint, test or audit stage itself; a separate caller job (as [`integration.yml`](../ci/templates/extras/integration.yml) adds) and deploy and release stages, which go in a [separate workflow](ci.md#rules), don't count
  - it overrides more than half of its stack's [stage commands](ci.md#shared-workflows) *(provisional)*; setting one to empty counts, unless its default is already empty
  - it has its own maintainers who change CI on their own schedule: CODEOWNERS covers `.github/`

  When a signal's evidence isn't in the repo, `/ci <repo> own` asks the user; adopt only names the signals it can see and never asks. Never automatic: `/ci` recommends it and the user approves per repo.
- **Sensitive content:** never allowed in commit messages, PR text, branch names or code comments in a target repo:
  - secrets: keys, tokens, passwords, connection strings
  - personal data about anyone other than the author's own attribution
  - local machine details: absolute home paths, hostnames
  - internal URLs
  - in skunkworks: client-specific names on the [private deny list](integrations.md#local-overlays)

  Item slugs and plain descriptions of the work are fine.

## Size

Check for L first, then S. Anything else is M.

- **L** if *any* of these hold:
  - acceptance criteria can't be written yet (the problem is unclear)
  - there are ≥2 workable approaches with real trade-offs
  - it spans ≥2 repos, or ≥2 modules and changes a shared contract between them; uniform mechanical edits and docs-only changes don't count (skills and agents are code, not docs)
  - it touches a risk area
  - it needs a new dependency, service or infrastructure
  - it will likely take more than ~6 planned tasks (not review-fix tasks) *(provisional)*
- **S** if *all* of these hold:
  - the files can be named: ≤6 files in one module, or any number for a uniform mechanical edit *(provisional)*
  - the change fits in one sentence
  - no new dependencies
  - no risk area
  - one commit
- An initiative is always L.

**Too thin to size:** you can't say what changes or roughly where. Ask one question; don't guess.

**Re-size trigger:** at any phase, an L condition appears on an S or M item, no L condition holds any longer for an L item, or all S conditions turn out to hold for an M item. Recommend re-sizing; change the size only with the user's agreement, and log it as `- <date>: re-sized <old>→<new>: <condition that triggered it>`.

## Splitting

- **Too big for one item** (propose a split) if any of these hold:
  - more than ~8 planned tasks (not review-fix tasks) *(provisional)*
  - more than ~12 acceptance criteria *(provisional)*
  - ≥3 repos *(provisional)*
  - a too-big signal
- **Too-big signals:**
  - the work joins separate outcomes ("and", a list of workflows)
  - its acceptance criteria span distinct behaviors
  - no demoable state until the end
  - an unresolved unknown (split off an investigation)
  - parts that could be built in parallel
- **Seams**, preferred in this order:
  1. user-visible workflow paths
  2. interfaces or platforms
  3. data variations
  4. rules that can be deferred
  5. a skeleton, then flesh
  6. unknowns, as an investigation first
  7. replaceable pieces of an existing system
- **Never split** by layer (DB, API, UI) or by activity (design, build, test).
- **A good increment** is observable, leaves the system working, can be tested on its own, and depends on as little as possible.
- **Order:** a thin end-to-end skeleton first where the work needs one, then the riskiest parts. Re-cut to remove a dependency before recording it in `depends_on`.
- **Depth:** detail children only as far as the idea's specificity allows. Later slices can stay `proposed` with just an Intent.

## Kind

Kind is the type of work, regardless of size.

- **investigation:** what's delivered is a written answer, not code.
- **initiative:** needs ≥2 items that could each ship on their own.
- **task:** no new intended behavior: a bug fix that restores intended behavior, a chore, a refactor, a dependency bump.
- **feature:** new or changed intended behavior.

## Decisions

- **Significant decision** (ask per [Gaps](#gaps), unless the [operating mode](#operating-modes) says otherwise) if *any* of these hold:
  - it's hard to reverse
  - it touches a public interface or risk area
  - there are ≥2 workable options and the choice changes other tasks or what the user sees
  - it brings in a dependency, pattern or abstraction the repo doesn't already use
- **Minor decision** (decide and record): follows an existing repo pattern, stays inside one task, and is cheap to change later.
- **Architectural decision:** a significant decision that changes the stack (language, framework, runtime), a datastore, a service boundary or infrastructure. It goes through `/architect`.
- When it's unclear which applies, treat it as significant.

## Gaps

- **Scope-changing gap** (ask the user, or park per the [operating mode](#operating-modes)): the answer would add or remove an acceptance criterion, move something in or out of scope, or touch a risk area.
- **Minor gap** (take the default and record it as an assumption): a repo convention or standard practice settles it, and guessing wrong costs ≤1 task of rework.
- **Questions:** through the prompt, at most four at a time; a decision or gap offers 2–3 options with trade-offs, the recommended first, marked *(Recommended)*.

## Work units

- **Task** (in a plan): one concern, one commit, tests pass afterwards, has its own check, reviewable in one sitting: ~300 changed lines as a guide *(provisional)*.
- **Checkable criterion:** gets a pass/fail answer from a test, a command with expected output, or a specific observation.

## Phase state

- **Phase approved:** `item.md`'s log has a `- <date>: <phase> approved`, `<phase> waived: <reason>` or `<phase> auto-approved: <reason>` line with no later `<phase> reopened` line. Approval and waivers come only from the user, except [auto-approval](#gate-policy).
- **Waived:** the user explicitly skipped a phase's gate. Its doc may be left unwritten. Deliver's per-item authorization of outward actions (`deliver authorized`) can never be waived, except by the [standing authorization](#gate-policy).
- **Phase drafted:** the log has a `<phase> drafted` line. A phase doc that only holds template text (as new-item creates it) is not drafted.
- **Revision:** running a phase skill on a phase that's already drafted. If that phase was approved, log `- <date>: <phase> reopened` first.
- **Ready for deliver:** S feature or task: always; L feature or task: develop approved; otherwise define approved.

## Gate policy

`manual` or `auto`, set by the project's [operating mode](#operating-modes).

- **Auto-approval:** under `auto`, a planning gate (discover, define, develop) passes (logged `auto-approved: challenge passed`) when the [challenger](agents.md#roster) reports `pass` against the [rubric](challenge-rubric.md) and no needs-user condition holds. Findings are fixed and re-challenged up to **2** times *(provisional)*; then the user decides.
- **Needs the user**, even under `auto`: anything [hard to reverse](#building-blocks), a risk area, a host change, sensitive content, an architectural decision ([Decisions](#decisions)), or a question only the user can answer (priorities, a change to the item's scope beyond its Intent or approved spec, facts Claude can't find). Everything else, including [significant decisions](#decisions) and gaps and open questions inside that scope, takes the recommendation and goes in the phase doc's *Auto-decided* section, reviewed at the PR (local only: the merge report).
- **Low-risk item:** touches no [risk area](#building-blocks) and needs no host change.
- **Standing authorization:** under `auto`, deliver may log `deliver authorized: standing (<actions>)` for a low-risk item, covering commits, push, PR, review (with its status and PR comment) and fix re-pushes. Other outward actions follow their own rules (merges: the [merge rule](#merge-rule)).
  - **Lapse:** re-checked before each push. No longer low-risk, it lapses: log `waiting on you: standing authorization lapsed: <why>; approve <actions>`; push waits for a normal approval.

## Operating modes

project.md's `## Mode` holds `supervised` or `autonomous`, and `Autonomy allowed: yes|no` (`no` for new projects). Read the effective policy with `python3 -I scripts/board.py --policy <project>`, never from project.md directly.

| Mode | Gate policy | Merge policy | Standing authorization |
|---|---|---|---|
| supervised | manual | manual | none |
| autonomous | auto | auto (the [merge rule](#merge-rule) still applies) | [low-risk](#gate-policy) items |

- **Precedence:** a valid `## Mode` wins over the old *Gate policy* and *Merge policy* sections. `autonomous` without `Autonomy allowed: yes` counts as supervised. With no valid mode value the project is `custom`: it follows those two sections as switches, a missing one reading as `manual` (supervised when both are missing). An invalid value, and autonomous not allowed, are board problems.

| Action | supervised | autonomous, or a grant |
|---|---|---|
| planning gate | stop and ask | challenge; auto-approve, or park on a [needs-user](#gate-policy) condition |
| scope question in scope | ask | proceed and record (*Auto-decided*) |
| needs-user question (scope change, priorities, architecture) | ask | park |
| significant decision in scope | ask | proceed and record |
| outward action (commit, push, PR) | per-item approval | standing authorization for low-risk items, else park |
| merge | user | merge rule (passed review, green, no risk area), else user |
| risk-area merge | user | user |
| [host change](#building-blocks) | stop and ask now | stop and ask now |
| destructive or [hard-to-reverse](#building-blocks) operation | stop and ask now | stop and ask now |
| between items | stop | stop; carry on only under a grant |

- **Park:** log `waiting on you: <question>` instead of asking. Parked questions are asked in batches through the prompt when the run stops (without a grant, when hq stops); "stop and ask now" is asked at once.
- **Grant:** the user's words asking Claude to keep working or skip approvals, written once confirmed to `workspace/grants/<date>-<slug>.md` ([template](../templates/workspace/grant.md)): the exact words, its start (date and time), the projects it covers (only those with `Autonomy allowed: yes`; name any left out and why), whether it waives planning gates, and a run log. It's active until it has an `ended:` line; with several active, only the newest applies and the board reports a problem. Past its T limit (*Run limits*), or with an unreadable or future start, it lapses and no longer applies, and the board reports a problem until it's ended.
  - Covered projects take the right-hand column, except merges: those always follow the project's own merge policy.
  - It waives planning gates when the user's words ask to skip approvals: a gate passes without a challenge, logged `<phase> waived: grant: <the user's words>`, while needs-user questions still park.
  - Run log: hq appends `- YYYY-MM-DD HH:MM: <project>/<id> <event>`: `advanced` (a gate passed), `closed` (the item is done), `parked` (a question was parked), `blocked` (the item logged `blocked:`) or `failed` (a check still failing after its retry, a failed review, or challenge findings past the re-run limit).
  - **Carry-on:** whenever an item closes or waits on the user or on items, hq moves to the next `active` item waiting on Claude, in board order, within the grant's projects. It never starts `proposed` items; it lists them at the run's stop.
- **Run limits:** a grant run stops when no `active` item in its projects waits on Claude, the last **3** run-log entries that aren't `parked` are all `blocked` or `failed` (K), **5** distinct items have entries (N), **4** hours have passed since its start (T) *(provisional)*, or it has otherwise [lapsed](#operating-modes) (*Grant*). `run_stop()` in board.py computes it.
- **Ending:** add `ended: <date time>: <reason>` to the grant: `user` when the user ends it, `lapsed: <why>` when it lapses, otherwise the run's stop condition. At the stop, hq names the condition, asks the parked questions and lists the `proposed` items.

## Definitions of done

An item is done when the rule for its **kind** is met, finished the way its **repo setup** requires.

### By kind

- **Code item** (feature, task):
  - every task committed
  - every acceptance criterion verified or [deferred](#deferring-a-check)
  - review passed, or its findings resolved or explicitly accepted by the user
  - merged into the default branch
  - worktree removed, item archived
- **Investigation:** every question in define.md answered in deliver.md's *Outcome*, with evidence that meets define.md's standard, or [deferred](#deferring-a-check) when that evidence needs a tool that isn't available, plus a recommendation. Recommended follow-up work is proposed as items.
- **Initiative:** every child item is done or dropped, and the initiative's own acceptance criteria are verified.

### By repo setup

| Setup | Finish |
|---|---|
| Remote + CI | Push, open PR, review, CI green, merge per the [merge rule](#merge-rule) |
| Remote, no CI | Push, open PR, review, local checks green, merge per the merge rule |
| Local only | No push or PR; review the branch diff, local checks green, merge locally per the merge rule |

- **CI green:** every required check on the PR passes, and, in a repo whose `ci-ok` job calls `ci-gate.yml` (local or skunkworks'), `ci-ok / ok` passes whether or not a ruleset requires it.
- **Local checks:** the test, lint and build commands listed in project.md's *Commands*, where they exist.

### Merge rule

Deliver merges only when **all** of these hold. Otherwise it stops and the user merges.
- the effective merge policy ([operating modes](#operating-modes)) is `auto`
- the latest [review](review-rubric.md#verdict) verdict, for the final pushed head, is `review: passed` (full coverage), and no Blocking finding was accepted without a fix
- local checks and CI (where there is CI) are green
- the item touches no [risk area](#building-blocks)

Also:
- **Review status:** on a PR, where the merge policy is `auto` or the ruleset requires it (`review_status.py required`), merging needs `skunkworks/review` `success` at the head, and CI green.
- **Owner's hand PRs:** `/review <pr>` may merge a PR authored by the repo owner that no item delivers (`board.py --pr` finds none) when the review passed at the head, CI is green, the merge policy is `auto`, and the change is low-risk: the review judges and records that it touches no risk area, and the diff changes none of `.github/`, `.claude/hooks/`, `.claude/settings*.json`, `renovate.json`. Never anyone else's (Renovate, outside contributors).
- **Method:** the command in the repo's project.md *Conventions learned* line `- Merge method: <command>` (skunkworks: [`gh pr merge <n> --admin --merge --match-head-commit <sha>`](ci.md#rules), Merge policy `auto`'s only way there); if none, a merge commit: `gh pr merge <n> --merge --match-head-commit <sha>`. A PR merge always runs with `-R <owner/repo>` (or the PR url) and pins `--match-head-commit` to the reviewed head sha. A refused merge (missing or stale status, pending or failing required check, a moved head) is reported, never retried with other flags.
- **Every PR Claude opens**, anywhere and by any path, gets a full `/review` at its head before it's reported ready or merged, and after every later push; the hand-over states the verdict and coverage.

### Deferring a check

- A check may be deferred only when it **can't be run in the current environment**, because it needs a tool, service, session or person that isn't available. A failing or slow check is never deferred.
- Move it to a named follow-up item: an existing one whose scope covers it, or a new one made with new-item. Log `check deferred to <NNN>: <check>` in the original item and `check deferred to <NNN> (from <origin NNN>): <check>` in the follow-up ([vocabulary](workspace.md#log-vocabulary)), and add the check to the follow-up's define.md (or to its Intent, if it isn't defined yet).
- Any other pending check keeps the item open.

## Context

- **Stale item:** `proposed` or `active`, with no log line in the last 30 days *(provisional)*; `handoff:` lines don't count.
- **Stale project.md:** last refreshed more than 30 days ago *(provisional)*, or the current work found it wrong. The board flags those past the date, undated or missing, except a project whose Repos section is "none yet".
- **Stale memory:** a `project`-type memory file last modified more than **30** days ago *(provisional)*: its `metadata.modified`, else its mtime. The board flags those, and `MEMORY.md` index entries whose file is missing.
- **Aged deferral:** a `check deferred to` line more than **30** days old *(provisional)* whose follow-up item is still open. The board flags it.
- **Inbox triage due:** the inbox holds at least **10** entries *(provisional)*, or an entry has an `on:` date older than **14** days *(provisional)*. Entries kept within the last **30** days *(provisional)* (their `kept:` date) count toward neither; undated entries count only toward the entry count. The board flags it.
- **Consolidation due:** a project's open top-level items (`status: proposed`, no `parent`) reach **10** *(provisional)*, and the last tidy was at least **7** days ago *(provisional)*; or the last tidy was at least **30** days ago *(provisional)* and the project has at least one such item. The last tidy is the newest item titled `Tidy <date>`, open or archived, in any project; with none, the 7-day floor counts as passed and the 30-day interval doesn't fire. The board flags it per project, not while [calibration](#calibration) is due; `/hq tidy backlog` is the pass.
- **Use an Explore subagent:** the survey would take more than ~10 file reads *(provisional)*, or the code is spread across areas you can't locate up front.
- **Size budgets** for what sessions load: `CLAUDE.md` at most **200 lines** *(provisional)*, each `SKILL.md` at most **500 lines** *(provisional)*, each skill description at most **1,536 characters** *(provisional)*, `docs/criteria.md` at most **30,000 characters** *(provisional)*. Sources: CLAUDE.md and SKILL.md from vendor guidance; descriptions truncate past 1,536; criteria.md: its size when set plus room. Enforced by `scripts/lint_skills.py`.
- **Hand off** to a fresh session ([procedure](process.md#hand-off)): at **item close**, always (in a [grant](#operating-modes) run, at its stop instead: `run stop`); or when the user corrects the same issue **2** times *(provisional)* (vendor guidance; trigger `corrections`), a fix leaves `define.md`'s ACs or `deliver.md` out of date (`stale spec`), or context fill, as the user reports it (the [status line](../scripts/statusline.py) shows it), reaches **50%** *(provisional)* (`fill`; no published basis). Behavioural and fill triggers hand off at the next gate hq carries on from, or item close, never mid-task; a behavioural trigger first re-reads `define.md` and `deliver.md`.

## Testing

- **Scenario budget** ([testing.md](testing.md#skill-scenarios)): about **$1** for a smoke run (one scenario) and **$10** for a full run (every scenario) *(provisional)*.

## Complete coverage

Every review, audit, verification or research sweep:
1. **Builds a scope manifest first:** every file, AC or item in scope (`scripts/manifest.py list` for files).
2. **Accounts for every entry** before reporting: covered, or excluded with a stated reason.
3. **Reports coverage** as `<covered>/<total>`.

Anything less is **incomplete**, never reported as done or passed. An empty scope is reported as empty, never complete. Large scopes are split into chunks of about **40 files** per finder *(provisional)* and run in waves, never sampled or truncated. A missing entry gets at most **two re-runs** before the result is incomplete. `n/a` counts as covered only with a real reason (deleted, binary, generated, or the dimension doesn't apply, and why); "not reached" or "not read" means not covered.

## Agents and parallelism

The agent roster (role, model, effort, tools) is in [agents.md](agents.md). Skills spawn only roster agents, and pass a model only for the upgrade below.

- **Model policy:** a custom agent's frontmatter sets its default model and effort. When a skill spawns an agent for an **L item** or an item that touches a **[risk area](#building-blocks)**, it passes `model: opus` for that run; the [agent-launch hook](agents.md#reminders-on-agent-launches) denies a launch without it. Built-in agents (Explore, Plan) keep their own defaults.
- **Parallel cap:** at most **4** agents running at once per skill *(provisional)*.
- **Fan out** only when all of these hold. Otherwise, work in sequence.
  - the pieces of work are independent: no shared files to edit, no ordering between them, and no shared build output, caches, ports or databases
  - none needs the user's input
  - the main session merges the results
- **Review scaling** (finders per review, *provisional*). Without an item (a PR, range or working tree), use M, or L if the diff touches a risk area. With one, the first that applies:
  1. **Generated-only:** every file in the diff is [generated](#building-blocks): S, even on a risk area.
  2. **Risk area** ([item risk](#building-blocks)): L.
  3. **Re-review** (commits after an earlier `passed` or `failed` verdict), scaled by that fix diff: S if its non-generated files are within the [S file cap](#size) (code with its tests and docs counted as one module), else M.
  4. The item's size.

  - S: one finder covering every dimension
  - M: three finders: correctness + tests; design and consistency + compatibility and docs; security + performance and reliability
  - L: one finder per dimension, in waves up to the cap

  **Fallback**, when `review_plan.py` can't plan: skip cases 1 and 3.
- **Nit cap:** at most **5** [nits](review-rubric.md#severity) per review *(provisional)*; drop the rest.
- **Always sequential:** deliver's tasks (in dependency order) and every gate.
- **Outward actions:** subagents never act outward (push, merge, unlisted MCP tools); the [guard](agents.md#safety-subagents-cant-act-outward) enforces it. Commits are made by the main session.

## Calibration

Calibrate the provisional numbers from completed items, not intuition.

**When:** after 20 items have reached `done` since the last calibration *and* at least 14 days have passed *(provisional)*, or whenever the same re-size trigger has fired 3 times. Skills that see either suggest calibrating, never calibrate on their own.

**Evidence** (from `workspace/projects/*/items/` and `workspace/archive/`):
- Starting size vs. final size, and the `re-sized` log lines with their triggers
- Planned task count in `deliver.md` (not review-fix tasks) against the ~6 (L) and ~8 (split) thresholds
- Files and lines changed per task and per item (from deliver's `task <n> committed` log lines)
- Decisions the user overrode or questions they found unnecessary (from the `develop.md` decisions, standalone records' recommendation taken in `architecture/decisions/`, and the item logs)
- Explore subagent use, and project.md refreshes that turned out to be needed or not
- Split proposals: how often a split was proposed, and how often you kept the work whole
- `handoff:` log lines per trigger, and slips (corrections, stale specs) before and after them
- Agent runs per skill, the model used, and, for agents whose default isn't opus, whether upgraded runs found more (review findings, failed verifications) than default runs

**How:** run `/hq tidy`, which calibrates and consolidates in one pass. It proposes each number change, with evidence, for approval. Record approved changes below, describing the evidence, not citing item ids (the workspace isn't public). Definitions without a number can be recalibrated the same way when evidence shows they misclassify work.

### Calibration history

| Date | Change | Evidence |
|---|---|---|
| 2026-10-23 | Initial values set | None yet: starting guesses |
| 2026-10-24 | L condition narrowed: ≥2 modules counts only with a shared contract between them; uniform mechanical edits and docs-only changes don't count | a mechanical rename sized L while other multi-folder items were M; "module" was undefined (tidy) |
| 2026-10-24 | Every provisional number kept | 15 items, all single-repo, one day, no splits or re-sizes: too little spread to move any number (tidy) |
| 2026-10-24 | Deliver logs files and lines changed per task | No item recorded them, so the S file cap and the ~300-line task size couldn't be checked (tidy) |
| 2026-10-24 | Nit cap (5) moved here from the review rubric | Calibration only sees numbers in this file (tidy) |
| 2026-10-24 | L condition: skills and agents are code, not docs-only; scenario budget added | an open review point from that tidy, decided while building the skill test harness, whose discover set the budget |
| 2026-12-11 | S file cap 3 → 6 files in one module; any number for a uniform mechanical edit | 4 of 10 S items had 4–9 files (mechanical swaps, or code plus tests and docs), and none needed re-sizing (tidy) |
| 2026-12-11 | The ~6 (L) and ~8 (split) task thresholds count planned tasks, not review-fix tasks | Review-fix tasks inflated totals; planned counts stayed within the caps (tidy) |
| 2026-12-11 | Calibration trigger 10 → 20 items done, and at least 14 days since the last calibration | Calibrations ran at 15 and 28 items done; 11 items once closed in one day (tidy) |
| 2026-12-11 | Stale items include `active`, not only `proposed` | Two items waiting on the user went 31 days unflagged because only proposed items counted (tidy) |
| 2026-12-11 | criteria.md size budget 20,000 → 24,000 characters | Trims to fit 20,000 dropped meaning and had to be restored (tidy) |
| 2026-12-11 | Other provisional numbers kept | Most have no or thin data: no token, CI-override, repo-count, hand-off or cost data yet (tidy) |
| 2026-12-15 | criteria.md size budget 24,000 → 28,000 characters | The operating-modes decision table doesn't fit 24,000, and compacting to fit had already lost meaning |
| 2026-12-17 | criteria.md size budget 28,000 → 30,000 characters | The merge rule's review status, hand-PR case and every-PR review don't fit 28,000 (049 prunes restatements) |
