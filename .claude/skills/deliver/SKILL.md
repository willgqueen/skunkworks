---
name: deliver
description: Run the Deliver phase for a workspace item. With one approval for the item, build its tasks in an isolated worktree of the target repo (one implementer subagent and one commit per task), verify every acceptance criterion, push, open a PR, review, merge when the merge rule allows, and close and archive the item. Local-config items (no repo) are applied in place, reviewed and closed without a merge. Investigations end with findings; initiatives close when their children are done. Resumable. Use when an item is ready for delivery, when the user asks to build, implement, ship or finish an item, or to resume one that is waiting.
argument-hint: <project> <item id or slug>
---

# deliver

Carry the item to its [definition of done](../../../docs/criteria.md#definitions-of-done), following [docs/process.md](../../../docs/process.md). `deliver.md` holds the state: every stage records its result there and in item.md's log, so running `/deliver` again picks up where the last run stopped.

The target repo receives only its own code, tests and docs; nothing else from the workspace goes into its commits, PRs or branches, except, when the project [opts in](../../../docs/workspace.md#tickets), ticket ids on the PR's `Ticket:` line and in commit subjects the repo requires ([containment rule](../../../docs/workspace.md#the-containment-rule)).

## 1. Load and check readiness

- [Resolve the item](../../../docs/process.md#resolve-the-item), after dropping a trailing `(from /hq run)` ([step 7](#7-merge-and-close)). Read *Resolve the item* before running anything: its board check comes before the claim.
- Read `project.md`, `item.md`, `define.md`, `develop.md` and `deliver.md`, where they exist, and the effective policy: `python3 -I scripts/board.py --policy <project>`.
- Put questions to the user as [Park or ask](../../../docs/process.md#park-or-ask) says, and apply `answered:` lines logged since a park as it says. A destructive or [hard-to-reverse](../../../docs/criteria.md#building-blocks) operation always stops and asks now, in [every mode](../../../docs/criteria.md#operating-modes).
- If the item isn't [ready for deliver](../../../docs/criteria.md#phase-state), say what's missing and stop.
- **[Local-config item](../../../docs/criteria.md#building-blocks):** [step 10](#10-local-config-items) replaces steps 2–7, including where the next two bullets name one.
- **Resume:** if item.md's log has a `deliver authorized` line, find the first stage that isn't finished, using deliver.md and the log. Say where you're resuming and go there. Actions outside the authorized list still need a new approval. `deliver authorized` lines add up (separate approvals are separate lines); a [lapsed](../../../docs/criteria.md#gate-policy) standing authorization ends only the standing one.
- **Blocked:** if `status: blocked`, check that the logged cause is resolved before resuming. If it is, set `status: active` and log `- <date>: unblocked: <how>`. If it isn't, report it and stop. A `blocked: deliver approval declined:` cause is resolved only by asking [step 2](#2-plan-and-approve)'s approval at once, never parked or standing-authorized: a yes logs `unblocked: approved`, then `deliver authorized: <actions>` ([Park or ask](../../../docs/process.md#park-or-ask)); a no leaves it blocked.

Refer to acceptance criteria as **AC1, AC2, …**, numbered by their order in define.md.

## 2. Plan and approve

Investigations go to [step 8](#8-investigations), and initiatives to [step 9](#9-initiatives), after the approval in point 5. They skip the repo checks in points 1–2. A code item whose project has no repo can't be delivered: say so and stop.

1. **Context:** the item's kind, plus the repo setup:
   - remote: `git -C <repo> remote`
   - CI: `.github/workflows/` or other CI config

   Together these pick the definition of done.
2. **Prerequisites:** for a GitHub remote, run `gh auth status`. If it fails, say so and stop before planning, since pushing will need it.
3. **Fill deliver.md** from [the template](../../../templates/workspace/deliver.md):
   - **Plan:** the definition of done, worktree, branch and authorized actions.
   - **Tasks:** copied from develop.md (L), from define.md's approach (M), or one task from the Intent (S). If the phase that would supply them was [waived](../../../docs/criteria.md#phase-state), draft the tasks here from what does exist (define.md's criteria, or the Intent), and show them in the plan for approval (under a [standing authorization](../../../docs/criteria.md#gate-policy), nothing is asked: list them in the auto-decided summary).
   - **Inbox asks:** for a feature or task, open `workspace/inbox.md` asks tagged `scope:<project>/<id>` for this item are offered as extra tasks in the plan; accepted ones become tasks and their bullets are removed from the inbox. Under a [standing authorization](../../../docs/criteria.md#gate-policy) the plan lists them without adding them (they're left for close). Investigations and initiatives skip this.
   - **Branch:** follow the repo's convention if its CLAUDE.md or CONTRIBUTING states one; otherwise `<type>/<slug>` (`feat` for features; `fix`, `chore` or `refactor` for tasks).
   - **Commit tickets:** for a feature or task in a project that opts in, whose repo's CLAUDE.md or CONTRIBUTING requires a ticket id in commit subjects: that format with the item's first ticket (`board.py --item <project>/<id>`'s `tickets`), without any closing keyword (step 6). If `tickets` is empty, or the format can't be met without a closing keyword, ask in point 4; never invent an id. Otherwise `none`.
4. **Show the plan:** definition of done, worktree path, branch, tasks, and every outward action: commits (with their commit tickets), push, PR, review (with its status and PR comment), and merge, saying whether the [merge rule](../../../docs/criteria.md#merge-rule) can allow deliver to merge or whether the user will. List any [host change](../../../docs/criteria.md#building-blocks) the item's Intent, spec or check commands already need (a fetch that can't be turned off, such as `./gradlew`; never for investigations) as its own question; make each approved one before [step 4](#4-build-one-task-at-a-time), as [Host changes](../../../docs/process.md#host-changes) says.
5. **Ask for one approval for the whole item.** When given, log `- <date>: deliver authorized: <actions>` and set `status: active`, `phase: deliver` and `updated`. Don't ask again per commit. When the policy shows `standing: yes`, a [low-risk](../../../docs/criteria.md#gate-policy) item isn't asked for the actions the [standing authorization](../../../docs/criteria.md#gate-policy) covers: log `- <date>: deliver authorized: standing (<actions>)` instead, state that authorization and the plan in chat, and continue. Any other planned outward action is asked as its own approval, and merge follows the [merge rule](../../../docs/criteria.md#merge-rule). Step 6 re-checks low-risk before each push ([lapse](../../../docs/criteria.md#gate-policy)).

## 3. Create the worktree

- Record `git -C <repo> status --porcelain` for the user's checkout in the Plan, as the *checkout baseline*, so resumed runs can compare against it too. Record it only once, on the first run.
- If there's a remote, `git -C <repo> fetch`. The base is the latest default branch (`origin/<default>` when there's a remote).
- Create the worktree, depending on what already exists:
  - **Neither exists:** `git -C <repo> worktree add <skunkworks>/workspace/worktrees/<repo>/<branch> -b <branch> <base>`, then record the base sha in the Plan.
  - **Worktree exists** (an earlier run): reuse it.
  - **Branch exists without its worktree:** `git -C <repo> worktree add <path> <branch>`.

  In the last two cases, keep the base sha already in the Plan.

## 4. Build, one task at a time

For each unchecked task, in order:
1. **Implement:** start the `implementer` agent (applying the [model policy](../../../docs/criteria.md#agents-and-parallelism)) with:
   - the worktree path
   - the task's line from deliver.md and each AC it serves from define.md, quoted word for word, saying the quote wins over any paraphrase
   - the check commands from project.md
   - the relevant approach and decisions

   It asks for no envelope and writes no agent log records ([briefs and reports](../../../docs/agents.md#briefs-and-reports)).
2. **Review the result:** read its report and `git -C <worktree> diff`. Confirm the change:
   - stays within the task and matches the approach
   - contains no workspace or [sensitive](../../../docs/criteria.md#building-blocks) content, ticket ids included (an opt-in allows them only in commit subjects and the PR line)
   - leaves the user's checkout as it was (compare against the checkout baseline in the Plan)
3. **Check:** run the checks yourself in the worktree, and report the results faithfully. If they fail, send the failure output back to the implementer **once**. If they still fail, stop (see below). Run them with every auto-fetch off, as the [host change](../../../docs/criteria.md#building-blocks) rule says. A check that fails for a tool missing outside the repo's own setup isn't sent back: stop the run and block as [Host changes](../../../docs/process.md#host-changes) says. The same applies to a check step 5 runs.
4. **Commit:** one commit for the task, with the message following [templates/repo/commit.md](../../../templates/repo/commit.md) (repo conventions override it), without the task's `(story: <id>)`, and with the Plan's *Commit tickets* (none if the Plan has no such line); no other ticket id, and never a closing keyword.
5. **Record:** tick the task in deliver.md as `- [x] <n>. <task> (<sha>)`, `<task>` keeping any `(story: <id>)` suffix, add a progress note with, per test in the implementer's **Tests**, a line `tests: <name> (fails if <change>)` or `tests: <name> (deleted)`, plus `; edit: <class>: <reason>` for an edit or deletion, and log `- <date>: task <n> committed <sha> · <files> files, +<added>/-<deleted>` (from `git show --shortstat`), which calibration uses.

**Stop the run** if a check is still failing, there's an unexpected blocker, the implementer reports the task can't be done as described, or a [re-size trigger](../../../docs/criteria.md#size) appears:
- set `status: blocked` and log `- <date>: blocked: <cause>` (for a re-size, recommend it and log it only when the user agrees)
- report the cause
- push nothing

## 5. Verify

If define was waived there are no ACs: verify against the Intent instead, and say so in *Verification*. Otherwise, first run the repo's check commands once yourself in the worktree. Then split the ACs into at most cap-many groups and give each group to a `verifier` agent (read-only), in parallel, with a brief in the [outline](../../../docs/agents.md#brief-outline) whose *Plan excerpts* quote the group's ACs from define.md word for word, whose *Inputs* include those check results, and whose *Report format* asks for the [envelope](../../../docs/agents.md#report-envelope) (see the [fan-out rule](../../../docs/criteria.md#agents-and-parallelism) and model policy). Record the wave in the [agent log](../../../docs/agents.md#briefs-and-reports) (`python3 -I scripts/agent_log.py`, with `--scope <project>/<id>`; round `wave-<n>`, one past the item's last wave):
- **At each spawn:** write the objective with the Write tool to the item's `notes/<wave>-<run>-brief.md` and run `brief --run verifier-<n> --agent verifier --phase deliver --round <wave> --text-file <path>`, with `<n>` new in the item's deliver phase.
- **Each report:** write it with the Write tool to the item's `notes/<wave>-<run>.md` and run `report --run <run> --file <path>`. On exit 3, re-run that verifier once (its `brief` recorded again, same run and wave) and pass the new report with `--retry`; a second bad one is recorded `failed`.
- **`pending: needs <command>`:** run it yourself in the worktree and re-brief the same run with the output.
- **Before recording:** wait for the runs `open --phase deliver` prints as `open`. Answer each `input-required` run's questions and re-brief it; one only the user can answer is a pending check (below). Re-brief a `stalled` run, or close it (`close --run <run> --abandoned`) and stop as a pending check does. Close any run left from an earlier wave the same way.

Then `render verification` prints the wave's latest result per AC. Record those lines in deliver.md's *Verification*, adding your own checks and decisions, each AC as:
- `verified: <how>`, or `verified: <how> (tests: <names>)` when tests check it
- `pending: <why>`
- `deferred to <NNN>: <why it can't run here>`, only when the [deferral rule](../../../docs/criteria.md#deferring-a-check) allows it; log the deferral in both items ([vocabulary](../../../docs/workspace.md#log-vocabulary)), and add the check to the follow-up's define.md (or to its Intent, if it isn't defined yet).

End *Verification* with `Coverage: <accounted>/<total> ACs`; any AC not accounted for keeps the item open ([complete coverage](../../../docs/criteria.md#complete-coverage)).

A rendered `failed` result is a failing check: fix it with an extra task through step 4, or stop as step 4 describes. A pending check that isn't deferred, or an AC with no rendered line (its run `failed`), keeps the item open. Report it and stop; the next run resumes here.

## 6. Publish and review

- **skunkworks items that change `.github/workflows/ci-*.yml`:** after the merge, tag the merge commit with the next `ci-v<n>` release as [docs/ci.md](../../../docs/ci.md#rules) says and push the tag; include that in the item's authorized actions.
- **Before every push** (fix re-pushes included), under a standing authorization, apply its [lapse](../../../docs/criteria.md#gate-policy) rule; on a lapse, log `- <date>: waiting on you: standing authorization lapsed: <why>; approve <actions>`.
- **skunkworks items:**
  - before every push (including re-pushes after fixes), in the worktree:
    1. regenerate the changelog (`python3 -I scripts/ledger.py --changelog --item <id>`). It lists done or merged items plus this one, so unmerged items stay out, and refuses to write lines that look sensitive. It exits 1 without writing when a commit since deliver.md's base sha (generated-only ones excepted) has no `task <n> committed` line, or when it prints `can't check: <why>`; then log the missing task lines (or fix the cause) and regenerate
    2. commit it as part of the item, then run `python3 -I scripts/test.py`; fix a failure with an extra task through step 4, or stop as step 4 describes
  - before opening the PR, write its title and body to one file and run `python3 -I scripts/leak_check.py --text <file>`; on a hit, stop and fix the text first
- **Remote:**
  - push: `git -C <worktree> push -u origin <branch>`
  - open the PR with `gh pr create`, writing the body to a file first, following [templates/repo/pull-request.md](../../../templates/repo/pull-request.md) (a repo PR template overrides it); the title never carries a ticket id. If the project opts in and `board.py --item`'s `tickets` isn't empty, the body has the line `Ticket: <ids, comma-separated>`, appended to a repo template's body; never a closing keyword (`Closes`, `Fixes`, …), which would close the ticket on merge
  - if the item's log has `auto-approved`, `auto-decided`, `waived: grant:` or `deliver authorized: standing`, the body file (before any leak check) adds an *Auto-decided* section (the *auto-decided summary*): each auto-approved gate with its challenger findings and fixes, each gate a grant waived, each auto-decision with its rationale, the standing authorization, and any tasks drafted after a waived phase. Summarize in plain words from the phase docs' *Challenge* and *Auto-decided* sections; no workspace paths, file:line locations into workspace docs, internal links or copied planning text ([containment rule](../../../docs/workspace.md#the-containment-rule))
  - log `- <date>: PR opened <url>`
- **Local only:** no push or PR. The review covers the branch diff. If the log has those lines, give the auto-decided summary (same rules) in step 7's merge-ready report.
- **Review:** run the **review** skill on the item (`<project> <id>`). It appends to deliver.md *Review* and logs its [verdict](../../../docs/review-rubric.md#verdict). No PR is reported ready or merged before a full review at its final pushed head ([merge rule](../../../docs/criteria.md#merge-rule)).
  - If the verdict is `incomplete`, run `/review` again, up to the [re-run limit](../../../docs/criteria.md#complete-coverage); if it's still incomplete, stop and log `waiting on you: review incomplete (<what's missing>)`.
  - If the review's `review_status.py required` or `post` fails, log `- <date>: waiting on you: review status not posted: <reason>` and stop; nothing merges. Once the cause is fixed, re-run only review's *Status* step (`review_status.py required`, then `post` where it prints `yes` or merge policy is `auto`) with the verdict line already logged for that head; no new review.
  - **Round cap:** when the latest verdict is `failed`, no `review cap reached` line follows it, and `review_rounds` (`python3 -I scripts/board.py --item <project>/<id>`) has reached the [review round cap](../../../docs/criteria.md#agents-and-parallelism), start no fix tasks: append each of that round's Non-blocking findings in *Review* to `workspace/inbox.md` as `- <file:line>: <issue> scope:<project>/<id> on:<date> from:<project>/<id>`, log `- <date>: waiting on you: review cap reached: <n> open Blocking (fix and re-review, or accept)` (`<n>` from the verdict) and stop. Before the user answers, a re-run puts that question as [Park or ask](../../../docs/process.md#park-or-ask) says, logging and sending nothing again. Their answer goes to the next bullets; a later `failed` round checks the cap again.
  - Fix Blocking findings as extra tasks through step 4, or record the user's explicit acceptance.
  - After fix commits, push again (remote), then re-run the review on the new changes and wait for CI again. Only the results for the final pushed head count.
- **CI:** if the repo has CI, wait until it's [green](../../../docs/criteria.md#definitions-of-done) (for example, `gh pr checks <pr url> --watch` filtered to the required checks and `ci-ok / ok`, in the background, with a time limit) and record the result in *CI*. A failing required check stops the run, as in step 4.

## 7. Merge and close

**Merge:** re-read the policy (`python3 -I scripts/board.py --policy <project>`). If the [merge rule](../../../docs/criteria.md#merge-rule) allows it (its `merge`, and `git -C <worktree> diff --name-only --no-renames <base sha>...HEAD`, with the Plan's base sha, lists no guardrail path), merge:
- **Remote:** use the merge rule's [method](../../../docs/criteria.md#merge-rule), with the repo from the `PR opened <url>` line, and its base check against the Plan's base sha. If the check or GitHub refuses, log `- <date>: waiting on you: merge refused: <reason>` and stop.
- **Local only:** merge into the default branch in the user's checkout. Do this only if that checkout is on the default branch and clean; otherwise ask.

Log `- <date>: merged <sha> (autonomous)`.

If the merge rule doesn't allow it, report that the PR (or branch) is ready for the user to merge, and stop. For a local-only repo, include the auto-decided summary from step 6. The next run checks whether it was merged: `gh pr view <pr url> --json state` for a PR; otherwise, with a remote, `git -C <repo> fetch` (if it fails, say so and stop), then `git -C <repo> merge-base --is-ancestor <branch> origin/<default>`; local only, `git -C <repo> branch --merged <default>`. Once merged, log `- <date>: merged <sha>`.

**Close**, once the definition of done is met:
1. **Update the checkout** (code items with a remote): `git -C <repo> fetch`, then, only if the user's checkout is on the default branch and clean (`git -C <repo> status --porcelain` empty), `git -C <repo> merge --ff-only origin/<default>`. Otherwise (another branch, uncommitted changes, a failed fetch, or a diverged branch the fast-forward refuses) change nothing and say why in the report. A local-only repo already has the merge.
   - **Restart notice**, only when the item's repo is skunkworks and the fast-forward succeeded: with the checkout's HEAD before and after it, run `python3 -I scripts/sessions.py restart --from <before> --to <after> --repo <repo>`. When it prints `posted`, send each `push:` name a `SendMessage` with the notice (`python3 -I scripts/sessions.py restart-due`'s line), saying it's information, not approval. The report names the notice, or the failure when `restart` exits non-zero or a send fails; neither stops the close.
2. Remove the worktree: `git -C <repo> worktree remove <path>`, and the item's review folder `workspace/reviews/<project>/<id>/` (and `<project>/` if that leaves it empty). For a Tidy item, also remove its `<date>-tidy` folder. Delete the local branch with `git -C <repo> branch -d <branch>`, which only works once it's merged. If it refuses but `git -C <repo> merge-base --is-ancestor <branch> origin/<default>` succeeds (a pruned upstream and no fast-forward), use `branch -D`.
3. Complete the *Outcome*. For code items, add the PR link and the merge sha. For investigations, keep the findings already written there. For initiatives, summarize the children and their outcomes.
4. Set `status: done`, log `- <date>: done`, write `<title> closed` with the Write tool to the item's `notes/notice.md` and post it (`python3 -I scripts/sessions.py post --scope <project>/<id> --event close --text-file <that file>`), release the item's claim (`python3 -I scripts/sessions.py release <project>/<id>`), and move the item folder to `workspace/archive/<project>/`.
5. If the item has a parent, log `- <date>: child <NNN> done` in the parent.
6. Offer additions to project.md's *Conventions learned* from what this item taught.
7. **Scoped asks:** offer one choice for each `workspace/inbox.md` ask still tagged `scope:<project>/<id>` for this item; none is removed without a choice:
   - a new item, through **new-item**, which removes the line
   - re-tagged `scope:<project>`: keep the bullet's `on:` (add `on:<today>` only if none) and add `from:<project>/<id>`
   - dropped: the line is removed

   When questions [park](../../../docs/process.md#park-or-ask), 6 and 7 aren't asked: re-tag each ask `scope:<project>` as above, and list the *Conventions learned* offers in *Outcome*. Both go in the report and in the hand-off's *Pending with the user* (step 8's, or hq's run stop).
8. [Hand off](../../../docs/process.md#hand-off) (trigger: item close; it also asks for a restart when one is due), unless the call ended with `(from /hq run)` (hq's grant run): then the hand-off [waits](../../../docs/criteria.md#context) for that run's stop.

## 8. Investigations

No worktree, branch or PR. Research with read-only reads and commands. A scratch worktree is allowed for experiments; it's never committed, and it's removed afterwards.
- In *Outcome*, answer each of define.md's questions with evidence that meets its standard, then give a recommendation.
- Make no [host change](../../../docs/process.md#host-changes), and don't propose one. When evidence would need a tool that isn't available, answer from what is, mark the answer `unverified: <what's missing> (<what would verify it>)` in *Outcome*, and defer that check as [step 5](#5-verify)'s `deferred to` bullet says.
- Verify against define.md (step 5), and offer to create the recommended follow-up items with **new-item**.
- Close as in step 7, without the merge.

## 9. Initiatives

- Find the children: items whose `parent` is this id, in `items/` and `archive/`.
- If any are neither done nor dropped, list them with their phase and status, and stop.
- Otherwise, verify the initiative's own ACs (step 5) and close as in step 7, without the worktree or merge.

## 10. Local-config items

No worktree, branch, commit, push, PR, CI or merge, and no subagent changes anything: the main session does every task, in this checkout. `<command> <n>` below is `python3 -I scripts/local_config.py <command> <project> <id> <n>` (`plan`'s JSON is in its docstring).

**Plan:**
- Fill deliver.md as [step 2](#2-plan-and-approve)'s *Tasks* and *Inbox asks* say, with its *Changes* line instead of the worktree, branch, tickets and baseline. Tasks that only edit the workspace, run a check or act outward are ordinary tasks.
- `plan` each local-config change before reading its file: a refusal shows no content. If only the text doesn't fit, read the file, correct the change and `plan` it again.
- **Refused** for its path or a secret, here or for a later fix: [stop the run](#4-build-one-task-at-a-time) with `blocked: <path>: <why>`, never repeating the value. Don't ask for approval, and don't make the change another way.
- **No local-config change left:** say there's nothing to deliver this way, and ask whether to drop the item or change its kind or `repos`.
- On a re-run before approval, start from `show`: `drop` what no longer applies.

Every change is asked [at once in every mode](../../../docs/criteria.md#building-blocks), never parked or standing: no `waiting on you:` line, even if the turn ends on the question, which the next run asks again.

**Ask** one question for the whole item: `show`'s output in full, each task's checks, the ordinary tasks, the review, every outward action by name, and step 6's auto-decided summary where it applies. Any other host change is asked as step 2's point 4 says.
- **Yes:** log `- <date>: host change approved: change <n>: <what> at <where> via <how>` for each change, then `- <date>: deliver authorized: <actions>`, and update item.md as step 2's point 5 says. Apply nothing before that.
- **With changes:** `drop` and `plan` what they change, then ask again.
- **No:** set `status: blocked` and log `- <date>: blocked: deliver approval declined: <answer>`.

**Apply** each unticked task, in order:
1. For each of its changes: `begin <n>`, which first saves what was there, make exactly that change with the tool it prints, `end <n>`. An MCP server changes only through `claude mcp`: never copy or edit `~/.claude.json`, of which only that server's entry is saved. On a resume, `show` marks changes `[begun]` or `[made]`: skip the made ones; `begin` says whether a begun one still has to be made.
2. If `end` finds the change in place but something else different, show the difference and ask at once: keep it (`end <n> --keep-others`, noted in *Progress*), or put it back (its own [host change](../../../docs/process.md#host-changes)) and `end <n>` again.
3. If any command stops on another difference, show the approved text against the file and [stop the run](#4-build-one-task-at-a-time) with `blocked: <path>: <what differs>`: never overwrite it, and ask nothing in this run. The next run resumes if the expected text is back; otherwise `drop` the change, if it's not yet made, and ask its replacement as a fix is. If `drop` stops, show the difference and ask at once: put it back (its own host change) and `drop` again, or, only if the user says it's someone else's, keep it (`drop <n> --keep-others`, noted in *Progress*).
4. Run the task's checks here, following step 4's rules on auto-fetch and missing tools, and record each command and result in *Progress*.
5. Once they pass, tick the task and log `- <date>: task <n> applied <change id> · <files> files, +<added>/-<deleted>` ([its `none` form](../../../docs/workspace.md#log-vocabulary)): the id from `status`, the counts from `show`.

**Fix** a failed check, a `failed` AC or a Blocking finding before any later task. A fix to local config is a new change: `plan` it, show it and ask at once, a finding's question also offering to accept it.
- **Yes:** log its `host change approved:` line, then apply it, in the failing task or as an extra one.
- **No:** set `status: blocked` and log `- <date>: blocked: host change declined: change <n>: <answer>`. The next run asks it again at once; a yes first logs `unblocked: approved`.
- **With changes:** as in *Ask*.
- **Accepted:** record the user's words in *Review* beside the finding, with the change id, log `- <date>: answered: <finding> → accepted`, and `drop` its planned fix.

**Verify** as [step 5](#5-verify) says, with `status` and the checks run here; after a fix, verify the ACs it affects again.

**Review** with the **review** skill, following step 6's bullets on an `incomplete` verdict and the round cap; after a fix, review again.

**Close** in the same run, once every AC is verified or deferred, and:
- `status` passes; otherwise stop as *Apply*'s point 3 says
- `python3 -I scripts/review_plan.py <project> <id>` prints `unchanged head`; otherwise review again
- that verdict is `passed`, or every open Blocking finding is accepted at its change id

Then write *Outcome*: `undo`'s output as is, any other difference `status` lists, and each accepted finding. Finish with [step 7](#7-merge-and-close)'s *Close* points 2–8, without the worktree and branch.

**Resume** at the first of these not finished: approval, tasks, verification, review, close. Ask first about a planned change that has no `host change approved:` line.

The report names the changes made instead of commits, PR and CI. Whenever the item is left blocked after a change, it gives `undo`'s output in full: it's complete even when `undo` exits 1.

## Report

At every stop where the next step isn't yours (a pending check, open child items, a missing prerequisite like `gh` auth or a repo, a PR to merge), log `- <date>: waiting on you: <what's needed>`, or `- <date>: waiting on items: <ids>` for an initiative's open children, so the board and hq know to stop.

At every stop, give the item path, the stage reached, what was done (commits, PR, review, CI), the AC verification summary, and what happens next: who acts, and what running `/deliver` again will do.
