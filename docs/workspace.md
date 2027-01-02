# Workspace

The workspace is the local, gitignored planning area at `workspace/`. Every skill that records context, decisions or plans reads and writes here, and only here.

## The containment rule

**Nothing from the workspace is ever written into another repo**, including its commit messages, PR text and branch names; item slugs and plain descriptions of the work, including a PR's *Auto-decided* summary, are fine ([sensitive content](criteria.md#building-blocks)). In a project that [opts in](#tickets), so are the item's ticket ids on the PR's `Ticket:` line and in commit subjects the repo requires, and nowhere else. When working on `~/repos/foo`, skills read foo's code and may change foo's code, but specs, plans, notes, findings and logs go to `workspace/projects/foo/`. Target repos only receive the deliverable itself: code, tests, and the docs that belong to that codebase.

Claude Code always runs from the skunkworks root, so skills refer to the workspace by the relative path `workspace/`. Target repos are reached as additional directories.

## Layout

```
workspace/
  .lock                       # the workspace lock, held by scripts/reserve_id.py, scripts/records.py, scripts/sessions.py, scripts/slots.py and scripts/grant.py
  sessions/                   # the session board (process.md#parallel-sessions)
    <session id>.json         # one per open session: id, cwd, started, seen, name, claimed projects and items with phase; written by sessions.py under the lock, removed at session end or pruned
    <session id>.beat         # its heartbeat: seen and name, written lock-free by the status line and by sessions.py tool, which keeps the name
    <session id>.looked       # its last look at notices: the newest notice `at` it has read, written by sessions.py start and prompt, removed with its presence or pruned
    handoffs/
      <stamp>-<scope>.md      # one per hand-off (UTC stamp; / in the scope as -), frontmatter scope, from, at; written by sessions.py handoff write, listed by /hq (process.md#hand-off); start moves a leftover workspace/handoff.md here, scoped all
      taken/                  # handoffs a session took at its claim (process.md#resolve-the-item), pruned past the pruning age
  records.jsonl               # shared tracking records (see Records)
  records.at                  # the newest record time issued, kept through compaction
  inbox.md                    # raw ideas, not yet triaged
  slots.json                  # hq's slot record (process.md#parallel-sessions): rows by session id (project, number, name, item, owner, grant, listed, replaced, ending), `places` reserved for launches by item, and `runs` by grant stem (relaunches per slot number, renames on or off; an entry is dropped once its run is over: slots.py); written by slots.py and, on a take-over, `grant.py owner set`, under the lock
  grants/
    <date>-<slug>.md          # one per grant: words, start, projects, waived gates, owner, run log; owner, run log and `ended:` written by grant.py owner set and clear, append and end (who may: process.md#parallel-sessions); kept once ended (criteria.md#operating-modes)
  projects/
    <project>/                # one per repo or idea; slug matches the repo folder name
      project.md              # what it is, repo path(s), stack, learned conventions
      architecture/
        overview.md           # what it is, C4 context and containers, top quality attributes
        decisions.md          # index of significant decisions, by item id or standalone record
        decisions/
          <date>-<slug>.md    # standalone /architect records
      items/
        <NNN>-<slug>/         # one unit of work, numbered per project
          item.md             # metadata, summary, status log
          discover.md         # phase docs: created only when the phase is used
          define.md
          develop.md
          deliver.md
          local-config/       # a local-config item's changes (criteria.md#building-blocks), written by scripts/local_config.py; kept once archived, since the undo steps read it
            changes.json      # each change and its state
            before/           # each changed file's prior content
            undo/             # what the undo commands read
          notes/              # research, scratch, raw material; agent-log briefs and reports (<wave>-<run>[-brief].md, <phase>-<round>-<run>[-brief].md)
  archive/
    <project>/<NNN>-<slug>/   # done or dropped items, moved here intact
  reviews/
    <project>/<id>/<date>[-n]/  # one per item /review: manifest, chunks, coverage lists, refuted.md, saved diff and PR text, a local-config item's before/ and after/ copies, pr-comment.md, agent-log briefs, reports and candidates (<run>-brief.md, <run>.md, <run>-candidates.md); removed when the item closes
    <date>-<slug>[-n]/        # other reviews and Tidy evidence (<date>-tidy); naming in /review
  worktrees/
    <repo>/<branch>/          # git worktrees deliver creates per item; removed at close
```

A project doesn't need a repo yet. An idea can become a project first and gain a repo later.

A `<slug>` is kebab-case, 1–5 words: lowercase letters and digits joined by single hyphens. `scripts/reserve_id.py` enforces it for items.

## Inbox tags

`inbox.md` entries may carry `scope:<project>[/<id>]`, `from:<project>/<id>`, `on:YYYY-MM-DD` and `kept:YYYY-MM-DD` ([thresholds](criteria.md#context)). A tag needs a value (`decide on: pricing` is plain text); the board reports an invalid or future date and ignores that tag (a bad `on:` counts as undated, a bad `kept:` as not kept). Anything skunkworks appends or re-tags there adds `on:` (keeping an existing one) and `from:` with the item it came from.

## Items

Every unit of work is an **item**, with the same folder shape whatever its size. Its `kind` (`initiative`, `feature`, `task` or `investigation`; tracker levels map as [Tickets](#tickets) says) is set by [criteria.md](criteria.md#kind). Nesting is done with the `parent` field, not nested folders, so items stay flat and easy to find.

The `item.md` frontmatter is defined by [templates/workspace/item.md](../templates/workspace/item.md). Its `risk:` holds `none` or the [risk areas](criteria.md#building-blocks) the item touches: new-item sets `none` on S items, and define sets it on the rest.

## Tickets

An item can link to tickets in an external tracker:

- **Ticket ids:** item.md's `tickets: [ABC-1, ABC-2]`. An id is letters, digits, `.`, `-` and `_`. `#` is excluded because ` #` starts a frontmatter comment, and `/` because it's reserved for a cross-project `<project>/<id>` form, so GitHub's `#12` is written `GH-12`. The board shows the ids and reports bad ones as problems. While the item is active or waiting on you, they also mark those tickets as covered at the [board check](process.md#board-check).
- **Story ids:** a deliver.md task line can end with `(story: <id>)`. Ticking keeps it; commits and the changelog leave it out.
- **Ticket levels:** by default an `initiative` maps to an epic, a `feature` to a story, a `task` to a task or sub-task, and an `investigation` to a spike. A `## Ticket hierarchy` section in project.md overrides this.
- **Opt-in:** `- PR ticket line: yes` in *Ticket hierarchy* lets [deliver](../.claude/skills/deliver/SKILL.md) put the ids on the PR's `Ticket:` line, and in commit subjects when the repo requires them.

No skill writes to a tracker: updating tickets stays the user's step, or is done on request.

## Phase docs

Each phase writes one file from its [template](../templates/workspace/), and the next phase reads it. [process.md](process.md) says what each phase does.

Under each review round's heading in deliver.md *Review*, review writes `review plan: <case> · <n> finders (<groups>) · <model>`, its [scaling](criteria.md#agents-and-parallelism).

## Records

`records.jsonl` holds short dated notes sessions leave each other, one JSON object per line. Only `scripts/records.py` writes and reads it (commands in its docstring). Each record has seven fields:

- `at`: ISO 8601 with microseconds and a UTC offset, set by the helper under the workspace lock, strictly later than every earlier record's
- `scope`: a `/`-separated path such as `skunkworks/083/deliver/task-2`; reads match a prefix by whole segments, and an empty prefix reads all
- `kind`: a [registered kind](#record-kinds)
- `text`: non-empty
- `affects`: a list of scope paths, possibly empty
- `until`: an ISO date or null
- `attrs`: an object with any keys

A record expires at its kind's retention after `at`, or at the end of its `until` day in UTC, whichever comes first. Reads skip expired records, unparseable lines and unregistered kinds. Every append also removes expired records, leaving other lines as they are. Kinds come from the docs/workspace.md of the repo holding the workspace, so a worktree's older copy can't expire live records. If the clock jumps ahead, later `at`s stay 1 µs apart after the latest until the clock catches up.

## Record kinds

`scripts/records.py` refuses a record whose kind isn't listed here. Scope level is `session` or `action`; required fields come from the seven other than `at` and must be non-empty; retention is a positive number of days; the pick-up point says who reads it. [Adding a kind](how-to.md#add-a-record-kind) is one row:

| Kind | Scope level | Required fields | Retention (days) | Pick-up point |
|---|---|---|---|---|
| `brief` | action | `scope`, `text`, `attrs` | 90 | the coordinator: the open-runs and render commands |
| `report` | action | `scope`, `text`, `attrs` | 90 | the coordinator: the open-runs and render commands |
| `notice` | session | `scope`, `text`, `attrs` | 7 | sessions.py's views and prompt hook |

`brief` and `report` are the agent log, written by `scripts/agent_log.py` (commands in its docstring), one record per state change, scoped `<project>/<id>`. Their attrs hold `run` (`<agent>-<n>` per item and phase), `agent`, `phase` and `round` (the review folder or `wave-<n>`); `text` is the brief's objective or the report's summary. A refute run's `brief` adds its `candidates` (`id` `C<n>`, numbered per round, `severity`, `location`, `issue`, `scenario`), which its re-briefs keep. A `report` adds the envelope's `status` (`completed`, `failed`, `input-required`), `artifacts`, `coverage` and `open`, a failed parse's `reason`, and the parsed body: the verifier's `results` (`ac`, `result`, `detail`), a finder's `findings` (`severity`, `location`, `issue`, `scenario`) or a refute run's `verdicts` (`id`, `verdict`, `why`).

A `notice`'s attrs hold the posting `session`, its `name` and the `event`; when hq moves or releases a slot's claim, also `holder`, the id of the slot that got it or let it go.

## Log vocabulary

`item.md`'s log is the item's state history. Skills write these lines (newest last) and read them to resume:

| Line | Written by |
|---|---|
| `created` | new-item |
| `<planning phase> drafted` / `<planning phase> revised` | discover, define, develop |
| `<phase> reopened` | the phase skill, when revising an approved phase |
| `<phase> waived: <reason>` / `<phase> waived: grant: <the user's words>` | hq, only when the user explicitly waives a gate; the phase skill, at a gate a [grant](criteria.md#operating-modes) waives |
| `discover answers: <summary>` | discover, whenever the user answers open questions |
| `<phase> approved` | the phase skill, on the user's approval |
| `<phase> auto-approved: <reason>` | discover, define, develop, under the [gate policy](criteria.md#gate-policy) |
| `<phase> auto-decided: <n>` | discover, define, develop, under the [gate policy](criteria.md#gate-policy) |
| `re-sized <old>→<new>: <condition>` | any skill, on the user's agreement |
| `deliver authorized: <actions>` / `deliver authorized: standing (<actions>)` | deliver; `standing` under the [gate policy](criteria.md#gate-policy) |
| `task <n> committed <sha> · <files> files, +<added>/-<deleted>` | deliver |
| `task <n> applied <change id> · <files> files, +<added>/-<deleted>` / `task <n> applied none · 0 files, +0/-0` | deliver, in a [local-config item](criteria.md#building-blocks) instead of `committed`: the change id once the task is done, `none` before the item's first change; a task that only edits the workspace or runs a check counts `0 files, +0/-0` |
| `blocked: <cause>` / `unblocked: <how>` | deliver; discover, define, develop for a [declined](process.md#park-or-ask) parked gate approval (`blocked: <phase> approval declined: <answer>`), then `unblocked: approved` or `unblocked: revision` |
| `check deferred to <NNN>: <check>` / `check deferred to <NNN> (from <origin NNN>): <check>` | deliver: the first in the original item, the second in the follow-up |
| `PR opened <url>` | deliver |
| `review: <verdict>` | review; the [verdict](review-rubric.md#verdict) line, whose `<sha>` is the change id in a local-config item |
| `merged <sha>` / `merged <sha> (autonomous)` | deliver; `(autonomous)` when it merged under the [merge rule](criteria.md#merge-rule) |
| `split: <choice>` / `split: child of <id>` / `re-kinded <old>→initiative: <signal>` | split; hq, on `tidy backlog` grouping (`child of`) |
| `child <NNN> added: <title>` / `child <NNN> done` | new-item, deliver (in the parent); hq, on `tidy backlog` grouping |
| `dropped: <reason>` / `absorbed <project>/<id>` / `dependency <id> dropped` | hq, on approved `tidy backlog` changes |
| `started by grant run` | hq, when a grant run starts a `proposed` item ([Carry-on](criteria.md#operating-modes)) |
| `waiting on you: <what>` / `waiting on you: <question> (framing: <where>)` / `waiting on items: <ids>` | deliver, at any stop where the next step isn't Claude's, including `waiting on you: review status not posted: <reason>` (the status check or post failed; nothing merges), `waiting on you: review cap reached: <n> open Blocking (fix and re-review, or accept)` (a `failed` round reached the [review round cap](criteria.md#agents-and-parallelism); its Non-blocking findings go to the inbox) and `waiting on you: merge refused: <reason>` (the [merge rule](criteria.md#merge-rule)'s base check or GitHub refused the merge); `waiting on you:` also hq, for a slot that keeps failing (`waiting on you: slot <name> keeps failing: <last state> (framing: notes/slot-failures.md)`), and discover, define, develop and architect, for a [parked](process.md#park-or-ask) question, whose line names where its [framing](criteria.md#questions) is written (a stale-claim take-over holds it in the line) |
| `answered: <question> → <answer>` | hq, when the user answers a [parked](process.md#park-or-ask) question; deliver, when the user accepts a [local-config item](criteria.md#building-blocks)'s Blocking finding (`answered: <finding> → accepted`); returns the item to Claude, and the phase skill applies it on its next run |
| `host change approved: <what> at <where> via <how>` / `host change approved: change <n>: <what> at <where> via <how>` | deliver, when the user approves a [host change](criteria.md#building-blocks); the second for each listed change of a local-config item, `<n>` its number in `local-config/changes.json` |
| `handoff: instruction not applied: <quote>` | discover, define, develop, deliver, architect, under a grant or mode `autonomous`, for each standing instruction in a handoff taken at the [claim](process.md#resolve-the-item); the next hand-off lists it under *Pending with the user* |
| `handoff: <trigger>` | hq, deliver, in each open item the note names; `<trigger>` is `item close`, `run stop`, `corrections`, `stale spec`, `fill` or `restart` |
| `go: told <tickets>` / `go: <words>` | discover, define, develop, deliver, architect, and hq for several items at once, when the user starts an item anyway at the [board check](process.md#board-check): the tickets they were told about, or their words when the board can't be read; never changes the next action |
| `ledger: <note>` | anyone: an optional note for the change ledger, which leaves out a local-config item's |
| `done` | deliver |

Free-form lines are fine for anything else worth recording.

The board prints a `Log check:` line for an open item whose log breaks this vocabulary: a `revised` after an approval with no `reopened`, a malformed `task` line (`applied` outside a local-config item and `committed` in one included), fewer `review plan:` lines in deliver.md than `review:` verdicts (items with `risk:`), or a `check deferred to <id>` to a missing item, to its own item, or with no matching `(from <id>)` line in the follow-up.

### Run log events

A [grant](criteria.md#operating-modes)'s run log holds one line per item event: `advanced` (a gate passed), `closed` (item done), `parked` (question parked), `started` (backlog item started), `blocked` (item logged `blocked:`) or `failed` (a check still failing after its retry, a failed review, or challenge findings past the re-run limit).
