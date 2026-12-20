# How-to

Short recipes for everyday tasks. Each one names the command and what to expect. For a walkthrough, see [getting-started.md](getting-started.md).

## Seeing what's going on

### See all open work and what's next
`/hq`. The board lists every open item with its next action and who it's waiting on, items waiting on you first. It ends with the inbox count, any stale items, any stale or missing project.md, any stale memory files or missing memory index entries (`Stale memory:`), any open follow-up items whose deferred checks have waited past the threshold (`Deferred checks waiting:`), what closed items left behind (`Leftovers:` review folders, worktrees, and local branches merged into origin's default branch that no open item names), and, when due, a calibration reminder, "Inbox needs triage (run /hq inbox)" or "Consolidation due (run /hq tidy backlog)" ([thresholds](criteria.md#context)). If a [handoff note](process.md#hand-off) is waiting, `/hq` shows it first; a fresh session's `/hq` also removes it. After the board, `/hq` lists what's waiting on you, then one lane per project (its first item waiting on Claude, or "nothing for Claude") and asks which lanes to advance: one, several or none. Outside a session: `python3 -I scripts/board.py`.

### See what changed
`/hq ledger` (or `python3 -I scripts/ledger.py --since YYYY-MM-DD --project <p>`): one entry per committed task or merge (`(autonomous)` when merged under the [merge rule](criteria.md#merge-rule)), plus each grant's start, end and projects (never its words, and never in the changelog). skunkworks' own changes are also in [CHANGELOG.md](../CHANGELOG.md).

### See one item in detail
Open its folder: `workspace/projects/<project>/items/<NNN>-<slug>/`. `item.md` has its state and log; each phase has its own doc. Or run `python3 -I scripts/board.py --item <project>/<NNN>`.

### See the board in a browser
`python3 -I scripts/viewer.py` serves a read-only page on `http://127.0.0.1:8765/`, opens it and refreshes it every 5 seconds; Ctrl-C stops it. It shows skunkworks' open items as a board (by phase or by who it's waiting on), what's waiting on you, and a graph of parent and dependency links. Each card's copy button copies `/hq skunkworks <id>` to paste into Claude. Flags: `--port N`, `--workspace PATH`, `--no-browser`.

## Starting work

### Map a repo before working on it
`/repo-context <repo folder name or path>`. Writes `workspace/projects/<repo>/project.md` and its `architecture/` folder. Re-run it when the file is [stale](criteria.md#context).

### Start new work
`/hq <description>` or `/new-item <project> <description>`. You get a numbered item with its kind, size and first phase, and Claude asks before starting.

### Decide an architecture question
`/architect <project> [<item>] <question>`. You get options with a boring baseline, a matrix and a recommendation. With an item, it goes through develop (an L item past define) and your choice goes into its develop.md; otherwise run it without the item, and your choice goes into `architecture/decisions/`.

### Start a project that has no repo yet
`/new-item <new-project-name> <description>`. It creates the project with "Repos: none yet". Run `/repo-context` once the repo exists.

### Jot an idea down for later
Add a line starting with `- ` to `workspace/inbox.md`, optionally with [tags](workspace.md#inbox-tags) such as `scope:<project>`.

### Turn inbox ideas into items
`/hq inbox`. Related entries are grouped first. For each group you choose: merge it into one entry, create an item, or drop it; for each single entry: create an item, keep it, or drop it. Kept entries come back later.

## Moving work forward

### Continue an item
`/hq <project> <NNN>`. It runs the item's next phase and carries on after each gate you approve ([operating modes](#choose-how-independently-claude-works)), unless a [handoff](process.md#hand-off) trigger fired.

### Run a specific phase yourself
`/discover`, `/define`, `/develop` or `/deliver`, each with `<project> <NNN>`. Each checks that the item is ready for it and says so if it isn't.

### Answer a gate
Reply in chat. Approve ("approved"), request changes, or answer the numbered questions (Discover). Answers are written into the phase doc, so they never live only in chat.

### Advance several items at once
Ask `/hq` to advance them. Research for each runs in parallel in the background; then each phase runs in turn in the main session, with its gate.

### Skip a gate
Say so explicitly, for example "skip to deliver". How a waived phase counts: [criteria.md](criteria.md#phase-state).

### Choose how independently Claude works
Set `## Mode` in `workspace/projects/<project>/project.md`: `supervised` (the default) asks you at each gate and leaves merges to you; `autonomous` (needs `Autonomy allowed: yes`) lets the challenger pass planning gates unless something [needs you](criteria.md#gate-policy) (it [parks](process.md#park-or-ask) that question, and `/hq` asks it when it stops on the item), gives low-risk items a standing delivery authorization, and merges when the [merge rule](criteria.md#merge-rule) holds. You review what it decided at the PR (local only: the merge report). What each mode does alone: [operating modes](criteria.md#operating-modes). Check the effective policy with `python3 -I scripts/board.py --policy <project>`.

### Let Claude keep working without you
Say so, for example "keep working until you're blocked". hq proposes a [grant](criteria.md#operating-modes) covering projects with `Autonomy allowed: yes`, and once you confirm, works through their active items, parking questions for you until the run stops. Say so to end it early.

### Change something after you approved it
Run the phase again, for example `/define <project> <NNN>`, and say what to change. It [reopens](criteria.md#phase-state) the phase and asks you to approve again ([operating modes](#choose-how-independently-claude-works)).

### Split work that's too big
Skills propose a split when work is [too big](criteria.md#splitting); or run `/split <project> <NNN>`. You [choose](skills.md#split) how it's split.

### Change an item's size
Skills recommend a [re-size](criteria.md#size) when a trigger fires, or you can ask for one; only you agree to one.

## Delivery

### Approve delivery
`/deliver <project> <NNN>` shows one plan (worktree, branch, tasks, definition of done, and every outward action). Your approval covers the whole item, except a [host change](criteria.md#building-blocks), which needs its own; you won't be asked per commit. See [operating modes](#choose-how-independently-claude-works) for low-risk items.

### Merge it yourself, then close the item
Merge the PR (or branch), then run `/deliver <project> <NNN>` (or `/hq <project> <NNN>`). It confirms the merge, removes the worktree and archives the item. Where the repo's ruleset requires the `skunkworks/review` status ([merge rule](criteria.md#merge-rule)), GitHub refuses the merge until a passing `/review` posts it at the PR's head.

### Unblock an item
The board shows the cause. Fix it, then run `/deliver <project> <NNN>`. Deliver checks that the cause is resolved, logs `unblocked`, and resumes. When a check needs a tool that isn't installed, the cause names it: install it yourself, or approve installing it ([what, where, how](criteria.md#building-blocks)) when you run `/deliver` again. A declined approval is asked again at once when you run the skill the board names, or `/hq` on the item.

### Find where deliver is building
`workspace/worktrees/<repo>/<branch>`. It's a normal git worktree of the target repo, and deliver removes it when the item closes.

## CI

### Set up CI in a repo
`/ci <repo>`. It creates an item that adds the [standard CI](ci.md), ending in one required check, `ci-ok`, and asks before requiring it on the default branch. On a repo that already [owns its CI](criteria.md#building-blocks), it goes straight to that question.

### Own a repo's CI
`/ci <repo> own`. It reports which [CI ownership](criteria.md#building-blocks) signals hold, asks you, and creates an item that [copies the shared workflows](ci.md#owning-your-ci) into the repo at the latest tag, keeping `ci-ok / ok` and the ruleset.

## Integrations

### Connect an MCP server or API
`/integrate <service>`. It creates an item that sets up the config, credentials (in `.env.local`, loaded per server), agent access and the allowlist, and adds it to the [registry](integrations.md).

## Keeping the toolkit honest

### Calibrate and tidy
`/hq tidy`, when the board says [calibration](criteria.md#calibration) is due. `/hq tidy backlog`, when it says consolidation is due: it applies the merges, drops, groupings and re-sizes you approve.

### Fix a Log check line
The board prints `Log check: <project>/<id>: <issue>` when an open item's log breaks the [vocabulary](workspace.md#log-vocabulary): a `revised` after an approval with no `reopened`, a malformed `task` line, fewer `review plan:` lines in deliver.md than `review:` verdicts (items with `risk:`), or a `check deferred to <id>` to a missing item, to its own item, or with no matching `(from <id>)` line in the follow-up. Correct the item's log or deliver.md to match; the line goes away.

### Review a change
`/review` (the working tree), `/review --all [repo]` (a whole codebase), `/review <PR url>` (or `<PR number> <owner/repo>`), `/review <base>...<head>` or `/review <project> <NNN>`. What it checks and how it decides: [review-rubric.md](review-rubric.md). A repo's own checks go in its REVIEW.md. On a PR it posts its findings as one PR comment per round and, where the [merge rule](criteria.md#merge-rule) needs it, the `skunkworks/review` status. `/review <PR>` merges your own hand PR where the [merge rule's hand-PR case](criteria.md#merge-rule) holds.

### Run the checks
`python3 -I scripts/test.py`: unit tests, the skills lint, the docs check and the leak check. Required before every commit. To test a skill by hand, see [testing.md](testing.md#skill-scenarios).

### Change a skill, agent, template or rule
Follow [contributing.md](contributing.md). It starts with `/new-item skunkworks <description>`, like any other work.
