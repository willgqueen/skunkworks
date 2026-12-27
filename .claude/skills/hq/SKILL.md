---
name: hq
description: The front door to all work. With no arguments, show the other sessions at work, then the board of every open item, its next action and who it's waiting on, then what's waiting on the user and one lane of next work per project to pick from. Given an item, run its next phase and carry on after each approved gate. Given a description of new work, create the item and start it. Proposes a grant when the user asks it to keep working or skip approvals, then works through items until the run stops. Also triages the inbox, records gate waivers the user gives explicitly, runs the combined calibration and tidy pass, and consolidates the open backlog (`tidy backlog`). Use when the user asks what's next, for status, to continue or advance work, to start something new without naming a skill, to keep working on its own, to triage the inbox, what changed recently, or to calibrate or tidy.
argument-hint: "[<project> <item> | <description of new work> | keep working … | inbox | tidy [backlog] | ledger [range] [project]]"
---

# hq

Route work through the phase skills and keep the user oriented. hq decides **which skill runs next**; the phase skills do the work. It never duplicates their steps, and never gets past a gate without the user, except by the [gate policy](../../../docs/criteria.md#gate-policy) or a [grant](../../../docs/criteria.md#operating-modes).

The routing is the *Next action* table in [docs/process.md](../../../docs/process.md#next-action), as implemented by [`scripts/board.py`](../../../scripts/board.py).

In every mode, first run `python3 -I scripts/sessions.py handoff list` and show its output, taking nothing: the phase skill takes an item's handoffs, and weighs their standing instructions, when it claims the item ([Resolve the item](../../../docs/process.md#resolve-the-item)). In a fresh session, then check for an active grant ([Autonomous runs](#autonomous-runs), step 4).

When hq moves from one item to a different one, it first releases the one it leaves: `python3 -I scripts/sessions.py release <project>/<id>` ([Parallel sessions](../../../docs/process.md#parallel-sessions)).

**Restart check:** outside a grant run, before any work on an item other than the one it's on ([an item](#an-item-run-it-and-carry-on), a lane picked from the board, [new work](#a-description-new-work), or [several items](#several-items-at-once)), run `python3 -I scripts/sessions.py restart-due`. On exit 0, [hand off](../../../docs/process.md#hand-off) (trigger: restart) and stop instead.

## No arguments: the board

1. Run `python3 -I scripts/sessions.py view --others`, then `python3 -I scripts/board.py`, and show both outputs as is, the view above the board (it prints nothing when no other session is registered).
2. Below it, point out what's **waiting on the user** (gates to answer, blocks, merges), then one **lane** per project with open items: its first item waiting on `claude`, in board order, or "nothing for Claude".
3. If any lane has an item, ask through the prompt which lanes to advance: one, several or none. One runs as for [an item](#an-item-run-it-and-carry-on); several run through [Several items at once](#several-items-at-once). With no Claude work in any lane (or no open items), say so and ask nothing. Don't start anything unprompted.

## An item: run it and carry on

1. Run `python3 -I scripts/board.py --item <project>/<id or slug>` to get its next action.
2. Act on it:
   - **Run `/<phase>`, revise, apply the answers, resume `/deliver`, or, on the user's `/hq <item>`, re-approve a [declined approval](../../../docs/process.md#next-action):** invoke it with the Skill tool, passing `<project> <id>`, through **discover**, **define**, **develop** or **deliver**.
   - **Waiting on the user:** with no grant, if its `waiting on you:` lines are [parked](../../../docs/process.md#park-or-ask) questions, ask them as [questions](../../../docs/criteria.md#questions), log each answer on the item as `- <date>: answered: <question> → <answer>`, and run step 1 again. Otherwise say exactly what's needed (the open gate, the block's cause, the merge) and stop.
3. **Carry on:** when the user approves at a gate, after the phase skill has logged the approval, or after it logs `auto-approved`: if a [handoff trigger](../../../docs/criteria.md#context) has fired (under a grant, item close waits for the run's stop), run [Hand off](../../../docs/process.md#hand-off) and stop; otherwise run step 1 again for the same item and continue. Also stop when the item is done (deliver hands off), when the board says it's waiting on `you` or `items`, or when the skill's own report says the next step isn't Claude's, even if the board disagrees; under a grant, go to [Autonomous runs](#autonomous-runs) instead. Report which phase is next before starting it.

## Autonomous runs

Rules: [operating modes](../../../docs/criteria.md#operating-modes).

1. **Propose a grant** when the user's words, as an argument or a reply, ask to keep working or to skip approvals (naming phases to skip is a [waiver](#waivers)). Take the projects the words name (all, if none) and keep those whose `python3 -I scripts/board.py --policy <project>` says `autonomy allowed: yes`. Ask one prompt question showing those projects (naming any left out and why), whether it waives gates and the [run limits](../../../docs/criteria.md#operating-modes). Once confirmed, write `workspace/grants/<date>-<slug>.md` from [templates/workspace/grant.md](../../../templates/workspace/grant.md), make this session its owner (`python3 -I scripts/grant.py owner set`), claim each of its projects (`python3 -I scripts/sessions.py claim <project>`; a project another session holds stays unclaimed: name its holder), and run; declined, continue as before.
2. **Run** the first `active` item waiting on `claude` in the grant's projects, then the next as [*Carry-on*](../../../docs/criteria.md#operating-modes) says, each as for [an item](#an-item-run-it-and-carry-on), invoking deliver with `<project> <id> (from /hq run)`. Before each item (a backlog item before its claim), run `python3 -I scripts/sessions.py restart-due` (not the restart check above, and never within an item); on exit 0, stop as step 3 does with the condition `restart`. After each item event, append it to the grant's run log (`python3 -I scripts/grant.py append <project>/<id> <event>`; exit 2: name the refusal and stop as step 3 does, the refusal its condition; exit 3, the grant has ended: stop as step 3 does, writing no `ended:`), then run `python3 -I scripts/board.py --run-stop`; while it prints nothing, keep going. Skip an item another fresh session holds (its claim exits 3; `--run-stop` and `--next-start` already leave such items out); a stale holder's take-over is [parked](../../../docs/process.md#resolve-the-item). When no `active` item waits on `claude`, run `python3 -I scripts/board.py --next-start` and claim the item it prints (`python3 -I scripts/sessions.py claim <project>/<id>`): exit 3 or 4 leaves it unstarted, skipped or parked as above; otherwise start it: set `status: active`, log `- <date>: started by grant run` on it and append `started` to the run log, then run it.
3. **Stop** when it prints a condition. First run `python3 -I scripts/grant.py owner`; on `other <who>`, post the condition to the owner (`python3 -I scripts/sessions.py post --scope <project> --text "<condition>"`) and stop at the item's boundary, writing no `ended:` and releasing no project claims; for `restart`, also [hand off](../../../docs/process.md#hand-off) (trigger: restart). Otherwise end the grant (`python3 -I scripts/grant.py end "<condition>"`, or `"lapsed: <condition>"` for a lapse), name the condition, ask the parked questions as [questions](../../../docs/criteria.md#questions), logging each answer as in [an item](#an-item-run-it-and-carry-on)'s step 2, and list the `proposed` items for the user to pick. Release its project claims (`python3 -I scripts/sessions.py release <project>`), then [hand off](../../../docs/process.md#hand-off) (trigger: run stop), naming every open item the run touched so their open runs close, with the closed items' *Conventions learned* offers and re-tagged asks in *Pending with the user*, and the *Postmortem* filled from the grant's run log and its items' logs.
4. **Fresh session:** run `python3 -I scripts/grant.py owner` (exit 3: no active grant). On `other <who>`, say `<who>` owns the grant and work under it: claim only items, never its projects, and don't ask to keep it or end it. Otherwise show the grant (`--waiting`'s `Grant:` line) and ask through the prompt whether to keep it, also after its owner's [hand-off](../../../docs/process.md#hand-off); kept, make this session its owner and claim its projects as in step 1. A lapsed one (`Grant (lapsed: <why>):`) isn't offered: end it (`python3 -I scripts/grant.py end "lapsed: <why>"`), say so, and hand off with its *Postmortem* as step 3 does. When the user ends a grant, at any time, run `python3 -I scripts/grant.py end user` and release its project claims as step 3 does.

## A description: new work

Run the **new-item** skill with the description, choosing the project as new-item does. When the user confirms the first phase, continue as for an item.

## `inbox`: triage

Tagged entries (`scope:`, `from:`, `on:`, `kept:`) are triaged like untagged ones. Leave out entries kept within the keep threshold ([Inbox triage due](../../../docs/criteria.md#context)) and end the list with a line counting them.

1. **Cluster.** Group related entries by judgement and propose one outcome per cluster:
   - **merge** into one entry: keep each source's `from:` tags and the earliest `on:` (`on:<today>` if none has one), drop `kept:`; entries with different `scope:` tags aren't merged
   - **create** one item, or a parent initiative with children (through **new-item** and the **split** skill)
   - **drop** duplicates

   Once an outcome is applied, remove every source entry of the cluster (new-item removes only one line; remove the rest).
2. **Single entries**, in order: **create** an item (through **new-item**, which removes the entry), **keep** it (add or update `kept:<today>` on the bullet), or **drop** it (remove the entry).

Ask as [questions](../../../docs/criteria.md#questions). End by showing the board.

## `ledger`: what changed

Run `python3 -I scripts/ledger.py` with `--since`, `--until` and `--project` as asked, and show the output as is.

## `tidy`: calibrate and consolidate

Run when the board says calibration is due, or on request. One pass covers [calibration](../../../docs/criteria.md#calibration) and consolidation.

1. **Gather evidence.** Run `python3 -I scripts/test.py` and the board yourself, then give each area to a `researcher` agent in parallel (within the cap), with that output and the archived items, review findings and item logs (the main session saves it in `workspace/reviews/<date>-tidy/`):
   - **calibration:** each *(provisional)* number in criteria.md against what completed items (`workspace/projects/*/items/`, `workspace/archive/`) show:
     - starting size vs. final size, and the `re-sized` log lines with their triggers
     - planned task count in `deliver.md` (not review-fix tasks) against the [L](../../../docs/criteria.md#size) and [split](../../../docs/criteria.md#splitting) task thresholds
     - files and lines changed per task and per item (from deliver's `task <n> committed` log lines)
     - decisions the user overrode or questions they found unnecessary (from the `develop.md` decisions, standalone records' recommendation taken in `architecture/decisions/`, and the item logs)
     - Explore subagent use, and project.md refreshes that turned out to be needed or not
     - split proposals: how often a split was proposed, and how often you kept the work whole
     - `handoff:` log lines per trigger, and slips (corrections, stale specs) before and after them
     - agent runs per skill, the model used, and, for agents the [model policy](../../../docs/criteria.md#agents-and-parallelism) upgrades, whether upgraded runs found more (review findings, failed verifications) than default runs
   - **toolkit:** contradicting or restated rules, overlapping skills or docs, unused templates or agents, verbosity
   - **backlog and hygiene:** overlapping, [stale](../../../docs/criteria.md#context) or mis-sized items; leftover worktrees; items stuck waiting

   Brief each researcher in the [outline](../../../docs/agents.md#brief-outline) with the full list of items or files its area covers, its *Report format* asking for the [envelope](../../../docs/agents.md#report-envelope); it runs before the Tidy item exists, so it records nothing in the [agent log](../../../docs/agents.md#recording-a-fan-out-step). Check its *Coverage* line. If anything still isn't covered after the [re-run limit](../../../docs/criteria.md#complete-coverage), mark the Tidy proposal incomplete ([complete coverage](../../../docs/criteria.md#complete-coverage)).
2. **Propose** with **new-item**: one task item, `Tidy <date>`, listing each change (adjust, merge, prune, restructure, expand) with its evidence in its define.md.
3. Ask the user to approve or reject each change. The Tidy item itself delivers the approved threshold changes (editing criteria.md and its calibration history). Every other approved change becomes its own item through **new-item**. The Tidy item closes when each proposal is applied, itemized or rejected; if that happens without /deliver, remove the `<date>-tidy` folder too.

### `tidy backlog`

Run when the board says [consolidation is due](../../../docs/criteria.md#context), or on request. It reuses the steps above with only the *backlog and hygiene* area, over every open item in every project. It always creates the `Tidy <date>` item; with nothing found it closes at once with no proposals.

Proposals:
- merge or group only items in the same project; group only items with no `parent`
- never merge or drop an item with open children
- an item in deliver (its worktree or branch exists) gets only re-size or group proposals
- name each item's dependents (`depends_on`) and scoped asks (inbox `scope:<project>/<id>`)

Apply each approved change here, logging it; the Tidy item closes as in step 3. Rejected changes change nothing.
- **merge:** the absorbed item gets `status: dropped` and `- <date>: dropped: merged into <project>/<id>`, and moves to `workspace/archive/<project>/`. The survivor logs `- <date>: absorbed <project>/<id>`, gets the absorbed Intent appended and gains the absorbed item's `depends_on` entries. Other items' `depends_on` entries and `scope:` asks naming the absorbed item are re-pointed to the survivor, with `on:` and `from:` as in drop; `depends_on` entries are de-duplicated, and the survivor never lists itself.
- **drop:** `status: dropped`, `- <date>: dropped: <reason>`, moved to the archive. Each dependent logs `- <date>: dependency <id> dropped` and loses it from `depends_on`. Its scoped asks are re-tagged `scope:<project>`: keep the bullet's `on:` (add `on:<today>` only if none) and add `from:<project>/<id>`.
- **group:** create the parent initiative through **new-item**. Each child gets `parent: "<id>"` and logs `- <date>: split: child of <id>`; the parent logs `- <date>: child <NNN> added: <title>` per child.
- **re-size:** the [re-size log line](../../../docs/workspace.md#log-vocabulary).

## Waivers

When the user explicitly asks to skip a gate ("skip to deliver", "waive develop"), record a [waiver](../../../docs/criteria.md#phase-state) in item.md for each phase skipped, with the user's reason or `user request`, set `phase` to the next phase that isn't waived, and say which phases were waived. Under a [grant](../../../docs/criteria.md#operating-modes) that waives gates, the phase skill logs the waiver at [Close the gate](../../../docs/process.md#close-the-gate); the phase itself still runs. Asked to waive deliver's authorization of outward actions, say it [can't be](../../../docs/criteria.md#phase-state) and run deliver's normal approval.

## Several items at once

When the user asks to advance several items, gather context for the ones waiting on `claude` in parallel:
- give each item's research to `researcher` or Explore agents in the background, within the [parallel cap and fan-out rule](../../../docs/criteria.md#agents-and-parallelism), applying the model policy; brief each researcher in the [outline](../../../docs/agents.md#brief-outline), its *Report format* asking for the [envelope](../../../docs/agents.md#report-envelope), and record the wave per [Recording a fan-out step](../../../docs/agents.md#recording-a-fan-out-step), scoped to its item, with `--phase` the item's `phase`
- then run each item's phase skill in the main session, one at a time, passing along what the research found

Drafting phase docs and every gate stay in the main session, because the phase skills ask the user questions along the way.

## Never

- Take an outward action (commit, push, PR, merge) except through deliver and its per-item approval; the one other merge is `/review`'s [owner hand-PR case](../../../docs/criteria.md#merge-rule).
- Change an item's state except through the phase skills, new-item, a waiver the user gave, `tidy backlog`'s approved changes, a grant run's backlog start, or an `answered:` line.
- Restate a rule from process.md or criteria.md. Link to it.
