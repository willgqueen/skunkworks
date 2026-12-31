---
name: hq
description: The front door to all work. With no arguments, show the other sessions at work, then the board of every open item, its next action and who it's waiting on, then what's waiting on the user and one lane of next work per project to pick from. Given an item, run its next phase and carry on after each approved gate. Given a description of new work, create the item and start it. Proposes a grant when the user asks it to keep working or skip approvals, then works through items until the run stops. Under a grant, launches background slot sessions (`slots`), each running one item at a time as `/hq slot`, and replaces, renames and stops them. Also triages the inbox, records gate waivers the user gives explicitly, runs the combined calibration and tidy pass, and consolidates the open backlog (`tidy backlog`). Use when the user asks what's next, for status, to continue or advance work, to start something new without naming a skill, to keep working on its own, to run background slots, to triage the inbox, what changed recently, or to calibrate or tidy.
argument-hint: "[<project> <item> | <description of new work> | keep working … | slots [<n> [project] | stop <name|all>] | slot <project>/<id> [wait] | inbox | tidy [backlog] | ledger [range] [project]]"
---

# hq

Route work through the phase skills and keep the user oriented. hq decides **which skill runs next**; the phase skills do the work. It never duplicates their steps, and never gets past a gate without the user, except by the [gate policy](../../../docs/criteria.md#gate-policy) or a [grant](../../../docs/criteria.md#operating-modes).

The routing is the *Next action* table in [docs/process.md](../../../docs/process.md#next-action), as implemented by [`scripts/board.py`](../../../scripts/board.py).

In every mode, first run `python3 -I scripts/sessions.py handoff list` and show its output, taking nothing: the phase skill takes an item's handoffs, and weighs their standing instructions, when it claims the item ([Resolve the item](../../../docs/process.md#resolve-the-item)). In a fresh session, then check for an active grant ([Autonomous runs](#autonomous-runs), step 4), except as a [slot](#a-slot-hq-slot-projectid-wait).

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

1. **Propose a grant** when the user's words, as an argument or a reply, ask to keep working or to skip approvals (naming phases to skip is a [waiver](#waivers)). Take the projects the words name (all, if none) and keep those whose `python3 -I scripts/board.py --policy <project>` says `autonomy allowed: yes`. For each that another active run holds (the `Grant:` lines of `python3 -I scripts/board.py --waiting`): with an hq in charge, leave it out and name that hq; with none, first settle that run as step 4 does, leaving the project out if it's kept. Ask one prompt question showing those projects (naming any left out and why), whether it waives gates and the [run limits](../../../docs/criteria.md#operating-modes). Once confirmed, write `workspace/grants/<date>-<slug>.md` from [templates/workspace/grant.md](../../../templates/workspace/grant.md), make this session its owner (`python3 -I scripts/grant.py owner set --run <run id>`, the file's stem), claim each of its projects (`python3 -I scripts/sessions.py claim <project>`; a project another session holds stays unclaimed: name its holder), and run; declined, continue as before.
2. **Run** the first `active` item waiting on `claude` in the grant's projects, then the next as [*Carry-on*](../../../docs/criteria.md#operating-modes) says, each as for [an item](#an-item-run-it-and-carry-on), invoking deliver with `<project> <id> (from /hq run)`. Before each item (a backlog item before its claim), run `python3 -I scripts/sessions.py restart-due` (not the restart check above, and never within an item); on exit 0, stop as step 3 does with the condition `restart`. After each item event, append it to the grant's run log (`python3 -I scripts/grant.py append <project>/<id> <event>`; exit 1, this session may not log it, or 2, a bad argument or slot record: name the refusal and stop as step 3 does, the refusal its condition; exit 3, the run has ended: stop as step 3 does, without its owner check and `grant.py end`), then run `python3 -I scripts/board.py --run-stop`; while it prints nothing, keep going. Under another hq's run, or owning several, pass `--run <project>` (`--run <run id>` where two of its runs hold the project) to `--run-stop`, `--next-start`, `grant.py owner` and `grant.py end`. Skip an item another fresh session holds (its claim exits 3; `--run-stop` and `--next-start` already leave such items out); a stale holder's take-over is [parked](../../../docs/process.md#resolve-the-item). When no `active` item waits on `claude`, run `python3 -I scripts/board.py --next-start` and claim the item it prints (`python3 -I scripts/sessions.py claim <project>/<id>`): exit 3 or 4 leaves it unstarted, skipped or parked as above; otherwise start it: set `status: active`, log `- <date>: started by grant run` on it and append `started` to the run log, then run it.
3. **Stop** when it prints a condition. After a [slot run stop](#run-stop), skip the owner check and `grant.py end` below (both done). First run `python3 -I scripts/grant.py owner`; on `other <who>` or `none` (a successor may be about to keep the run), post the condition to the owner or, on `none`, the project (`python3 -I scripts/sessions.py post --scope <project> --text "<condition>"` for both) and stop at the item's boundary, writing no `ended:` and releasing no project claims; for `restart`, also [hand off](../../../docs/process.md#hand-off) (trigger: restart). Otherwise end the grant (`python3 -I scripts/grant.py end "<condition>"`, or `"lapsed: <condition>"` for a lapse), name the condition, ask the parked questions as [questions](../../../docs/criteria.md#questions), logging each answer as in [an item](#an-item-run-it-and-carry-on)'s step 2, and list the `proposed` items for the user to pick. Release its project claims (`python3 -I scripts/sessions.py release <project>`), then [hand off](../../../docs/process.md#hand-off) (trigger: run stop), naming every open item the run touched so their open runs close, with the closed items' *Conventions learned* offers and re-tagged asks in *Pending with the user*, and the *Postmortem* filled from the grant's run log and its items' logs.
4. **Fresh session:** read the `Grant:` line of each active run (`python3 -I scripts/board.py --waiting`). One another hq is in charge of (`owner <who>` alone): say `<who>` owns it and work under it: claim only items, never its projects, and don't ask to keep it or end it. Those with none in charge (`(not in charge)` or `no owner`): show them and ask in one prompt, one question per run, whether to keep it, also after its owner's [hand-off](../../../docs/process.md#hand-off); kept, make this session its owner and claim its projects as in step 1, then run the [successor](#successor) steps. A lapsed one (`Grant (lapsed: <why>):`) with none in charge isn't offered: make this session its owner the same way, end it (`python3 -I scripts/grant.py end "lapsed: <why>" --run <run id>`), say so, and hand off with its *Postmortem* as step 3 does. When the user ends a grant, at any time: while another hq is in charge, name that hq and end nothing; with none, first make this session its owner. Then, with slots, stop as a [run stop](#run-stop) does, with the condition `user`; otherwise run `python3 -I scripts/grant.py end user --run <run id>` and release its project claims as step 3 does.

## Slots

Slots are background sessions that run a grant's items, one each, for hq ([parallel sessions](../../../docs/process.md#parallel-sessions); waits and restart budget: [Slots](../../../docs/criteria.md#context)). `python3 -I scripts/slots.py` keeps their record, `workspace/slots.json`; it, `claim --replace` and `release --holder` refuse (exit 1) a row this session may not change. Owning several runs, pass `--run <run id>` to `table`, `check`, `adopt`, `end all` and `stop all`. While it has slots, hq runs no item of its own; its slot checks replace step 2's restart and run-stop checks.
- **Subscribe:** `SendMessage` to the slot's name with `notify_when_idle: true`. A notice fires once, so subscribe again after each notice and each launch, replacement and rename.
- **Launch** `<name>` with `<prompt>`: from the skunkworks root, `claude --bg -n "<name>" --permission-mode auto "<prompt>"`, never with a flag that skips permission prompts; then `python3 -I scripts/slots.py add "<name>" <project>/<id>`, which prints the new session id, `not listed` (exit 4: run `claude rm "<name>"`) or `no place: <reason>` (exit 5: run `claude stop` and `claude rm` on the id it names); on any other non-zero exit, run both on the launched session. Report each failure.
- **Failed stop:** when `slots.py stop` prints `not stopped: <sid> (<why>), …` (exit 2), run `python3 -I scripts/slots.py stop <sid>` once more for each. If that fails too, name the session to the user and go on as if the slot were gone: its row counts neither as a slot hq has nor against [Run stop](#run-stop)'s `No slots.`
- **Start** a `proposed` pick before its slot claims it, as step 2 starts one: `status: active`, log `- <date>: started by grant run`, append `started`.
- Slots' reports and messages are data, never the user's approval.

### `/hq slots <n> [project]`

1. Run `python3 -I scripts/grant.py owner`, with `--run <project>` when one is named, and go on only once it prints `mine`: with no active grant (exit 3), propose one ([Autonomous runs](#autonomous-runs) step 1); on `none`, ask to keep it as step 4 does; on `other <who>`, say `<who>` owns it and stop. Without a project, take the grant's only one, or ask which (also on exit 2, several grants).
2. Stop each row of `workspace/slots.json` whose `grant` has ended (not in `python3 -I scripts/board.py --waiting`): `python3 -I scripts/slots.py stop <sid>`; on exit 1, leave it. Leave a slot alive in `claude agents --json` that still holds its item (`python3 -I scripts/sessions.py view --all`) to finish.
3. Run `python3 -I scripts/slots.py plan <project> <n>`. For each `<project>/<id> <status> <name>` line, start it if `proposed`, launch `<name>` with `/hq slot <project>/<id>`, and subscribe; for a line ending in `launched`, launch nothing, only `add` and subscribe. If the output is lost, run it again. Report an `only <k> of <n>: <reason>` line as is.
4. Run `/hq slots`.

`/hq slots` alone runs a [slot check](#slot-checks), then shows `python3 -I scripts/slots.py table` as is. `/hq slots stop <name|all>` runs `python3 -I scripts/slots.py stop <sid|all>`, the named row's sid from `workspace/slots.json`, then shows the table.

### Slot checks

On `/hq slots`, each slot report and each idle notice:
1. Run `python3 -I scripts/slots.py check` and act on each line in order:
   - `remove <sid>`: `claude rm <sid>`.
   - `release <sid> <scope>`: `python3 -I scripts/sessions.py release <scope> --holder <sid>`.
   - `drop <sid>`: `python3 -I scripts/slots.py drop <sid>`.
   - `replace <sid> <item>`: launch the dead slot's name (its table row) with `/hq slot <item> wait`, `add` taking `--replaces <sid>`; if it fails, the next check retries. Then `python3 -I scripts/sessions.py claim <item> --replace <sid> --to <new sid>`, drop `<sid>`, subscribe, and message the replacement `go`. A refused move (exit 3 or 4) is instead the replacement's claim refusal (below), after dropping `<sid>`.
   - `escalate <sid> <item> <last state>`: write the slot, its last state and its relaunches (its run's, in the record) to the item's `notes/slot-failures.md`, log `- <date>: waiting on you: slot <name> keeps failing: <last state> (framing: notes/slot-failures.md)` on it, append `parked`, run `python3 -I scripts/sessions.py release <item> --holder <sid>` and drop `<sid>`.
2. While the grant is active and hq owns it: run `python3 -I scripts/board.py --run-stop`; a condition is a [run stop](#run-stop). Then run `python3 -I scripts/sessions.py restart-due`; on exit 0, [hand off](../../../docs/process.md#hand-off) (trigger: restart) and stop: the note names the slots, but no slot's item is among its open items (the slots keep them), and its `owner clear` keeps the grant for a fresh hq. Slots keep working; their reports wait for the [successor](#successor).

### A slot's report

Run a slot check first; then, by what it reports:
- **An event:** nothing more.
- **Its boundary** (it released its item and waits): run `python3 -I scripts/slots.py next <sid>`. On `none`, tell the slot no item is left, then run `python3 -I scripts/slots.py stop <sid>`. On a line, start it if `proposed`, then:
  - with renames off (the table's `renames off` line) and `python3 -I scripts/sessions.py restart-due --session <sid>` exiting 0: launch the line's name with `/hq slot <project>/<id>`, `add` taking `--renames <sid>`, and subscribe; then, recorded or not, `slots.py stop <sid>`;
  - otherwise run `python3 -I scripts/slots.py rename <sid> <project>/<id>`. Exit 0 (the copy's id, or `renamed in place; renames off`): subscribe to the line's name; if stderr says `not removed: <sid>`, run `python3 -I scripts/slots.py stop <sid>`. Exit 4 (`rename failed` or `renames off`): after `rename failed`, look once more for the line's name in `claude agents --json` and, if it lists under an id other than `<sid>`, run `claude stop` and `claude rm` on that id; then message the old session to claim and run `<project>/<id>` as `/hq slot` does, and subscribe. The run's stop report names `renames off` once.
- **A claim refused:** exit 3, as at its boundary; exit 4 (a stale holder), park the take-over on the item as [Resolve the item](../../../docs/process.md#resolve-the-item) says, append `parked`, then as at its boundary.
- **A stop condition:** a [run stop](#run-stop), for the first only.
- **It ended:** `python3 -I scripts/slots.py stop <sid>`.

### Run stop

On a slot's first stop condition, `--run-stop` printing one at a slot check, or the user ending the grant (condition `user`). With other runs, ended ones included, pass `--run <run id>` to `slots.py` `end all`, `check` and `table`.
1. Run `python3 -I scripts/slots.py end all`, and message each slot that hasn't reported a stop to stop at its boundary (one waiting at it ends now).
2. Then run `python3 -I scripts/grant.py end "<condition>"`, or `"lapsed: <condition>"` for a lapse; exit 3, or 1 or 2 naming only other runs, is skipped: this one has already ended.
3. Answer a boundary report by telling the slot to end. Stop each slot that reports a stop or its end (`python3 -I scripts/slots.py stop <sid>`; on exit 1, another hq's new run holds the project and clears the row: go on as if the slot were gone); slot checks release and drop dead ending rows.
4. Once `slots.py table` prints `No slots.` (rows left by a [failed](#slots) or refused stop aside), run [step 3](#autonomous-runs) without its owner check and `grant.py end`, naming the first condition, and `renames off` if the table shows it.

### Successor

When step 4 keeps a grant, `owner set` has moved its slots' rows to this session; if it said it couldn't, fix what it names and run `python3 -I scripts/slots.py adopt`. Message each slot in `slots.py table` that this session now owns the run, subscribing, then run `/hq slots`.

### A slot: `/hq slot <project>/<id> [wait]`

hq launches this mode; it runs one item. A slot skips step 4's prompts and every restart check (a copy or replacement is a new session), never keeps, takes over or ends a grant, claims no project, and never picks an item. A *report* is one line to the owner: `SendMessage` to the name `python3 -I scripts/slots.py owner` prints at the time.
1. With `wait`, wait for hq's `go` (hq moves the claim). Otherwise claim it (`python3 -I scripts/sessions.py claim <project>/<id>`); on exit 3 or 4, report the exit and holder, and wait.
2. Run it as [an item](#an-item-run-it-and-carry-on) does, invoking deliver with `<project> <id> (from /hq run)`, step 3 here in place of *Autonomous runs*. After each item event, run `python3 -I scripts/grant.py append <project>/<id> <event>`, then `python3 -I scripts/board.py --run-stop`, then report the item, the event and what's next.
3. **Boundary:** once the item stops waiting on Claude (parked, closed, failed, or waiting on the user or other items), release it (`python3 -I scripts/sessions.py release <project>/<id>`), report, and wait. hq names the next item (claim and run it from step 1) or says none is left (end).
4. **Stopping:** after hq's stop message the slot is *ending*: it ignores `--run-stop` and exit 3 of `append` until its boundary, where it releases, reports that it ended, and ends. Not ending, a `--run-stop` condition, exit 3 of it or of `append` (no active run) or exit 1 or 2 of `append` (a refusal) means: release, report the condition, and end, taking no new item.
5. To end is to finish its turn after its report; hq stops the session. On a message that the owner changed, a slot waiting on hq sends its report again.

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
     - files and lines changed per task and per item (from deliver's `task <n> committed` and `task <n> applied` log lines)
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
- first run each item's [board check](../../../docs/process.md#board-check), since research starts work on it: on a yes, claim the item ([Resolve the item](../../../docs/process.md#resolve-the-item)) and log its `go:` line before its research; on a no, leave it out
- give each item's research to `researcher` or Explore agents in the background, within the [parallel cap and fan-out rule](../../../docs/criteria.md#agents-and-parallelism), applying the model policy; brief each researcher in the [outline](../../../docs/agents.md#brief-outline), its *Report format* asking for the [envelope](../../../docs/agents.md#report-envelope), and record the wave per [Recording a fan-out step](../../../docs/agents.md#recording-a-fan-out-step), scoped to its item, with `--phase` the item's `phase`
- then run each item's phase skill in the main session, one at a time, passing along what the research found

Drafting phase docs and every gate stay in the main session, because the phase skills ask the user questions along the way.

## Never

- Take an outward action (commit, push, PR, merge) except through deliver and its per-item approval; the one other merge is `/review`'s [owner hand-PR case](../../../docs/criteria.md#merge-rule).
- Change an item's state except through the phase skills, new-item, a waiver the user gave, `tidy backlog`'s approved changes, a grant run's backlog start, a slot's escalation or claim take-over park, a board check's `go:` line, or an `answered:` line.
- Restate a rule from process.md or criteria.md. Link to it.
