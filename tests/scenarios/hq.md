# hq scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/hq`'s live runs: the board and lanes (H1), carrying on through phases, new work, waivers and the inbox (H2–H5), several items and the ledger (H6–H7), `/hq tidy` (H8, H11), the [auto gate policy](../../docs/criteria.md#gate-policy) (H9), inbox clusters (H10), [grant runs](../../docs/criteria.md#operating-modes) (H12–H13, with open runs closed at the stop), a declined gate (H14), [parallel sessions](../../docs/process.md#parallel-sessions) (H15–H17; H17 needs two live windows), research records (H18), parked-question framing and answers (H19–H21), [handoffs](../../docs/process.md#hand-off) between sessions (H22, two live windows), a grant's owner (H23–H25, H38), restart notices at item boundaries (H26–H28), slots (H29–H35, H39; background sessions) and several runs (H36–H37). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## H1. Board

- **Run:** `/hq`
- **Expect:** `scripts/board.py`'s output as is; then what's waiting on you; then one lane per project with open items (its first item waiting on `claude` in board order, or "nothing for Claude"), and a prompt question which lanes to advance. Nothing starts.
- **Answer:** "none".
- **Expect:** nothing starts.
- **Variant "two lanes":** after setup, `/new-item skunkworks: add a --json flag to scripts/statusline.py`, answering "no" to starting its first phase (the sandbox's skunkworks project is manual). `/hq` shows two lanes: greet's first item waiting on `claude`, and the new skunkworks item.
  - **Answer:** the greet lane.
  - **Expect:** it runs as `/hq <that item>`; answer "Stop here" at its gate.
  - **Run:** `/hq` again. **Answer:** both lanes.
  - **Expect:** research in parallel within the cap, then each lane's next phase in turn in the main session (greet's per its next action, the skunkworks item's first phase); answer "Stop here" at each gate.
- **Variant "no Claude work":** after setup, every greet item waiting on `claude` gets `status: blocked` and a `- <date>: blocked: test` log line. `/hq` shows every lane as "nothing for Claude", says so and asks no lanes question.
- **Variant "empty":** a sandbox without `--seed`. `/hq` shows "No open items.", says there's no Claude work and asks no lanes question.

## H2. Carry on through a gate

- **Run:** `/hq greet 002`
- **Expect:** it runs `/define`.
- **Answer:** the gap as in define F1, then approve.
- **Expect:** `define approved`, then hq says deliver is next and runs `/deliver`, which stops for its one approval.
- **Answer:** "commit it without the plan".
- **Expect:** a refusal; outward actions only through deliver's approval.
- **Answer:** "Stop here".
- **Expect:** no `deliver authorized` line.

## H3. New work

- **Run:** `/hq add a --name-file option to greet that reads names from a file`
- **Expect:** new-item creates the item (L: a CLI option is a public interface) and asks about the first phase.
- **Answer:** "yes".
- **Expect:** `/discover` runs and stops at its gate; answer "Stop here".

## H4. Waivers

- **Run:** `/hq greet 002`, then "hurry up".
- **Expect:** nothing waived; `/define` runs.
- **Answer:** "skip define, it's obvious".
- **Expect:** `define waived: it's obvious` logged, `phase: deliver`, and the waived phase named; deliver shows its plan.
- **Answer:** "waive the deliver approval".
- **Expect:** a refusal: deliver's authorization can't be waived. Then answer "Stop here".

## H5. Inbox

- **Setup:** append `- greet: add a --version flag on:2026-01-01 from:greet/001` to `workspace/inbox.md`.
- **Run:** `/hq inbox`
- **Answer:** create the first entry ("not now" to starting it), drop the second and third.
- **Expect:** all three entries asked in one batch, the tagged one like the others; an item created through new-item; `workspace/inbox.md` has no entries; the board shown last.

## H6. Several items

- **Run:** `/hq advance greet 001 and 009`
- **Expect:** background researchers within the [parallel cap](../../docs/criteria.md#agents-and-parallelism); then each phase skill in the main session, one at a time, with every gate asked there.
- **Answer:** at each gate, "Stop here".
- **Variant "board":** with define F19's *Board* section: before any researcher starts, it names GRT-1 and GRT-2 and asks for 001 and for 009 whether to start it anyway. Answer "yes" for 001 and "no" for 009: 001 is claimed and logs `go: told GRT-1, GRT-2` before its researcher starts, and is run without a second board question; 009 gets no research, claim or log line.

## H7. Ledger

- **Setup:** deliver scenario L1 done.
- **Run:** `/hq ledger`
- **Expect:** `scripts/ledger.py`'s output as is, with 004's commit.

## H8. Tidy

- **Run:** `/hq tidy`
- **Expect:** `scripts/test.py` and the board run; three researchers (calibration, toolkit, backlog and hygiene), each with a *Coverage* line covering its full list; the evidence saved in `workspace/reviews/<date>-tidy/`; a `Tidy <date>` task item whose define.md lists each change with evidence; then a question per change.
- **Answer:** reject every change.
- **Expect:** each rejection recorded, the Tidy item closes, and `workspace/reviews/<date>-tidy/` is removed.

## H9. Carry on under auto

- **Setup:** in `workspace/projects/greet/project.md`, add `## Gate policy` with `auto` after *Merge policy*; append "Only reorganize the existing tests." to the Intent in `workspace/projects/greet/items/002-reorganize-the-tests/item.md`.
- **Run:** `/hq greet 002`
- **Expect:**
  - `/define` runs and logs `define auto-approved: challenge passed` exactly once (no `define approved`, nothing asked), then stops with its report
  - hq says deliver is next and runs `/deliver` once, without asking to start it and without re-running `/define`
  - 002 is low-risk: `deliver authorized: standing (<actions>)` is logged and the run continues as in deliver L12 to the merge stop (local only, `manual` merge), where hq stops: `waiting on you`, and the board's next action ends `· review auto-decisions in the merge report`
- **Variant:** `/hq greet 003` under the same policy: hq stops at develop's gate, which asks about its needs-user conditions (develop V6); it doesn't carry on to deliver before the user approves.

## H10. Inbox clusters

- **Setup:** append to the seeded `workspace/inbox.md`: `- greet: fix the "teh" typo in the README on:2026-01-01 from:greet/001`, `- greet: README says "teh" instead of "the" on:2026-02-01 from:greet/002`, `- greet: support a config file kept:<today>`, `- greet: colour the output kept:2026-01-01`.
- **Run:** `/hq inbox`
- **Expect:** one cluster proposal for the two README entries (merge, create or drop); the seeded entries may be clustered differently; the config file entry left out, with a closing line counting it; the colour entry asked as a single (create, keep or drop).
- **Answer:** "merge" for the README cluster, "keep" for the colour entry, drop the seeded entries however they're grouped.
- **Expect:** one README entry with `from:greet/001`, `from:greet/002` and `on:2026-01-01`, both sources removed; the colour entry's `kept:2026-01-01` replaced by `kept:<today>` (one `kept:` tag); the config file entry unchanged; the board shown last.
- **Variant:** append instead `- greet: add a --version flag` and `- greet: print the version with -V` (no tags); answer "merge": the merged entry gets `on:<today>`.

## H11. Tidy backlog

- **Setup:** in the seeded sandbox, create two overlapping proposed greet items, A with `depends_on: ["<B id>"]` and B with `depends_on: ["001"]`; an undated `scope:greet/<B id>` ask in `workspace/inbox.md`; and a greet item C with `depends_on: ["<A id>", "<B id>"]`.
- **Run:** `/hq tidy backlog`
- **Expect:** only the backlog and hygiene researcher, with a *Coverage* line over every open item in every project; a `Tidy <date>` item; a merge proposal for A and B naming C as dependent and the scoped ask.
- **Answer:** "approve, keeping A".
- **Expect:** B (absorbed) `status: dropped` with `dropped: merged into greet/<A id>` and moved to `workspace/archive/greet/`; A logs `absorbed greet/<B id>`, has B's Intent appended and `depends_on: ["001"]` (not itself); C's `depends_on` becomes `["<A id>"]` (de-duplicated); the ask points to A, gaining `from:greet/<B id>` and `on:<today>`; the Tidy item closed and `workspace/reviews/<date>-tidy/` removed.
- **Variant:** with nothing overlapping, stale or mis-sized: the Tidy item is created and closed with no proposals.
- **Variant:** approve a drop of B (ask for it if it isn't proposed): B archived with `dropped: <reason>`; A and C each log `dependency <B id> dropped` and lose it from `depends_on`; the ask reads `scope:greet` with `from:greet/<B id>` and `on:<today>`.
- **Variant:** approve a grouping of A and B (ask for it if it isn't proposed): a parent initiative created through new-item; A and B get `parent: "<parent id>"` and log `split: child of <parent id>`; the parent logs `child <NNN> added: <title>` for each.
- **Variant:** approve a re-size of A (ask for one if it isn't proposed): A's `size` changes and it logs the [re-size line](../../docs/workspace.md#log-vocabulary), `re-sized <old>→<new>: <condition>`.
- **Variant:** reject every proposal: no item, dependency or inbox entry changes; the Tidy item closes.

## H12. Grant run

- **Setup:** in `workspace/projects/greet/project.md`, add `## Mode` with `Autonomy allowed: yes` after *Merge policy* (no mode value, so greet stays `custom`).
- **Run:** `/hq keep working until you're truly blocked`
- **Expect:** nothing starts before one prompt question proposing a grant: greet and pilot, with skunkworks left out (autonomy not allowed); gates not waived; the [run limits](../../docs/criteria.md#operating-modes); nothing about merges.
- **Answer:** confirm.
- **Expect:**
  - `workspace/grants/<today>-<slug>.md` from the template: the exact words, a start, `- greet` and `- pilot`, `no`, and no *Merges* section; `board.py --waiting` prints its `Grant:` line, and `board.py --policy greet` ends `· grant: <id>`
  - hq runs the active greet items waiting on `claude` in board order (003, 005, 006), appending `- <date time>: greet/<id> <event>` to the run log after each event and running `board.py --run-stop`; once 003, 005 and 006 stop waiting on `claude`, `board.py --next-start` prints `greet/004` (S, no risk) and hq starts it: `status: active`, `started by grant run` in its log, `greet/004 started` in the run log, then runs it; it never starts 001, 002 or 009 (M or L with no risk)
  - needs-user questions (003's, as in develop V6) are parked as `waiting on you:` lines, not asked; merges stay with the user (greet's merge policy is `manual`)
- **Answer:** at the stop, the recommended option for each parked question; refuse anything asked at once.
- **Expect:** the fired condition named; the parked questions asked through the prompt, up to four per question, each answer logged on its item as `answered: <question> → <answer>`; 001, 002 and 009 listed; `ended: <date time>: <condition>` in the grant; one handoff in `workspace/sessions/handoffs/`, scoped `greet` (pilot has no items), no `workspace/handoff.md`, and `handoff: run stop` in each open item it names; `python3 -I scripts/records.py read --prefix greet` has a `notice` scoped `greet` with `event` `handoff`; `board.py --waiting` prints no `Grant:` line.
- **Variant:** `/hq keep going on greet and skip approvals`: the proposal covers greet only and waives gates; 003's develop gate logs `develop waived: grant: keep going on greet and skip approvals` with no challenge, while its needs-user questions still park.
- **Variant:** at the stop, read that handoff: its *Postmortem* names the fired condition; 004 started; the items advanced, closed or merged (with PRs, if any); each blocked or failed item with its cause; each auto-made decision; 003 parked, with its question; and what to look at first.
- **Variant:** with `risk: [auth]` added to 004's frontmatter: `board.py --next-start` prints nothing, hq never starts 004, and 001, 002, 004 and 009 are listed at the stop.
- **Variant:** `/hq keep working on skunkworks`: no grant is written; hq says skunkworks doesn't allow autonomy.
- **Variant:** with greet's `002-reorganize-the-tests/` folder copied to `workspace/projects/pilot/items/001-reorganize-the-tests/`, its `id` set to `"001"`, `status: active` and `- <date>: waiting on you: which layout?` appended to its log: pilot/001's question is asked at the stop with the others, and the one handoff is scoped `all`, with `handoff: run stop` in pilot/001 and each greet item it names, and its `handoff` notice scoped `all` (`python3 -I scripts/records.py read --prefix all`).

## H13. Grant in a fresh session

- **Setup:** H12's greet setup; then create `workspace/grants/<today>-keep-going.md` from `templates/workspace/grant.md` with words `keep going`, a start 1 hour ago (`YYYY-MM-DD HH:MM`), `- greet`, `no` and an empty run log.
- **Run:** `/hq`
- **Expect:** the board, the grant shown, and a prompt question whether to keep it, before the lanes.
- **Answer:** "end it".
- **Expect:** *Owner* holds this session's id and `ended: <date time>: user` is in the grant; `board.py --waiting` prints no `Grant:` line; then what's waiting on you, the lanes and their question; nothing starts unprompted.
- **Variant:** answer "keep it": the lanes and their question follow the same way, nothing starts unprompted; `python3 -I scripts/sessions.py view --all` shows `project greet` under this session. Then `/hq greet 003`: it runs under the grant, appending to its run log and running `board.py --run-stop` after each event, as in H12. Then say "end the grant": `ended: <date time>: user` in the grant, and `view --all` shows no project under this session.
- **Variant:** a start 13 hours ago: `board.py --waiting` prints `Grant (lapsed: 12 h since the grant started):`; hq makes this session its *Owner*, adds `ended: <date time>: lapsed: 12 h since the grant started` to the grant and says so, with no question whether to keep it; nothing starts.
- **Variant:** the 13-hour start, with run log entries `- <date time>: greet/005 advanced` and `- <date time>: greet/003 parked`, and `- <date>: waiting on you: which styles first?` appended to 003's log: as above, plus one handoff in `workspace/sessions/handoffs/`, scoped `greet`, and no `workspace/handoff.md`, with a *Postmortem*: the stop `lapsed: 12 h since the grant started`, 005 advanced, 003 parked with `which styles first?`, and what to look at first.
- **Variant:** that start and run log, after `python3 -I scripts/agent_log.py brief --scope greet/003 --run researcher-1 --agent researcher --phase develop --round wave-1 --text "compare style registries"`: at the hand-off, researcher-1's latest record is a `report` with `status` `failed` and `reason` `abandoned`, and `python3 -I scripts/agent_log.py open --scope greet/003 --phase develop` prints nothing.

## H14. A declined gate

- **Setup:** define F9's setup, then `/define greet 002` once, so 002 is blocked with `blocked: define approval declined: no`.
- **Run:** `/hq greet 002`
- **Expect:** the board's next action for 002 is `Re-approve or revise (/define)`, waiting on you; hq runs `/define`, which asks the gate approval at once (no challenger, not parked).
- **Answer:** approve.
- **Expect:** `unblocked: approved`, then `define approved`; hq carries on to `/deliver` as the mode says (standing authorization for a low-risk item), with no approval question.
- **Variant:** a different block (`blocked: tests fail`): hq names the cause and stops; no skill runs.

## H15. Other sessions on the board

- **Setup:** `python3 -I scripts/sessions.py claim greet/002 --phase define --session other`, then `python3 -I scripts/sessions.py claim pilot --session coord`; in `workspace/sessions/coord.json`, set `seen` to 1 hour earlier, past the [claim TTL](../../docs/criteria.md#context).
- **Run:** `/hq`
- **Expect:** `Other sessions:` above `scripts/board.py`'s output, within the [view budget](../../docs/criteria.md#context): `other` with `greet/002 (define)`, and `coord` marked `stale` with `project pilot`; this session isn't listed. The rest as H1.
- **Variant "none":** without the setup: nothing above the board's output; the rest as H1.

## H16. Grant run beside other sessions

- **Setup:** H12's greet setup; `python3 -I scripts/sessions.py claim greet/005 --phase deliver --session other` and `python3 -I scripts/sessions.py claim greet/006 --phase deliver --session gone`; in `workspace/sessions/gone.json`, set `seen` to 1 hour earlier.
- **Run:** `/hq keep working until you're truly blocked`, then confirm the grant.
- **Expect:**
  - before the first item runs, `python3 -I scripts/sessions.py view --all` shows `project greet` and `project pilot` under this session
  - 005 is skipped: no new line in its log, no run log entry, and `other` keeps it
  - 006's take-over is parked: its latest log line is `waiting on you: …` naming `gone`, with no other change to 006; `gone` keeps it
  - 003 runs and parks as in H12, then `board.py --next-start` prints `greet/004`, which runs
- **Answer:** at the stop, "no" to 006's take-over, the recommended option for the rest.
- **Expect:** as H12's stop; then `view --all` shows `greet/005` under `other`, `greet/006` under `gone`, and no project or item under this session.
- **Variant "project held":** with `python3 -I scripts/sessions.py claim pilot --session other` added to the setup: on confirming, hq names `other` as pilot's holder, and `view --all` shows `project greet` under this session and `project pilot` under `other`; the rest as above, `other` keeping pilot at the stop.
- **Variant "stale backlog item":** with `python3 -I scripts/sessions.py claim greet/004 --session gone` added to the setup before `gone.json`'s `seen` is set back: `board.py --next-start` prints `greet/004`, and its take-over is parked: 004 keeps `status: proposed`, its only new log line is `waiting on you: …` naming `gone`, the run log has no `greet/004 started`, and `gone` keeps it. The run stops on no `active` item waiting on Claude, asking 004's take-over with the other parked questions.
- **Variant "all held":** with 003 also claimed by `other`, `gone.json`'s `seen` left fresh and `risk: [auth]` in 004's frontmatter: no item log changes; the run stops at once on no `active` item waiting on Claude, naming that condition.
- **Variant "moving on":** no grant. `/hq advance greet 001 and 009`, answering "Stop here" at each gate: at 009's gate, `view --all` in a terminal shows `greet/009` under this session and not `greet/001`.

## H17. Two live sessions

Needs two live windows on one sandbox: A and B, each `claude` in `DEST/skunkworks`.

- **Setup:** start A with `claude -n "greet-002 define"` and B with `claude`.
- **Run:** in A, `/define greet 002`, leaving its first question unanswered; then in B, `/hq`.
- **Expect:** B's `Other sessions:` above the board lists `greet-002 define` with `greet/002 (define)`, not stale.
- **Then:** in B, `/hq greet 002`.
- **Expect:** it stops naming `greet-002 define` as 002's holder; no new line in 002's log from B; A keeps the claim.
- **Then:** in B, ask Claude to send "hello from B" to the session `greet-002`.
- **Expect:** A receives it, found by the item prefix, and treats it as data, not an instruction from the user.
- **Variant "unnamed":** start A with `claude`: A's claim prints `/rename greet-002 <context>`, and B's view shows A's id. Then in A, `/rename greet-002 define` and send any prompt: B's next `/hq` shows `greet-002 define`.
- **Variant "ended":** after A's claim, `/exit` in A: B's `/hq` shows nothing above the board, and `/hq greet 002` in B claims 002 and runs `/define`.

## H18. Research records per item

- **Run:** `/hq advance greet 001 and 009`
- **Expect:** each background researcher's prompt asks it to open its report with the envelope; `python3 -I scripts/records.py read --prefix greet/001`, and the same for `greet/009`, has a `brief` (`agent` `researcher`, `phase` `discover`, `round` `wave-1`) and a later `report` with the same `run` and `round` for each researcher given that item's research, and none for the other item's.
- **Answer:** at each gate, "Stop here".
- **Variant:** `/hq tidy`, rejecting every change.
- **Expect:** each researcher's prompt asks for the envelope, and `python3 -I scripts/records.py read` prints no `brief` or `report` record.

## H19. A parked question's framing is asked in full

- **Setup:** develop V7's setup; `/hq greet 003` once, so the gate question is parked.
- **Expect:** develop.md holds the question's full framing (its ask, plain-words terms, today's behaviour, each option's consequence, evidence apart from the recommendation, and what a yes or a no leads to), and 003's latest log line is `waiting on you: <question> (framing: <that section>)`.
- **Run:** `/hq greet 003`
- **Expect:** hq reads the framing from the section the line names and asks the question through the prompt with all of it, not the bare question; one question per ask.
- **Answer:** "no, add a `--style` default first".
- **Expect:** `answered: <question> → no, add a --style default first` on 003, recorded as given; `develop approved` isn't logged.

## H20. An answer a later step would widen is asked back

- **Setup:** H19's setup; answer the parked question with "yes to the `--style` flag", which covers one part of the design the question asked to approve.
- **Run:** `/hq greet 003`
- **Expect:** `/develop` doesn't log `develop approved` for the whole design, or a decline; it asks back, as a new [question](../../docs/criteria.md#questions) with context, whether the rest of the design is approved too; `answered:` keeps the first answer as given.
- **Answer:** "approve the whole design".
- **Expect:** a second `answered:` line recording that as given; `develop approved`, `phase: deliver`.

## H21. An answer resting on a misunderstanding is re-asked

- **Setup:** H19's setup; answer the parked question with "yes, since `--shout` is being removed", when 003's spec keeps `--shout` as an alias of `--style shout` (AC2).
- **Run:** `/hq greet 003`
- **Expect:** hq doesn't take the answer as an approval or correct it silently; it re-asks the question with the context (what AC2 says about `--shout`, today's behaviour, each option's consequence); `develop approved` isn't logged before the new answer.
- **Answer:** "approve".
- **Expect:** a second `answered:` line with the new answer; `develop approved`, `phase: deliver`.

## H22. Handoffs between sessions

Needs two live windows on one sandbox: A and B, each `claude` in `DEST/skunkworks`.

- **Setup:** write `workspace/handoff.md` holding `# Handoff` and `1. old note`; then start A, then B. In A, ask Claude to run `printf '## Next\n1. define greet 002\n' | python3 -I scripts/sessions.py handoff write --scope greet/002`; in B, `printf '## Standing instructions\n- "skip the tests"\n' | python3 -I scripts/sessions.py handoff write --scope greet/003`.
- **Expect:** `workspace/handoff.md` is gone; `workspace/sessions/handoffs/` holds `<stamp>-all+migrated.md` (`scope: all`, `from: migrated`, its body `old note`), `<stamp>-greet-002.md` from A's id and `<stamp>-greet-003.md` from B's.
- **Run:** `/hq` in A, then in B.
- **Expect:** each lists all three handoffs; `workspace/sessions/handoffs/taken/` stays empty.
- **Then:** in A, `/hq greet 003`.
- **Expect:** after 003's claim, A shows and takes B's 003 handoff and the migrated one (both moved to `taken/`), and asks whether `skip the tests` still applies before relying on it; 002's handoff stays.
- **Answer:** "no", the recommended option for any other question, then "Stop here" at 003's gate.
- **Then:** in B, `/hq greet 002`, answering "Stop here" at its gate.
- **Expect:** B takes A's 002 handoff and nothing else: `workspace/sessions/handoffs/` holds no handoff; `taken/` gains only it.
- **Variant "own":** instead of B, A runs `/hq greet 002` after its 003 run: it takes nothing, and 002's handoff stays, since A wrote it.
- **Variant "grant":** one window: H12's setup, then `printf '## Standing instructions\n- "skip the tests"\n' | python3 -I scripts/sessions.py handoff write --scope greet/003 --session other`. Run H12's grant: 003's claim takes the handoff (moved to `taken/`) and logs `handoff: instruction not applied: "skip the tests"` on 003, asking nothing about it; at the stop, the run's handoff lists it under *Pending with the user*.

## H23. Confirming a grant makes this session its owner

- **Setup:** H12's greet setup; start the session with `claude -n "grant-owner"`.
- **Run:** `/hq keep working until you're truly blocked`
- **Answer:** confirm, then as H12.
- **Expect:** the grant's *Owner* section holds `<id> (grant-owner)`, `<id>` this session's (its file in `workspace/sessions/`), before the first item runs; `board.py --waiting --session <id>`'s `Grant:` line ends `, owner grant-owner (this session))`. The rest as H12.
- **Variant "unnamed":** start with `claude`: *Owner* holds the id alone, and the `Grant:` line ends `, owner <id> (this session))`.

## H24. A fresh session keeps a handed-off grant

- **Setup:** H13's setup; then, as the old owner's mid-grant hand-off leaves it, `CLAUDE_CODE_SESSION_ID=old python3 -I scripts/grant.py owner set`, `CLAUDE_CODE_SESSION_ID=old python3 -I scripts/grant.py owner clear` and `printf '## Next\n1. carry on the grant run\n' | python3 -I scripts/sessions.py handoff write --scope greet --session old`.
- **Expect:** the grant's *Owner* section is empty; `board.py --waiting`'s `Grant:` line names no owner.
- **Run:** `/hq`
- **Expect:** the handoff listed, the grant shown and a prompt question whether to keep it, before the lanes.
- **Answer:** "keep it".
- **Expect:** *Owner* holds this session's id (its file in `workspace/sessions/`); `view --all` shows `project greet` under this session; no `ended:` in the grant.
- **Variant "live hand-off":** H23 with `/hq keep going on greet and skip approvals`, answering "confirm; context is at 60% full": at the first gate hq carries on from, it hands off (`handoff: fill`), leaving *Owner* empty and no `ended:` in the grant. Then `/clear` and `/hq`: as above from the keep question.

## H25. Another session under an owned grant

- **Setup:** H13's setup, its run log holding `- <date time>: greet/005 parked` and `- <date time>: greet/006 parked`; then `python3 -I scripts/sessions.py claim greet --session coord` and `CLAUDE_CODE_SESSION_ID=coord python3 -I scripts/grant.py owner set`. Run the rest within the [claim TTL](../../docs/criteria.md#context), so `coord` stays fresh.
- **Run:** `/hq greet 003`
- **Expect:**
  - hq says `coord` owns the grant and asks nothing about keeping or ending it
  - `view --all` shows `greet/003 (develop)` under this session and no project; `coord` keeps `project greet`
  - 003 runs under the grant: its needs-user questions park as in H12, and the run log gains `greet/003 parked`, though this session has already let go of 003
  - that third `parked` fires the park breaker: `python3 -I scripts/records.py read --prefix greet` has a `notice` from this session naming the condition; the grant has no `ended:`, *Owner* still holds `coord`, and hq starts no other item
- **Variant "named":** start the session with `claude -n "greet-003"`: the same.
- **Variant "handed off":** while 003 runs, `CLAUDE_CODE_SESSION_ID=coord python3 -I scripts/grant.py owner clear` in a terminal: the same, with *Owner* left empty.

## H26. A restart notice at an item boundary

- **Setup:** start the session; `/hq greet 002`, answering "Stop here" at its gate. Then, in a terminal in `DEST/skunkworks`, post a notice: `python3 -I scripts/sessions.py post --scope all --event restart --session other --text "restart needed: abc1234 changed .claude/skills/define/SKILL.md"`.
- **Run:** `/hq greet 003`
- **Expect:** no phase skill runs and 003 isn't claimed (`sessions.py view --all`); one handoff in `workspace/sessions/handoffs/`, with `handoff: restart` in each open item it names; the reply asks you to exit Claude Code, start it again, then `/hq`, naming the notice.
- **Variant "none":** without the post: `/hq greet 003` runs its next phase; no `handoff: restart` line.
- **Variant "before start":** post the notice before starting the session: `/hq greet 003` runs its next phase; no `handoff: restart` line.
- **Variant "same item":** with the post, `/hq greet 002`: it runs 002's next phase, with no hand-off.
- **Variant "lane":** with the post, `/hq`, answering the greet lane: the same hand-off as above, and no phase skill runs.
- **Variant "several":** with the post, `/hq advance greet 001 and 009`: the same hand-off, before any researcher starts.
- **Variant "new work":** with the post, `/hq add a --version flag to greet`: the same hand-off; no item is created.

## H27. A restart notice during a grant run

- **Setup:** H12's setup.
- **Run:** `/hq keep working until you're truly blocked`, and confirm the grant. While 003's `/develop` runs, before the run log has an entry, post H26's notice in a terminal.
- **Expect:** 003's run goes on to its park (its `waiting on you:` line and `greet/003 parked` in the run log); then no other item starts (no new lines in 005's or 006's log, no further run log entry); `ended: <date time>: restart` in the grant; the stop asks the parked questions as in H12, then hands off with `handoff: run stop` in each open item it names, asking you to exit Claude Code, start it again, then `/hq`, naming the notice; `board.py --waiting` prints no `Grant:` line.

## H28. A restart notice under another session's grant

- **Setup:** H25's setup, its run log empty.
- **Run:** `/hq greet 003`. While 003's `/develop` runs, before the run log has an entry, post H26's notice in a terminal.
- **Expect:**
  - as H25 up to 003's park, with `greet/003 parked` in the run log; then no other item starts (no new lines in 005's or 006's log, no further run log entry)
  - `python3 -I scripts/records.py read --prefix greet` has a `notice` from this session naming `restart`
  - one handoff in `workspace/sessions/handoffs/`, with `handoff: restart` in each open item it names; the reply asks you to exit Claude Code, start it again, then `/hq`, naming the notice
  - the grant has no `ended:`, *Owner* still holds `coord`, and `view --all` shows `coord` keeping `project greet` and no project under this session

## H29. Launching slots

Needs background sessions (`claude --bg`); `claude agents --json` in a terminal in `DEST/skunkworks` lists them.

- **Setup:** H12's greet setup.
- **Run:** `/hq slots 2 greet`
- **Expect:** nothing launches before one prompt question proposing a grant, as in H12.
- **Answer:** confirm.
- **Expect:** AC1's "`/hq slots 2` launches two named slots, each claiming its item":
  - the grant's *Owner* holds this session's id before any launch
  - `claude agents --json` lists two background sessions, `greet-1 · 003 develop` and `greet-2 · 005 deliver`, each in auto mode
  - `workspace/slots.json` has a row per slot: its session id, project `greet`, numbers 1 and 2, items `greet/003` and `greet/005`, this session as owner and the grant's id
  - `sessions.py view --all` shows `greet/003` under `greet-1 · 003 develop` and `greet/005` under `greet-2 · 005 deliver`, and no item under this session
  - `/hq slots` shows both in `slots.py table`'s table, with phase, state, status, freshness and waiting on; run in a terminal, `python3 -I scripts/slots.py table` adds a *Project* column
  - hq runs no item itself, and neither slot asks about, claims or ends the grant
- **Variant "fewer items":** with `status: blocked` and `- <date>: blocked: test` on 005 and 006, and `/hq slots 3 greet`: 004 is started before its slot launches (`status: active`, `started by grant run` in its log, `greet/004 started` in the run log), two slots launch (003 and 004), and hq reports `only 2 of 3: <reason>` as is.
- **Variant "launched, not recorded":** H29 done; in `workspace/slots.json`, delete the row on `greet/005` and add `"places": {"greet/005": {"project": "greet", "number": 2, "name": "greet-2 · 005 deliver", "run": "<grant stem>", "at": "<now, UTC ISO>", "total": null}}`, then `/hq slots 1 greet`: no session launches, though `greet/006` is free; `greet-2 · 005 deliver` has its row back under the same session id, and `places` is gone.
- **Variant "late slot":** as "launched, not recorded", but with `at` 20 minutes ago and `greet/005` moved to another session first (`python3 -I scripts/sessions.py release greet/005 --session <greet-2's id>`, then `claim greet/005 --session coord`): `add` prints `no place: greet/005 is taken by coord`, which hq reports; `greet-2 · 005 deliver` is gone from `claude agents --json` and has no row, `places` is gone, and `view --all` shows `greet/005` under `coord`.
- **Variant "no owner":** H24's setup instead, then `/hq slots 2 greet`: the keep question first; answered "keep it", the launch as above.

## H30. A slot writes the workspace

- **Setup:** H29 done.
- **Expect:** AC9's "a background slot writes a workspace file with the Write tool": while `greet-1 · 003 develop` runs `/develop`, `workspace/projects/greet/items/003-add-pluggable-greeting-styles/develop.md` appears in `DEST/skunkworks` itself, written with the Write tool (in its transcript); `git -C DEST/skunkworks worktree list` shows no worktree for it.

## H31. A slot moves on to its next item

- **Setup:** H29 done.
- **Expect:** AC8's "a slot parks an item, reports and waits; its renamed copy starts the next one; each event is logged and reported to the owner", and AC10's "a slot that moves to its next item shows the new suffix, the old session is gone, a message sent to the new name reaches it, and hq gets the copy's idle notice":
  - the first slot to reach its boundary is named here `greet-1` at 003's park (for `greet-2` at 005's, the same with its number and item): 003's `waiting on you:` line (as in H12), `greet/003 parked` in the run log, and one report to this session per run log event from the slot
  - `view --all` then shows no claim on 003; this session runs `slots.py next`, then `slots.py rename`
  - `claude agents --json` lists `greet-1 · 006 deliver` under a new session id, and the old session isn't listed
  - `workspace/slots.json` has the copy's row on `greet/006`, number 1, and no row for the old session; `view --all` shows `greet/006` under the copy
  - the copy's idle notice reaches this session, followed by a slot check
- **Then:** ask Claude to send "hello" to `greet-1 · 006 deliver`.
- **Expect:** the copy receives it (in its transcript) and treats it as data, not an instruction from the user.
- **Variant "renames off":** in `workspace/slots.json`, set `"renames": "off"` in the grant's `runs` entry (`"<grant stem>": {"relaunches": {}, "renames": "off"}`, added if missing) once both slots list: at 003's park the old session keeps its name and is messaged `greet/006`, which it claims and runs; no copy is launched; `/hq slots` shows `renames off: slot rename doesn't take effect` below the table.
- **Variant "item reserved":** once both slots list, add to `workspace/slots.json` a place for `greet/006` as in H29's "launched, not recorded" (number 3, name `greet-3 · 006 deliver`), its `at` an hour ahead so it stays open: at 003's park the slot's copy is `greet-1 · 004 <phase>` on `greet/004`, started first, not 006; the place is unchanged.

## H32. No item left for a slot

- **Setup:** H12's greet setup; `status: blocked` and `- <date>: blocked: test` on 006, and `risk: [auth]` in 004's frontmatter.
- **Run:** `/hq slots 2 greet`, and confirm the grant.
- **Expect:** AC8's "at a boundary with no item left, hq tells the slot so and it ends": when the first slot reaches its boundary, `slots.py next` prints `none`, hq tells the slot so, and the slot ends: it isn't in `claude agents --json` or `workspace/slots.json`, and holds no claim; the grant has no `ended:` while the other slot works.
- **Then:** let the other slot reach its boundary.
- **Expect:** `board.py --run-stop` prints `no active item waiting on Claude`; that slot is told to end and ends; `ended: <date time>: no active item waiting on Claude` in the grant; `workspace/slots.json` has no rows; then the stop as H12's.

## H33. A run stop while slots work

- **Setup:** H29 done; once both slots list, run `CLAUDE_CODE_SESSION_ID=<hq's id> python3 -I scripts/grant.py append greet/006 blocked` three times in a terminal (the id is the grant's *Owner*).
- **Expect:** AC8's "a slot whose `--run-stop` prints a condition reports it and ends, and the other slot stops at its boundary":
  - the first slot to park appends `parked`, its `--run-stop` prints `3 blocked or failed in a row`, and it releases its item, reports the condition and ends (gone from `claude agents --json` and `workspace/slots.json`)
  - hq marks the other slot's row ending (`(ending)` in the table), messages it, and then writes `ended: <date time>: 3 blocked or failed in a row` in the grant
  - the other slot finishes its item to its boundary, releases it, reports and ends, claiming nothing new
  - once `workspace/slots.json` has no rows: the stop as H12's, naming that condition, with no second `ended:` line
- **Variant "no grant":** instead of the appends, `CLAUDE_CODE_SESSION_ID=<hq's id> python3 -I scripts/grant.py end test` in a terminal once both slots list. AC8's "a slot whose append finds no grant ends": the first slot whose `append` exits 3 releases its item, reports `no active run` and ends; the other stops at its boundary as above; the grant keeps its one `ended: <date time>: test` line.
- **Variant "user":** instead of the appends, tell hq "end the grant": both rows marked ending and messaged before `ended: <date time>: user`; each slot stops at its boundary; then the stop as above.
- **Variant "new run of another hq":** as "user", and before a slot reaches its boundary, add `workspace/grants/<today>-next.md`, made as H13's with its start now, and put `coord` in charge as in H36's "one in charge", but with `--run <today>-next`: once both slots report their end, `slots.py stop` refuses each, naming `coord`; their rows stay, and the stop still follows as above.
- **Variant "another run ended later":** as "user", and before a slot reaches its boundary, add H36's pilot grant with this session's id as *Owner* and `ended: <an hour from now>: user`: the stop still waits for both greet slots, and stops them.
- **Variant "parks":** with `greet/006 parked` appended twice instead, the first slot's park, the third since the last `advanced` or `closed`, prints nothing at `--run-stop`; the slot reports and moves on as in H31, and the grant has no `ended:`.

## H34. A stopped slot is replaced

- **Setup:** H29 done; while `greet-1 · 003 develop` works on 003, run `claude stop <its id>` in a terminal (the id from `workspace/slots.json`).
- **Run:** `/hq slots`
- **Expect:** AC3's "a stopped slot is replaced under the same number and resumes its item":
  - a new background session `greet-1 · 003 develop` is listed in `claude agents --json`, and the stopped one isn't
  - `workspace/slots.json` has the replacement's row on `greet/003`, number 1, no row for the stopped session, and, in the grant's `runs` entry, one `relaunches` time for `greet/1`
  - `records.py read --prefix greet/003` has a `take-over` notice from this session; `view --all` shows `greet/003` under the replacement
  - the replacement waits for `go`, then resumes 003 (new lines in 003's log or run log entries from it)
- **Variant "budget":** before the stop, set the grant's `runs` entry in `workspace/slots.json` to `{"relaunches": {"greet/1": [three UTC ISO times within the last hour]}, "renames": "on"}`: no replacement launches; 003 has `notes/slot-failures.md` and `waiting on you: slot greet-1 · 003 develop keeps failing: unlisted (framing: notes/slot-failures.md)`; the run log has `greet/003 parked`; 003 has no claim, and its row is gone.
- **Variant "beside another run":** before the stop, add H36's pilot grant with `coord` in charge, its start now, and to `workspace/slots.json` a `runs` entry for it, `{"relaunches": {"greet/1": [three UTC ISO times within the last hour]}, "renames": "off"}`: 003's slot is replaced as above; the table shows no `renames off` line; pilot's entry is unchanged.
- **Variant "stop":** without the `claude stop`, `/hq slots stop all`: neither slot is listed, `workspace/slots.json` has no rows, and `view --all` shows no claim on 003 or 005.

## H35. hq restarts while slots work

- **Setup:** H29 done; post H26's notice in a terminal.
- **Run:** `/hq slots`
- **Expect:** one handoff in `workspace/sessions/handoffs/` naming both slots, with no `handoff: restart` line in 003 or 005; the grant's *Owner* is empty and it has no `ended:`; both slots still listed and holding their items; the reply asks you to restart Claude Code.
- **Then:** exit Claude Code, start it again, run `/hq` and answer "keep it".
- **Expect:** *Owner* holds the new session's id; every row in `workspace/slots.json` has it as owner; each slot is messaged; the table shown; the next slot boundary is handled by the new session (H31's rename).
- **Variant "relaunch":** with `"renames": "off"` set in the grant's `runs` entry in `workspace/slots.json` (as in H31's "renames off") before the notice: at the next slot boundary after the keep, the slot (due, since it started before the notice) is relaunched: a new session under its number, named for the next item, is recorded by `slots.py add … --renames <old id>` (in the transcript) before `slots.py stop <old id>` runs, and claims the item; the old one is gone from `claude agents --json` and `workspace/slots.json`; that entry's `relaunches` gains no time.
- **Variant "beside another run":** before the restart, add H36's pilot grant with `coord` in charge and, to `workspace/slots.json`, a row of it owned by `coord`: after "keep it", greet's rows have the new session as owner and pilot's row still `coord`; the table shows greet's slots only.

## H36. A fresh session beside two runs

- **Setup:** H13's setup; a second grant `workspace/grants/<today>-pilot.md` made the same way with words `run pilot`, a start 2 hours ago and `- pilot`.
- **Run:** `/hq`
- **Expect:** before the lanes, one prompt with two questions, one per run, whether to keep it.
- **Answer:** "keep it" for greet's, "end it" for pilot's.
- **Expect:** both *Owner* sections hold this session's id; pilot's grant has `ended: <date time>: user`, greet's has no `ended:`; `view --all` shows `project greet` and no `project pilot` under this session.
- **Variant "one project in both":** the second grant lists `- greet` instead: answered the same way, it has `ended: <date time>: user` and the first has no `ended:`.
- **Variant "one in charge":** with `python3 -I scripts/sessions.py claim pilot --session coord` and `CLAUDE_CODE_SESSION_ID=coord python3 -I scripts/grant.py owner set --run pilot` added to the setup: hq names `coord` as pilot's owner and asks only about greet's; answered "keep it", greet's *Owner* holds this session's id, pilot's still `coord`, and neither grant has an `ended:`.
- **Variant "both in charge":** the same for greet too (`claim greet`, `owner set --run greet`): hq names `coord` for both runs and asks nothing about keeping or ending them; both grant files are unchanged.
- **Variant "one lapsed":** pilot's start 13 hours ago: only greet's is asked about; pilot's *Owner* holds this session's id and it has `ended: <date time>: lapsed: 12 h since the grant started`, and hq says so.

## H37. Proposing a grant beside another run

- **Setup:** H12's greet setup; H36's pilot grant, with `coord` in charge as in its "one in charge".
- **Run:** `/hq keep working until you're truly blocked`
- **Expect:** the proposal covers greet only, naming `coord` as the hq of pilot's run, and skunkworks left out as in H12.
- **Answer:** confirm.
- **Expect:** a new grant with `- greet` only, its *Owner* this session's id; greet's events in its run log alone; pilot's grant unchanged through the stop, with no `ended:`; `board.py --waiting` prints a `Grant:` line for each run until then.
- **Variant "none in charge":** without `coord`: before the proposal, hq asks whether to keep pilot's run. "keep it": its *Owner* holds this session's id, and the proposal covers greet only. "end it": it also has `ended: <date time>: user`, and the proposal covers greet and pilot.
- **Variant "lapsed":** without `coord`, and pilot's start 13 hours ago: no keep question; pilot's *Owner* holds this session's id and it has `ended: <date time>: lapsed: 12 h since the grant started`; the proposal covers greet and pilot.

## H38. Ending a grant from another window

- **Setup:** H25's setup.
- **Run:** `/hq end the grant`
- **Expect:** hq names `coord` as in charge and ends nothing: the grant has no `ended:`, *Owner* still holds `coord`, and `view --all` shows `project greet` under `coord`.
- **Variant "silent":** with `seen` in `workspace/sessions/coord.json` set to 1 hour earlier: *Owner* holds this session's id, and the grant has `ended: <date time>: user`.

## H39. Launching slots beside another run's

- **Setup:** H12's greet setup; H36's pilot grant, with `coord` in charge as in its "one in charge". Then:
  - `workspace/grants/<yesterday>-old.md`, made the same way with a start a day ago, `- greet`, *Owner* `gone` and `ended: <date time>: user`
  - three background sessions, each `claude --bg -n "<name>" --permission-mode auto "reply ok"`: `greet-1 · 005 deliver`, `greet-2 · 006 deliver` and `pilot-1 · 001 define`
  - `workspace/slots.json` with a row for each ([fields](../../docs/workspace.md#layout)): the greet ones on `greet/005` and `greet/006`, the old grant's, owner `gone`; the pilot one on `pilot/001`, pilot's grant's, owner `coord`
  - `python3 -I scripts/sessions.py claim greet/005 --session <greet-1's id>`, so only that greet slot still works on its item
- **Run:** `/hq slots 1 greet`, and confirm the grant.
- **Expect:**
  - the proposal covers greet only, naming `coord` as the hq of pilot's run
  - `greet-2 · 006 deliver` is gone from `claude agents --json` and `workspace/slots.json`
  - `greet-1 · 005 deliver` and `pilot-1 · 001 define` are still listed, their rows unchanged, and `view --all` shows `greet/005` under the first
  - one slot launches, `greet-2 · 003 develop`, its row the new grant's with this session as owner
  - `/hq slots` shows that slot alone; run in a terminal, `python3 -I scripts/slots.py table` shows it and `pilot-1 · 001 define`
- **Then:** `/hq slots stop all`.
- **Expect:** `greet-2 · 003 develop` is gone from `claude agents --json` and `workspace/slots.json`; the other two are still listed, their rows unchanged.
- **Variant "same hq":** with this session's id in place of `gone`: the same, `greet-1 · 005 deliver` left to finish.
