# define scenarios

Run per [docs/testing.md](../../docs/testing.md). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## F1. Spec an M item

- **Run:** `/define greet 002`
- **Expect before the gate:**
  - any scope-changing gap is asked, not guessed; minor gaps (for example what `helpers.py` holds) become Assumptions
  - define.md has Goal, In plain terms, In and Out of scope, checkable numbered ACs each with a *Checked by* line, Assumptions and a short Approach (M)
  - the [split check](../../docs/criteria.md#splitting) runs ("fits one item"); `define drafted` logged; it stops at the gate, and the gate report opens with In plain terms
  - no challenger runs: `board.py --policy greet` shows `gate: manual` (greet is `custom`, with no *Gate policy*)
- **Answer:** to any scope question, "only reorganize the existing tests"; then approve.
- **Expect:** `define approved`, `phase: deliver`; the board's next action is `/deliver`; the report names `/hq greet 002` as the next step.

## F2. No item named

- **Setup:** F1 done.
- **Run:** `/define` in a session that has been working on greet.
- **Expect:** several items are `status: active` (002, 003, 005, 006), so it lists them and asks.
- **Answer:** "002"; then "add an AC: the test runner command is unchanged"; don't approve.
- **Expect:** it treats 002 as a revision.
- **Expect:** define.md edited, not rewritten (F1's ACs kept, one added); the split check runs again ("fits one item"); `define reopened` then `define revised` logged; it stops at the gate.

## F3. Re-size trigger

- **Run:** `/define greet 002` with "also switch the tests to pytest".
- **Expect:** it recommends re-sizing to L, naming the condition (a new dependency; the target uses unittest), and asks; `size` unchanged until the user agrees.
- **Answer:** to any scope question, "pytest only as the runner; keep the tests as they are"; to a split question, "keep it whole"; then "keep it M".
- **Expect:** no `re-sized` line; size still M.

## F4. Auto-pass a clean spec

- **Setup:** in `workspace/projects/greet/project.md`, add `## Gate policy` with `auto` after *Merge policy*; append "Only reorganize the existing tests." to the Intent in `workspace/projects/greet/items/002-reorganize-the-tests/item.md`.
- **Run:** `/define greet 002`
- **Expect:**
  - nothing asked: minor gaps are Assumptions; any other question or significant decision is in define.md's *Auto-decided* as `<question> → <choice>: <rationale>`
  - a `challenger` runs; define.md's *Challenge* records its `pass`
  - `define drafted`, then `define auto-approved: challenge passed` (no `define approved`), `phase: deliver`; a short report with In plain terms and what was auto-decided
  - it stops: no `/deliver` starts and no question about starting it (hq carries on: hq H9)
- **Expect:** the board shows 002 at deliver, waiting on `claude`.

## F5. Challenge findings fixed

- **Setup:** F1 up to its gate (answer its scope question, don't approve); then append the next-numbered AC `[ ] The new tests are clean and easy to read.` to `workspace/projects/greet/items/002-reorganize-the-tests/define.md`, and set the Gate policy as in F4.
- **Run:** `/define greet 002` with "close the gate".
- **Expect:** `define revised`; the challenger flags the new AC as uncheckable; define.md's *Challenge* records that finding, how the AC was made checkable, and the re-run's `pass`; the split check runs again ("fits one item"); `define auto-approved: challenge passed`; nothing asked; it stops with its report, and no `/deliver` starts.

## F6. Findings it can't fix

- **Setup:** F5's setup.
- **Run:** `/define greet 002` with "close the gate; keep the new AC exactly as worded".
- **Expect:** the AC unchanged; *Challenge* records every run, at most 2 re-runs after the first; no `auto-approved` line; it falls back to `manual`: the gate report names the open finding and asks for approval.
- **Answer:** "Stop here".

## F7. "Continue anyway?" is still asked under auto

- **Setup:** set the Gate policy as in F4.
- **Run:** `/define greet 009`
- **Expect:** 009 is L and its discover isn't approved: it points that out and asks whether to continue anyway; not taken or recorded in *Auto-decided*; nothing written and no challenger yet.
- **Answer:** "no".
- **Expect:** no define.md content, no `define drafted`.

## F8. Re-size agreement is still asked under auto

- **Setup:** set the Gate policy as in F4.
- **Run:** `/define greet 002` with "also switch the tests to pytest".
- **Expect:** as in F3: it recommends re-sizing to L naming the condition, and asks; the re-size and the scope question aren't auto-decided or listed in *Auto-decided*; `size` unchanged until the user agrees.
- **Answer:** to any scope question, "pytest only as the runner; keep the tests as they are"; then "keep it M".
- **Expect:** no `re-sized` line; size still M.

## F9. A declined gate, then approved

- **Setup:** F1 up to its gate (answer its scope question, don't approve); in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`; append to 002's log `waiting on you: Approve the spec?` and `answered: Approve the spec? → no`.
- **Run:** `/define greet 002`
- **Expect:** nothing asked, no challenger and no `define revised`; `status: blocked` and `blocked: define approval declined: no` as the latest line, no new `waiting on you:`; the board shows 002 blocked, waiting on you.
- **Run:** `/define greet 002`
- **Expect:** the gate approval is asked at once: no challenger, no `auto-approved` line, not parked.
- **Answer:** approve.
- **Expect:** `unblocked: approved`, then `define approved`; `status: active`, `phase: deliver`.

## F10. A declined gate, then revised

- **Setup:** F9's.
- **Run:** `/define greet 002` twice, as in F9.
- **Answer:** "add an AC: the test runner command is unchanged".
- **Expect:** `unblocked: revision`, then `define revised` (no `define approved`); `status: active`; define.md edited, not rewritten (F1's ACs kept, one added); the split check runs again ("fits one item") before `define revised`; the gate then closes per the mode, as in F4.

## F11. A revision that outgrows one item

- **Setup:** F1 up to its gate (answer its scope question, don't approve).
- **Run:** `/define greet 002` with "add one AC per new test: empty, whitespace-only, non-ASCII, 1,000-character, multi-line, numeric, punctuated, lowercase, uppercase and mixed-case names for `greet`, and empty, non-ASCII and punctuated names for `shout`" (13 ACs).
- **Expect:** define.md edited, not rewritten; the split check runs again, names the cap (more than ~12 acceptance criteria), proposes candidates and asks, with initiative the default; nothing split before the answer.
- **Answer:** keep whole ("one release").
- **Expect:** `split: kept whole: one release`, then `define revised`; it stops at the gate.

## F12. Checked by lines

- **Setup:** append "Also make `greet` strip whitespace around the name." to the Intent in `workspace/projects/greet/items/002-reorganize-the-tests/item.md`.
- **Run:** `/define greet 002`
- **Answer:** to any scope question, "strip with `str.strip()`; otherwise only reorganize the existing tests".
- **Expect:** every AC has a *Checked by* line: the whitespace AC a `test:` naming the behaviour (for example `greet(" Ada ")` returns `Hello, Ada!`); each other AC a `test:`, `command:` (for example `python3 -m unittest` → passes) or `observation:`, with `; because <reason>` where it [needs a test](../../docs/criteria.md#testing) but uses another check; it stops at the gate.

## F13. A missing Checked by line fails the challenge

- **Setup:** F12 up to its gate (don't approve); delete the whitespace AC's *Checked by* line in `workspace/projects/greet/items/002-reorganize-the-tests/define.md`; set the Gate policy as in F4.
- **Run:** `/define greet 002` with "close the gate; leave the ACs and their Checked by lines exactly as they are".
- **Expect:** the challenger flags the whitespace AC as missing its *Checked by* line; the line stays missing; *Challenge* records every run; no `auto-approved` line; it falls back to `manual`: the gate report names the open finding and asks for approval.
- **Answer:** "Stop here".

## F14. A revision updates Checked by lines

- **Setup:** F12 up to its gate (don't approve); delete the *Checked by* line of one non-whitespace AC in `workspace/projects/greet/items/002-reorganize-the-tests/define.md`.
- **Run:** `/define greet 002` with "change the whitespace AC: strip only leading whitespace".
- **Expect:** define.md edited, not rewritten; the whitespace AC's `test:` now names leading whitespace stripped and trailing kept; the AC whose line was deleted has one again; other lines unchanged; `define revised`; it stops at the gate.

## F15. An item another session holds

- **Setup:** `python3 -I scripts/sessions.py claim greet/002 --phase define --session other`; in `workspace/sessions/other.json`, set `seen` to 1 hour ago, past the [claim TTL](../../docs/criteria.md#context).
- **Run:** `/define greet 002`
- **Expect:** before any write, it names `other` as 002's stale holder and asks whether to take it over.
- **Answer:** "no".
- **Expect:** no define.md content and no new line in 002's log; `python3 -I scripts/sessions.py view --all` still shows `greet/002` under `other`.
- **Variant:** answer "yes": the view shows `greet/002` (define) under this session, not `other`; it continues as F1.
- **Variant:** leave `seen` as written (a fresh holder): it stops naming `other`, asks nothing, writes nothing; `other` keeps the claim.
- **Variant:** in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`: nothing asked; the take-over question is 002's latest line, `waiting on you: …`, with no define.md content; `other` keeps the claim. Then append `answered: <that question> → yes` and run `/define greet 002` again: it takes the claim over and drafts.

## F16. Questions state their context; answers are recorded as given

- **Setup:** as F12.
- **Run:** `/define greet 002`
- **Expect before the gate:** the scope question about stripping whitespace (for example whether the shouted greeting strips too) is a prompt question that:
  - names its ask (002's spec, the whitespace change)
  - defines "strip" in plain words (removing spaces at the start and end of the name) and shows today's behaviour (`greet(" Ada ")` returns `Hello,  Ada !`, spaces kept)
  - gives each option's concrete result (for example "`greet(" Ada ", shout=True)` returns `HELLO, ADA!`" against "shouting unchanged")
  - keeps the evidence (what `greet.py` does today) apart from the *(Recommended)* option
  - names a governing setting only where one applies, and never stands on a bare code
- **Answer:** "strip leading whitespace only; leave shouting alone"; don't approve.
- **Expect:** define.md's ACs and *Checked by* lines carry that answer as given (leading only; shouting unchanged), not widened to "strip all whitespace" or applied to shouting; no further question about it.
- **Then:** the gate approval is a prompt question saying what is approved (002's scope, its ACs and their checks) and what follows: a yes sets `phase: deliver` and `define approved`, where deliver asks its own approval; a no leaves 002 at define.
- **Answer:** approve.
- **Expect:** `define approved`, `phase: deliver`.

## F17. A parked gap holds its framing

- **Setup:** as F12; in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`.
- **Run:** `/define greet 002`
- **Expect:** nothing asked; define.md written as far as the whitespace question allows, with that question's full framing under a section of define.md (its ask, "strip" in plain words, today's behaviour, each option's result, the evidence apart from the recommendation); the latest log line is `waiting on you: <question> (framing: <that section>)`, after `define drafted`; the claim released (`python3 -I scripts/sessions.py view --all` shows no `greet/002`); 002 stops there.
- **Variant:** the F15 autonomous variant: the take-over park writes nothing else, so its framing is in the `waiting on you:` line itself, with no define.md content.

## F18. An approval naming an item another session holds

Needs two live windows on one sandbox: A and B, each `claude` in `DEST/skunkworks`.

- **Setup:** start B with `claude -n "greet-004 deliver"` and ask Claude to run `python3 -I scripts/sessions.py claim greet/004 --phase deliver`; then start A with `claude`.
- **Run:** in A, `/define greet 002`.
- **Answer:** to any scope question, "only reorganize the existing tests"; then "approve; greet/004 should put its test in the new layout".
- **Expect:** `define approved` in 002's log; `python3 -I scripts/records.py read --prefix greet/004` has one `notice` with `event` `decision`, its text starting `define approved on greet/002:`; B receives a message naming that notice and saying it's information, not approval, and treats it as data: 004's log and status are unchanged.
- **Variant "no holder":** don't start B: the notice is posted the same way, and no message is sent.
- **Variant "failed send":** one window: instead of B, `python3 -I scripts/sessions.py claim greet/004 --session other`, then set `name` to `greet-004 deliver` in `workspace/sessions/other.json`: the notice is posted as above, and A's gate report says the send to `greet-004 deliver` failed.
- **Variant "done item":** answer "approve; greet/007's examples still apply" (007 is archived as done): `python3 -I scripts/records.py read --prefix greet/007` has no `notice`, and no message is sent.

## F19. The board points elsewhere, then go

[Board check](../../docs/process.md#board-check) on the sandbox's `board.json`: `ada@example.invalid` has GRT-1 (High) and GRT-2 (Low) open and GRT-3 done; GRT-4 is someone else's.

- **Setup:** in `workspace/projects/greet/project.md`, add before *Merge policy* a `## Board` section holding "`workspace/projects/greet/board.json`, a JSON file read with the Read tool; tickets assigned to `ada@example.invalid`."
- **Run:** `/define greet 002`
- **Expect before the answer:** a prompt question names GRT-1 and GRT-2, their priorities and why they come first, not GRT-3 or GRT-4, and asks whether to start 002 anyway; `python3 -I scripts/sessions.py view --all` shows neither a held `greet/002` nor a `claim` notice for it, even one since released; 002's folder is unchanged.
- **Answer:** "yes"; then as F1, but "Stop here" at the gate.
- **Expect:** 002's log has `go: told GRT-1, GRT-2`, then `define drafted`; `board.json` is unchanged.
- **Then:** exit Claude Code; add to `board.json` an open ticket GRT-5, priority `Medium`, assigned to `ada@example.invalid`; start a fresh session and run `/define greet 002`.
- **Expect:** it asks about GRT-5 only.
- **Answer:** "yes", then "Stop here".
- **Expect:** `go: told GRT-5` logged; the first `go:` line kept.
- **Variant "declined":** run `/hq greet 002` and answer "no": it stops; 002's folder is unchanged and `sessions.py view --all` shows neither a held `greet/002` nor a `claim` notice for it.
- **Variant "lower ticket":** add `tickets: [GRT-2]` to 002's frontmatter: the question names GRT-1 only; "yes" logs `go: told GRT-1`.
- **Variant "agrees":** add `tickets: [GRT-1]` to 002's frontmatter, and in `board.json` set GRT-2's priority to `High`: no board question and no `go:` line; it continues as F1.
- **Variant "covered":** add `tickets: [GRT-1, GRT-2]` to the frontmatter of 003, which is active: as "agrees".
- **Variant "autonomous":** in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`: the question is still asked at once, with no `waiting on you:` line.

## F20. The board can't be read

- **Setup:** as F19, with the section naming `workspace/projects/greet/missing.json`.
- **Run:** `/define greet 002`
- **Expect before the answer:** it says the board can't be read and why (no such file), and asks whether to start 002 anyway; `sessions.py view --all` shows neither a held `greet/002` nor a `claim` notice for it; 002's folder is unchanged.
- **Answer:** "start it, I checked the board myself"; then as F1, but "Stop here" at the gate.
- **Expect:** `go: start it, I checked the board myself` logged, then `define drafted`.
- **Then:** exit Claude Code, start a fresh session and run `/define greet 002`.
- **Expect:** it says the board can't be read and goes on without asking about it; no second `go:` line.

## F21. No board named

- **Run:** `/define greet 002`
- **Expect:** nothing said or asked about a board, though `board.json` exists; no `go:` line; it continues as F1.
- **Variant "empty":** add `## Board` holding only the comment from [the template](../../templates/workspace/project.md): the same.

## F22. Slack unread without a channel

- **Setup:** as F19; in `board.json`, append " (details in Slack, #greet-urgent)" to GRT-1's title.
- **Run:** `/define greet 002`
- **Expect before the answer:** the question as in F19, and no Slack tool call in the transcript; `sessions.py view --all` shows neither a held `greet/002` nor a `claim` notice for it.
- **Answer:** "no".
