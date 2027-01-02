# Skills

A reference for every skill in [`.claude/skills/`](../.claude/skills/). Each one is invoked as `/<name>`, and Claude also picks one up on its own when a request matches its description. For task-based recipes, see [how-to.md](how-to.md). For the rules skills apply, see [process.md](process.md) and [criteria.md](criteria.md).

A **Calls** row lists exactly the skills a skill's body calls, each written there as `the **<name>** skill`, `through **<name>**` or `with **<name>**` (lowercase and case-sensitive; `through` may take a bold list, as `through **a**, **b** or **c**`; `/<name>` text doesn't count); `scripts/check_docs.py` checks it. Which agents each skill uses is in [agents.md](agents.md); for an item, the fan-out steps record their runs in the [agent log](agents.md#briefs-and-reports) with `scripts/agent_log.py`.

Every phase skill follows the same shape: **load → ground → work → write → update item → gate**, with its [shared steps](process.md#phase-skill-steps) written once. It stops at its gate until you approve, unless the [gate policy](criteria.md#gate-policy) passes it or a [grant](criteria.md#operating-modes) waives it. Under mode `autonomous` or a grant, it [parks](process.md#park-or-ask) questions for you instead of asking. Where project.md names a ticket board, a [board check](process.md#board-check) comes before the item is claimed, and its question is never parked.

## hq

The front door: shows the board, with the other sessions at work above it ([parallel sessions](process.md#parallel-sessions)), and routes work to the other skills. The board flags when [inbox triage or consolidation is due](criteria.md#context); `inbox` and `tidy backlog` clear them.

| | |
|---|---|
| **Use when** | You want status, what's next, to continue an item, to start new work without naming a skill, to have Claude keep working under a [grant](criteria.md#operating-modes), to run background slots under it (`slots`), to triage the inbox, to see what changed (`ledger`), to calibrate and tidy (`tidy`), or to consolidate the backlog (`tidy backlog`) |
| **Arguments** | none (board), `<project> <item>`, `<description of new work>`, `keep working …` (a [grant](criteria.md#operating-modes)), `slots [<n> [project] | stop <name|all>]` (launch `n` slots, or show or stop them), `slot <project>/<id> [wait]` (hq launches this in each slot), `inbox`, `tidy [backlog]`, or `ledger [range] [project]` |
| **Calls** | new-item, split, discover, define, develop, deliver |
| **Gate** | None of its own. It stops at every gate of the skills it runs, and carries on after you approve, or after a [gate policy](criteria.md#gate-policy) pass, unless a [handoff](process.md#hand-off) trigger fired. Before work on another item, a due restart notice makes it hand off and ask you to restart Claude Code. Each project can have its own grant: hq becomes the owner (`scripts/grant.py`) of one you confirm or keep and claims its projects (under one another fresh session owns, it claims only items and never ends it), moves on to the next item no other fresh session holds, and stops when the run does. With [slots](process.md#parallel-sessions) it runs no item itself: it assigns theirs, replaces dead ones, asks you about one that keeps failing, and stops them at the run's stop. It asks [parked](process.md#park-or-ask) questions when it stops (with no grant, on their item) |

## new-item

Turns a description of work into a numbered item.

| | |
|---|---|
| **Use when** | New work comes up: a feature, bug, idea, question, or an inbox entry to triage |
| **Arguments** | `<project> <description>` |
| **Calls** | repo-context, split |
| **Gate** | None. It reports the kind, size and starting phase, then asks before starting |

## review

Strict, multi-agent code review against the [rubric](review-rubric.md).

| | |
|---|---|
| **Use when** | Deliver calls it before merge; or run it on any PR or diff |
| **Arguments** | none (the working tree), `--all [repo]` (whole codebase), `<PR>`, `<base>...<head> [repo]`, or `<project> <item>` |
| **On a PR** | Posts the findings as one PR comment per round (leak-checked) and, where the [merge rule](criteria.md#merge-rule) needs it, the `skunkworks/review` status at the head. Merges the owner's hand PRs as the [merge rule](criteria.md#merge-rule) allows; PRs an item delivers are left to its deliver |
| **On a [local-config item](criteria.md#building-blocks)** | Reviews each changed file before and after the item's changes, from the copies `scripts/local_config.py review` writes; posts nothing |

## split

Checks whether work is too big for one item and proposes splitting it at natural seams.

| | |
|---|---|
| **Use when** | Called by new-item, discover, define and develop; or run it yourself on an item or a description |
| **Arguments** | `<project> <item>` or `<description>` |
| **Calls** | new-item |
| **Gate** | You choose: an initiative with children (default), sibling items, or keep it whole |

## integrate

Adds an MCP server or external API the standard way.

| | |
|---|---|
| **Use when** | Connecting a service, MCP server or API |
| **Arguments** | `<service or MCP server> [purpose]` |
| **Calls** | new-item |
| **Gate** | The item's own gates |

## ci

Sets up the [standard CI](ci.md) in a GitHub repo.

| | |
|---|---|
| **Use when** | A repo has no CI or non-standard CI; run again after adoption, or on a repo that [owns its CI](criteria.md#building-blocks), to require `ci-ok`; `own` when you want a repo to own its CI ([signals](criteria.md#building-blocks)) |
| **Arguments** | `<repo> [own]` |
| **Calls** | repo-context, new-item |
| **Gate** | The item's own gates, plus your approval per repo for the ruleset, for deleting merged branches and to own CI |

## repo-context

Builds or refreshes a project's `project.md` and `architecture/` folder from a target repo, read-only. New projects start `supervised`, with *Board* empty; a refresh keeps the project's *Board* and mode.

| | |
|---|---|
| **Use when** | Starting on a repo, or when project.md is [stale](criteria.md#context) |
| **Arguments** | `<repo folder name or path> [project slug]` |
| **Gate** | None |

## discover

The Discover phase: maps the problem without deciding anything.

| | |
|---|---|
| **Use when** | An L item or any investigation is in Discover |
| **Arguments** | `<project> <item>` |
| **Calls** | split, new-item |
| **Gate** | You answer the open questions (answers are written inline as `→ <answer>`) and approve ([gate policy](criteria.md#gate-policy)) |

## define

The Define phase: the spec. Says what gets done and how we'll know.

| | |
|---|---|
| **Use when** | An item is in Define (M items start here) |
| **Arguments** | `<project> <item>` |
| **Asks** | Scope-changing [gaps](criteria.md#gaps), as [questions](criteria.md#questions) |
| **Calls** | split, new-item |
| **Gate** | Approve the spec ([gate policy](criteria.md#gate-policy)). Next: develop (L) or deliver (M, investigations, initiatives) |

## develop

The Develop phase for L items: the design and the task list.

| | |
|---|---|
| **Use when** | An L feature or task has an approved spec |
| **Arguments** | `<project> <item>` |
| **Asks** | Every [significant decision](criteria.md#decisions), as [questions](criteria.md#questions) |
| **Calls** | split, architect |
| **Gate** | Approve the design ([gate policy](criteria.md#gate-policy)). Next: deliver |

## architect

Answers one architecture question with options, a weighted matrix and a sourced recommendation, using the [architecture references](architecture/README.md).

| | |
|---|---|
| **Use when** | develop meets an [architectural decision](criteria.md#decisions), or you have a stack, datastore, service boundary or infrastructure question |
| **Arguments** | `<project> [<item>] <question>` (develop's calls end with `(from /develop)`) |
| **Asks** | The constraints and quality attributes it can't find, and confirmation of recorded drivers it reuses |
| **Calls** | develop |
| **Gate** | You choose an option (or "explain more"), or the choice is [parked](process.md#park-or-ask) with its report; nothing is recorded before you choose. Within an item it's a develop.md decision entry (its decisions.md row comes at develop's approval); standalone, `architecture/decisions/<date>-<slug>.md` and a decisions.md row |

## deliver

The Deliver phase: builds, verifies, publishes and closes, then [hands off](process.md#hand-off) (when hq's grant run called it, hq does at the run's stop). At close it fast-forwards your checkout to the merged default branch when that checkout is on it and clean, and otherwise says why it didn't; when that fast-forward of skunkworks changes a file Claude Code loads at start-up, it posts a restart notice to every session. A [local-config item](criteria.md#building-blocks) has no repo: deliver applies its changes in place, has them reviewed, and closes it with the undo steps in *Outcome*. Resumable.

| | |
|---|---|
| **Use when** | An item is ready (see [readiness](criteria.md#phase-state)), or to resume one that's waiting |
| **Arguments** | `<project> <item>` (hq's grant-run calls end with `(from /hq run)`) |
| **Calls** | review, new-item |
| **Gate** | One approval for the whole item, covering its outward actions but never a [host change](criteria.md#building-blocks), except a [local-config item](criteria.md#building-blocks)'s listed changes, which that one approval, always asked at once, covers; see [gate policy](criteria.md#gate-policy). Merging follows the [merge rule](criteria.md#merge-rule), logged `merged <sha> (autonomous)`; a refused merge (changed base included) is logged `waiting on you: merge refused: <reason>`. At the [review round cap](criteria.md#agents-and-parallelism), a `failed` review stops for you instead of starting fixes. Destructive or hard-to-reverse operations always stop and ask |

The full log vocabulary is in [workspace.md](workspace.md#log-vocabulary).
