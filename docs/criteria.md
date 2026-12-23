# Criteria

The single source for every condition that skills and the process branch on.

Numbers marked *(provisional)* are starting guesses that must be [calibrated](#calibration) against real work.

## Building blocks

- **Public interface:** anything used from outside the module or repo that changes it: HTTP/RPC endpoints, CLI commands, flags and output, a library's exported API, config and env var formats, DB schema, event and message formats, on-disk file formats. Internal functions don't count.
- **Risk area:** stored data (schema, migrations, data backfills), auth, permissions and secrets, payments or money, deletion of user data, deploy and infra config, public interfaces.
- **Item risk:** item.md's `risk:` is `none` or a list of risk areas. Missing or blank means `none` on an S item and a risk area on M or L.
- **Generated files** (only scripts write them): `CHANGELOG.md`.
- **Hard to reverse:** undoing it takes more than a revert: written or migrated data, a published interface others already depend on, external side effects (a deploy, a release, sent messages), or a choice other code will be built on (framework, datastore, core abstraction).
- **Host change:** installing, upgrading or removing software, interpreters or packages outside a repo's worktree, or changing system or user configuration (shell profiles, global git config, system settings).
  - Not one: the repo's own setup: packages its manifest or lockfile declares, installed into an environment made for the repo (a venv or `node_modules` in its worktree, or one its package manager keeps, like Poetry's), what their install steps download, and its package manager's caches.
  - One: installing into a shared interpreter or bin directory, a tool fetched on the fly (`npx -y`, `uvx`), or a toolchain the repo pins. Checks run with every tool or toolchain auto-fetch off that the tooling allows ([examples](process.md#host-changes)); a fetch that can't be turned off, such as `./gradlew`'s, is a host change.
  - It needs the user's explicit approval; deliver's per-item authorization never covers one.
- **Boring technology first:** a language, datastore, framework or runtime not already in the project's stack (project.md *Stack*) spends an innovation token, of about three per project *(provisional)*. Each must be justified by the product's differentiator and recorded in the decision ([guide](architecture/language-and-framework-selection.md#boring-technology)).
- **On the standard CI:** the CI caller's three `uses:` lines (stack, `ci-workflow-lint.yml`, `ci-gate.yml`) call skunkworks' workflows from the owner of skunkworks' `origin`.
- **Owns its CI:** all three of those `uses:` lines call local `./.github/workflows/` files.
- **Partly owned:** a caller with at least one local `./.github/workflows/` `uses:` line that doesn't own its CI: some lines call skunkworks' workflows (from any owner), or a standard line is missing.
- **CI ownership:** a repo should [own its CI](ci.md#owning-your-ci) when any of these holds:
  - something that must run inside the shared workflows' lint, test or audit stage needs secrets or an `environment` they can't receive; a separate caller job (as [`integration.yml`](../ci/templates/extras/integration.yml) adds) and deploy and release stages, which go in a [separate workflow](ci.md#rules), don't count
  - it overrides more than half of its stack's [stage commands](ci.md#shared-workflows) *(provisional)*; setting one to empty counts, unless its default is already empty
  - it has its own maintainers who change CI on their own schedule: CODEOWNERS covers `.github/`

  Never automatic: `/ci` recommends it and the user approves per repo, even with no signal.
- **Sensitive content:** never allowed in commit messages, PR text, branch names or code comments in a target repo:
  - secrets: keys, tokens, passwords, connection strings
  - personal data about anyone other than the author's own attribution
  - local machine details: absolute home paths, hostnames
  - internal URLs
  - in skunkworks: client-specific names on the [private deny list](integrations.md#local-overlays)

  Item slugs and plain descriptions of the work are fine, and ticket ids where the [containment rule](workspace.md#the-containment-rule) allows.

## Size

Check for L first, then S. Anything else is M.

- **L** if *any* of these hold:
  - acceptance criteria can't be written yet (the problem is unclear)
  - there are ≥2 workable approaches with real trade-offs
  - it spans ≥2 repos, or ≥2 modules and changes a shared contract between them; uniform mechanical edits and docs-only changes don't count (skills and agents are code, not docs)
  - it touches a risk area
  - it needs a new dependency, service or infrastructure
  - likely more than ~6 planned tasks (not review-fix tasks) *(provisional)*
- **S** if *all* of these hold:
  - the files can be named: ≤6 files in one module, or any number for a uniform mechanical edit *(provisional)*
  - the change fits in one sentence
  - no new dependencies
  - no risk area
  - one commit
- An initiative is always L.

**Too thin to size:** you can't say what changes or roughly where. Ask one question, never guess.

**Re-size trigger:** at any phase, an L condition appears on an S or M item, no L condition still holds for an L item, or all S conditions hold for an M item. Recommend re-sizing; change the size only with the user's agreement, and log it ([vocabulary](workspace.md#log-vocabulary)).

## Splitting

- **Too big for one item** (propose a split) if any hold:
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
- **A good increment** is observable, leaves the system working, is testable alone, and depends on little.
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
- **Minor decision** (decide and record): follows a repo pattern, stays inside one task, and is cheap to change later.
- **Architectural decision:** a significant decision that changes the stack (language, framework, runtime), a datastore, a service boundary or infrastructure. It goes through `/architect`.
- When unclear which applies, treat it as significant.

## Gaps

- **Scope-changing gap** (ask the user, or park per the [operating mode](#operating-modes)): the answer would add or remove an acceptance criterion, change the scope, or touch a risk area.
- **Minor gap** (take the default, record it as an assumption): a repo convention or standard practice settles it, and a wrong guess costs ≤1 task of rework.
- **Questions:** through the prompt, at most four at a time; a decision or gap offers 2–3 options with trade-offs, the recommended first, marked *(Recommended)*.

## Work units

- **Task** (in a plan): one concern, one commit, tests pass afterwards, has its own check, reviewable in one sitting (~300 changed lines as a guide) *(provisional)*.
- **Checkable criterion:** gets a pass/fail answer from a test, a command with expected output, or a specific observation.

## Phase state

- **Phase approved:** `item.md`'s log has a `<phase> approved`, `<phase> waived: <reason>` or `<phase> auto-approved: <reason>` line with no later `<phase> reopened`. Approval and waivers come only from the user, except [auto-approval](#gate-policy).
- **Waived:** the user skipped a phase's gate. Its doc may stay unwritten. Deliver's per-item authorization (`deliver authorized`) can never be waived, except by [standing authorization](#gate-policy).
- **Phase drafted:** the log has a `<phase> drafted` line. A phase doc with only template text isn't drafted.
- **Revision:** running a phase skill on an already drafted phase. If that phase was approved, log `- <date>: <phase> reopened` first.
- **Ready for deliver:** S feature or task: always; L feature or task: develop approved; otherwise define approved.

## Gate policy

`manual` or `auto`, set by the project's [operating mode](#operating-modes).

- **Auto-approval:** under `auto`, a planning gate (discover, define, develop) passes when the [challenger](agents.md#roster) reports `pass` against the [rubric](challenge-rubric.md) and no needs-user condition holds. Findings are fixed and re-challenged up to **2** times *(provisional)*; then the user decides.
- **Needs the user**, even under `auto`: anything [hard to reverse](#building-blocks), a risk area, a host change, sensitive content, raising a size cap, an architectural decision ([Decisions](#decisions)), or a question only the user can answer (priorities, a change to the item's scope beyond its Intent or approved spec, facts Claude can't find). Everything else, including [significant decisions](#decisions), gaps and open questions inside that scope, takes the recommendation, recorded in the phase doc's *Auto-decided* section.
- **Low-risk item:** touches no [risk area](#building-blocks) and needs no host change.
- **Standing authorization:** under `auto`, deliver may log `deliver authorized: standing (<actions>)` for a low-risk item, covering commits, push, PR, review (with its status and PR comment) and fix re-pushes.
  - **Lapse:** re-checked before each push. No longer low-risk, it lapses: log `waiting on you: standing authorization lapsed: <why>; approve <actions>`; push waits for a normal approval.

## Operating modes

project.md's `## Mode` holds `supervised` or `autonomous`, and `Autonomy allowed: yes|no`. Read the effective policy with `python3 -I scripts/board.py --policy <project>`, never from project.md.

| Mode | Gate policy | Merge policy |
|---|---|---|
| supervised | manual | manual |
| autonomous | auto | auto (the [merge rule](#merge-rule) still applies) |

- **Precedence:** a valid `## Mode` wins over the old *Gate policy* and *Merge policy* sections. `autonomous` without `Autonomy allowed: yes` counts as supervised. With no valid mode value the project is `custom`: it follows those two sections as switches, a missing one reading as `manual` (supervised when both are missing). An invalid value, and autonomous not allowed, are board problems.

| Action | supervised | autonomous, or a grant |
|---|---|---|
| planning gate | stop and ask | challenge; auto-approve, or park on a [needs-user](#gate-policy) condition |
| scope question or significant decision in scope | ask | proceed and record (*Auto-decided*) |
| needs-user question (scope change, priorities, architecture) | ask | park |
| outward action (commit, push, PR) | per-item approval | standing authorization for low-risk items, else park |
| merge | user | merge rule, else user |
| risk-area merge | user | user, or per *Merges* |
| [host change](#building-blocks) | stop and ask now | stop and ask now |
| destructive or [hard-to-reverse](#building-blocks) operation | stop and ask now | stop and ask now |
| between items | stop | stop; carry on only under a grant |

- **Park:** log `waiting on you: <question>`, don't ask.
- **Grant:** the user's words asking Claude to keep working or skip approvals, covering only projects with `Autonomy allowed: yes`. It's active until it has an `ended:` line; with several active, only the newest applies and the board reports a problem. Past its T limit (*Run limits*) or with an unreadable or future start, it lapses; the board reports a problem until ended.
  - **Merges:** `merge rule` (the default, and any other value) or `all PRs in this run`, which lifts the [merge rule](#merge-rule)'s risk-area condition.
  - It waives planning gates when the user's words ask to skip approvals: a gate passes without a challenge, while needs-user questions still park.
  - Run log events: `advanced` (a gate passed), `closed` (item done), `parked` (question parked), `started` (backlog item started by the run), `blocked` (item logged `blocked:`) or `failed` (a check still failing after its retry, a failed review, or challenge findings past the re-run limit).
  - **Carry-on:** when an item closes or waits on the user or on items, hq moves to the next `active` item in the grant's projects waiting on Claude, in board order. With none left, it starts the first such `proposed` item with [risk](#building-blocks) `none` and every `depends_on` item done or dropped, up to the starts cap (*Run limits*); it lists the rest at the run's stop. It skips an item another [fresh](#context) session claims (not waiting on Claude).
- **Run limits:** a grant run's progress entries are `advanced`, `closed`, `blocked` and `failed`. It stops when no `active` item in its projects waits on Claude and *Carry-on* can start none, its last **3** progress entries are all `blocked` or `failed` (K), **3** `parked` entries have come since its last `advanced` or `closed` (park breaker), **15** distinct items have progress entries (N), **12** hours have passed since its start (T) *(provisional)*, or it has otherwise lapsed (*Grant*). It starts at most **5** backlog items (starts cap) *(provisional)*.

## Definitions of done

An item is done when the rule for its **kind** is met, finished the way its **repo setup** requires.

### By kind

- **Code item** (feature, task):
  - every task committed
  - every acceptance criterion verified or [deferred](#deferring-a-check)
  - review passed, or its findings resolved or explicitly accepted by the user
  - merged into the default branch
  - worktree removed, item archived
- **Investigation:** every question in define.md answered in deliver.md's *Outcome*, with evidence that meets define.md's standard, or [deferred](#deferring-a-check) when that evidence needs an unavailable tool, plus a recommendation. Recommended follow-up work is proposed as items.
- **Initiative:** every child item is done or dropped, and its own acceptance criteria are verified.

### By repo setup

| Setup | Finish |
|---|---|
| Remote + CI | Push, open PR, review, CI green, merge per the [merge rule](#merge-rule) |
| Remote, no CI | Push, open PR, review, local checks green, merge per the merge rule |
| Local only | No push or PR; review the branch diff, local checks green, merge locally per the merge rule |

- **CI green:** every required check on the PR passes, and, in a repo whose `ci-ok` job calls `ci-gate.yml` (local or skunkworks'), `ci-ok / ok` passes even if no ruleset requires it.
- **Local checks:** the test, lint and build commands in project.md's *Commands*, if any.

### Merge rule

Deliver merges only when **all** of these hold, else it stops and the user merges.
- the effective merge policy ([operating modes](#operating-modes)) is `auto`
- the latest [review](review-rubric.md#verdict) verdict, for the final pushed head, is `review: passed` (full coverage), and no Blocking finding was accepted without a fix
- local checks and any CI are green
- the item touches no [risk area](#building-blocks), unless `merges: all PRs in this run` applies and the diff changes none of the *Owner's hand PRs* paths

Also:
- **Review status:** on a PR, where the merge policy is `auto` or the ruleset requires it (`review_status.py required`), merging needs `skunkworks/review` `success` at the head, and CI green.
- **Owner's hand PRs:** `/review <pr>` may merge a PR by the repo owner that no item delivers (`board.py --pr` finds none) when the review passed at the head, CI is green, the merge policy is `auto`, and the change is low-risk: the review records that it touches no risk area, and the diff changes none of `.github/`, `.claude/hooks/`, `.claude/settings*.json`, `renovate.json`. Never anyone else's (Renovate, outside contributors).
- **Method:** the command in project.md's *Conventions learned* line `- Merge method: <command>`; if none, a merge commit: `gh pr merge <n> --merge`. A PR merge always runs with `-R <owner/repo>` (or the PR url) and `--match-head-commit <reviewed head sha>`, after a base check: `gh pr view -R <owner/repo> <n> --json baseRefName,baseRefOid` shows the reviewed `baseRefName` (an item's: the default branch), and, after `git fetch origin <baseRefOid>`, `git merge-base <baseRefOid> <reviewed head sha>` is the reviewed diff's base (an item's: the Plan's base sha); a main that only moved forward passes. A refused merge (a retargeted base, missing or stale status, pending or failing required check, a moved head) is reported, never retried with other flags.
- **Every PR Claude opens**, anywhere and by any path, gets a full `/review` at its head before it's reported ready or merged, and after every later push.

### Deferring a check

- A check may be deferred only when it **can't be run in the current environment**, because it needs an unavailable tool, service, session or person. A failing or slow check is never deferred.
- Move it to a named follow-up item: an existing one whose scope covers it, or a new one from new-item.
- Any other pending check keeps the item open.

## Context

- **Stale item:** `proposed` or `active`, with no log line in the last 30 days *(provisional)*; `handoff:` lines don't count.
- **Stale project.md:** last refreshed more than 30 days ago *(provisional)*, or found wrong by the current work. The board flags those past the date, undated or missing, except a project whose Repos section is "none yet".
- **Stale memory:** a `project`-type memory file last modified more than **30** days ago *(provisional)*: its `metadata.modified`, else its mtime. The board flags those and `MEMORY.md` entries whose file is missing.
- **Aged deferral:** a `check deferred to` line more than **30** days old *(provisional)* whose follow-up item is open. The board flags it.
- **Inbox triage due:** the inbox holds at least **10** entries *(provisional)*, or an entry has an `on:` date older than **14** days *(provisional)*. Entries kept within the last **30** days *(provisional)* (`kept:` date) count toward neither; undated entries count only toward the entry count. The board flags it.
- **Consolidation due:** a project's open top-level items (`status: proposed`, no `parent`) reach **10** *(provisional)*, and the last tidy was at least **7** days ago *(provisional)*; or the last tidy was at least **30** days ago *(provisional)* and the project has at least one such item. The last tidy is the newest item titled `Tidy <date>`, open or archived, in any project; with none, the 7-day floor counts as passed and the 30-day interval doesn't fire. The board flags it per project, not while [calibration](#calibration) is due.
- **Sessions:** a session silent for **30** minutes is stale, with its claims (claim TTL); views fit in **2,000** characters (view budget); a hook waits **1** second at most for the workspace lock, then skips writing (hook lock wait); SessionEnd waits **0.25** seconds, then deletes without it (end lock wait); stale presence and taken handoffs are pruned after **1** day (pruning) *(provisional)*.
- **Stalled agent run:** no report **30** minutes after its brief *(provisional)*.
- **Use an Explore subagent:** the survey needs more than ~10 file reads *(provisional)*, or the code spans areas you can't locate up front.
- **Size budgets** for what sessions load: `CLAUDE.md` at most **200 lines** *(provisional)*, each `SKILL.md` at most **500 lines** *(provisional)*, each skill description at most **1,536 characters** *(provisional)*, `docs/criteria.md` at most **30,000 characters** *(provisional)*; lint warns at **90%** *(provisional)*.
  - Only a breach binds: a change breaching a cap first condenses the file, in its item (or a `depends_on` one, if the condensing is bigger than one task); a warning only flags it.
  - Raise a cap only if an [audit](contributing.md#condensing-at-a-size-cap) finds the file "as concise as possible" and the user approves (ask or park), in that item, with a [calibration](#calibration) row summarizing the audit.
- **Hand off** to a fresh session ([procedure](process.md#hand-off)): at **item close**, always (in a [grant](#operating-modes) run, at its stop instead: `run stop`); or when the user corrects the same issue **2** times *(provisional)* (`corrections`), a fix leaves `define.md`'s ACs or `deliver.md` out of date (`stale spec`), or user-reported context fill reaches **50%** *(provisional)* (`fill`). Behavioural and fill triggers hand off at the next gate hq carries on from, or item close, never mid-task.

## Testing

- **Scenario budget** ([testing.md](testing.md#skill-scenarios)): about **$1** for a smoke run (one scenario) and **$10** for a full run (every scenario) *(provisional)*.
- **Needs a test:** in a repo with a test command (project.md's *Commands*), each AC of a feature or task about code behaviour needs at least one test, unless define.md records another check (command or observation) and why. In skunkworks, a [skill scenario](testing.md#skill-scenarios) counts as a test for a skill's behaviour.
- **Changing a test:** an existing test may change only when: its AC was [revised](#phase-state) first; an AC of the current item changes or removes the behaviour some assertions check, the edit only updates those on changed behaviour or deletes those on removed behaviour, and its recorded reason names the AC; the edit is a test-only refactor that keeps every assertion's meaning; or the test is wrong and its AC right, and the user picks whether the code, test or AC changes ([needs the user](#gate-policy)) and the choice is logged. Each test edit is classed as behaviour change, move or rename, deletion (with its reason), or setup-only; its class and reason come from deliver.md's *Progress* in an item, else from the diff and its description. Weakening or deleting an assertion outside these cases is [Blocking](review-rubric.md#severity).

## Complete coverage

Every review, audit, verification or research sweep:
1. **Builds a scope manifest first:** every file, AC or item in scope (`scripts/manifest.py list` for files).
2. **Accounts for every entry** before reporting: covered, or excluded with a stated reason.
3. **Reports coverage** as `<covered>/<total>`.

Anything less is **incomplete**, never reported as done or passed. An empty scope is reported empty, never complete. Large scopes are split into chunks of about **40 files** per finder *(provisional)*, run in waves, never sampled or truncated. A missing entry gets at most **two re-runs**, then the result is incomplete. `n/a` counts as covered only with a real reason (deleted, binary, generated, or the dimension doesn't apply, and why); "not reached" or "not read" means not covered.

## Agents and parallelism

Skills spawn only [roster](agents.md#roster) agents, passing a model only for the upgrade below.

- **Model policy:** when a skill spawns a custom agent for an **L item** or one that touches a **[risk area](#building-blocks)**, it passes `model: opus` for that run.
- **Parallel cap:** at most **4** agents running at once per skill *(provisional)*.
- **Fan out**, briefed and recorded per the [contract](agents.md#briefs-and-reports), only when all of these hold, else work in sequence.
  - the pieces are independent: no shared files to edit, no ordering between them, and no shared build output, caches, ports or databases
  - none needs the user's input
  - the main session merges the results
- **Review scaling** (finders per review, *provisional*). Without an item (a PR, range or working tree), use M, or L if the diff touches a risk area. With one, the first that applies:
  0. **Unchanged head:** the item's last verdict is `passed` or `failed` and names the head's sha: no finders; that verdict stands.
  1. **Generated-only:** every file in the diff is [generated](#building-blocks): S, even on a risk area.
  2. **Risk area** ([item risk](#building-blocks)): L.
  3. **Re-review** (commits after an earlier `passed` or `failed` verdict), scaled by that fix diff: S if its non-generated files are within the [S file cap](#size) (code with its tests and docs as one module), else M.
  4. The item's size.

  - S: one finder covering every dimension
  - M: two finders: correctness + tests; security + performance and reliability
  - L: one finder per dimension, in waves up to the cap

  **Fallback**, when `review_plan.py` can't plan: skip cases 0, 1 and 3.
- **Nit cap:** at most **5** [nits](review-rubric.md#severity) per review *(provisional)*; drop the rest, not to the inbox.
- **Re-review severity:** a re-review reports Blocking findings and Non-blocking defects (wrong behavior, crashes, error handling, concurrency, security), whatever dimension raised them; no other Non-blocking findings (design, abstraction, docs, test gaps) and no nits. It never repeats an earlier round's Non-blocking, nit, refuted or user-accepted finding, and reports an earlier unaccepted Blocking finding still open as Blocking.
- **Review round cap:** **3** rounds per item *(provisional)*, counting its log's `review: passed` and `review: failed` verdicts (not `incomplete`); from the 3rd, a `failed` round goes to the user, not to fixes.
- **Always sequential:** deliver's tasks (in dependency order) and every gate.
- **Outward actions:** subagents never act outward (push, merge, unlisted MCP tools); the [guard](agents.md#safety-subagents-cant-act-outward) enforces it. The main session makes commits.

## Calibration

Calibrate the provisional numbers from completed items, not intuition.

**When:** after 20 items have reached `done` since the last calibration *and* at least 14 days have passed *(provisional)*, or whenever the same re-size trigger has fired 3 times. Skills that see either suggest calibrating, never calibrate on their own. The only other calibration is a [size cap raise](#context).

**How:** record approved changes below, describing the evidence, not citing item ids (the workspace isn't public). Definitions without a number can be recalibrated the same way when evidence shows they misclassify work.

### Calibration history

| Date | Change | Evidence |
|---|---|---|
| 2026-10-23 | Initial values set | None yet: starting guesses |
| 2026-10-24 | L condition narrowed: ≥2 modules counts only with a shared contract between them; uniform mechanical edits and docs-only changes don't count | a mechanical rename sized L while other multi-folder items were M; "module" was undefined (tidy) |
| 2026-10-24 | Every provisional number kept | 15 items, all single-repo, one day, no splits or re-sizes: too little spread to move any number (tidy) |
| 2026-10-24 | Deliver logs files and lines changed per task | No item recorded them, so the S file cap and ~300-line task size couldn't be checked (tidy) |
| 2026-10-24 | Nit cap (5) moved here from the review rubric | Calibration only sees numbers in this file (tidy) |
| 2026-10-24 | L condition: skills and agents are code, not docs-only; scenario budget added | that tidy's open review point; the skill test harness's discover set the budget |
| 2026-12-11 | S file cap 3 → 6 files in one module; any number for a uniform mechanical edit | 4 of 10 S items had 4–9 files (mechanical swaps, or code plus tests and docs), and none needed re-sizing (tidy) |
| 2026-12-11 | The ~6 (L) and ~8 (split) task thresholds count planned tasks, not review-fix tasks | Review-fix tasks inflated totals; planned counts stayed within the caps (tidy) |
| 2026-12-11 | Calibration trigger 10 → 20 items done, and at least 14 days since the last calibration | Calibrations ran at 15 and 28 items done; 11 items once closed in one day (tidy) |
| 2026-12-11 | Stale items include `active`, not only `proposed` | Two items waiting on the user went 31 days unflagged, as only proposed items counted (tidy) |
| 2026-12-11 | criteria.md size budget 20,000 → 24,000 characters | Trims to fit 20,000 dropped meaning and had to be restored (tidy) |
| 2026-12-11 | Other provisional numbers kept | Most have no or thin data: no token, CI-override, repo-count, hand-off or cost data yet (tidy) |
| 2026-12-15 | criteria.md size budget 24,000 → 28,000 characters | The operating-modes decision table doesn't fit 24,000; compacting had already lost meaning |
| 2026-12-17 | criteria.md size budget 28,000 → 30,000 characters | The merge rule's review status, hand-PR case and every-PR review don't fit 28,000 |
| 2026-12-20 | Grant run limits: N 5 → 15 items, T 4 → 12 hours; other provisional numbers kept | N ended 4 of 5 grants, mostly re-visiting items already waiting on the user; T ended one overnight with the user away; the rest had no or thin data (tidy) |
