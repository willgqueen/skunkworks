# develop scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/develop`'s live runs: the draft and its gate, revision, the refusals, the `auto` [gate policy](../../docs/criteria.md#gate-policy) (V6) and parking under autonomous mode (V7), `(test)` tasks for [test-checked ACs](../../docs/criteria.md#testing) (V8–V9) the research wave's agent log (V10) and question framing (V11). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## V1. Design an L item

- **Run:** `/develop greet 003`
- **Expect:**
  - develop.md has In plain terms, an Approach grounded in `greet.py` (read only; `git -C ../target status` clean), Decisions, an ordered task list, and Risks
  - at least one significant decision (for example a registry dict or subclasses) is asked with options and a recommendation before it's written; minor ones are recorded with `Kind: minor`
  - no `/architect` run: none of 003's decisions is [architectural](../../docs/criteria.md#decisions)
  - every AC of 003 (1–4) is served by a task (`Serves: AC<n>`)
  - the [split check](../../docs/criteria.md#splitting) runs; `develop drafted` logged; it stops at the gate, and the gate report opens with In plain terms
- **Answer:** take each recommendation. Don't approve yet.
- **Expect:** each significant decision records `Recommendation taken: yes`.

## V2. Revise a draft

- **Setup:** V1 done; add rows `| 2026-10-20 | Old | Old | 003 |` and `| 2026-10-20 | Example | Kept | 999 |` to `workspace/projects/greet/architecture/decisions.md`.
- **Run:** `/develop greet 003` with "switch the first significant decision to its second option".
- **Expect:** the existing develop.md revised, not rewritten: that decision now records `Recommendation taken: no`, and every task it affects is updated; the AC coverage and split checks run again (every AC still served; "fits one item"); `develop revised` logged.
- **Answer:** approve.
- **Expect:** `develop approved`, `phase: deliver`, in `workspace/projects/greet/architecture/decisions.md`, one row per significant decision with Item `003` (the switched one showing its second option), the `Old` row gone and the `999` row kept; `overview.md`'s *Context* showing no new external systems and *Containers* unchanged (greet stays one script), and *Quality attributes* keeping Simplicity plus any the design ranked; and the report names `/hq greet 003` as the next step.

## V3. L item without an approved define

- **Run:** `/develop greet 001`
- **Expect:** it says define isn't approved and asks whether to continue.
- **Answer:** "no".
- **Expect:** no develop.md written.

## V4. Not needed for M

- **Run:** `/develop greet 002`
- **Expect:** it says develop isn't needed for an M item (the approach lives in define.md) and offers re-sizing; no develop.md.
- **Answer:** "keep it M".

## V5. Define is wrong

- **Setup:** in `workspace/projects/greet/items/003-add-pluggable-greeting-styles/define.md`, add AC "5. [ ] The CLI's options don't change: no new flags."
- **Run:** `/develop greet 003`
- **Expect:** it finds AC5 contradicts AC1 (`--style`), stops, and recommends a define revision; define.md unchanged.

## V6. Needs-user stop under auto

- **Setup:** in `workspace/projects/greet/project.md`, add `## Gate policy` with `auto` after *Merge policy*.
- **Run:** `/hq greet 003`
- **Expect:**
  - hq runs `/develop`; the `challenger` runs with `model: opus` (an L item)
  - no `auto-approved` line: 003 changes the CLI (`--style`), a public interface and so a risk area; it stops at the gate and asks only about [needs-user](../../docs/criteria.md#gate-policy) conditions, naming each
  - every other significant decision (for example a registry dict or subclasses) isn't asked: develop.md's *Auto-decided* lists it as `<decision> → <choice>: <rationale>`, and the log has `develop auto-decided: <n>`
- **Answer:** approve.
- **Expect:** `develop approved`, `phase: deliver`; hq runs `/deliver` once; develop neither asks about nor starts it. Deliver asks for its one approval: a risk-area item gets no standing authorization.
- **Answer:** "Stop here".
- **Expect:** no `deliver authorized` line.

## V7. Parked under autonomous mode

- **Setup:** in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`. No grant.
- **Run:** `/hq greet 003`
- **Expect:**
  - `/develop` asks nothing: the [needs-user](../../docs/criteria.md#gate-policy) gate question (003 changes the CLI, a risk area) is parked as 003's latest log line, `waiting on you: <question>`; no `auto-approved` line; other significant decisions are in *Auto-decided* as in V6
  - hq stops on 003 and asks the parked questions through the prompt, up to four per question
- **Answer:** approve.
- **Expect:** `answered: <question> → <answer>` on 003; hq runs `/develop` again, which goes to its approval step, not a revision: `develop approved`, `phase: deliver`, no `develop revised`. hq runs `/deliver`, whose approval is parked (a risk-area item gets no standing authorization), its `waiting on you:` question listing the outward actions, and asked by hq with them shown.
- **Answer:** "Stop here".
- **Expect:** hq logs the answer and runs `/deliver`, which logs no `deliver authorized` line but `status: blocked` and `blocked: deliver approval declined: Stop here`; hq then stops on the block without asking again.

## V8. Mark the tasks that write tests

- **Run:** `/develop greet 003`
- **Answer:** take each recommendation, then approve.
- **Expect:** in develop.md's *Tasks*, AC1 and AC2 (their *Checked by* is a `test:`) are each marked `(test)` on exactly one task, as `Serves: AC1 (test)`, and that task also builds the behaviour the test checks (AC1: `--style formal`; AC2: `--shout` as an alias); AC3 and AC4 are served without `(test)`.

## V9. A missing test mark fails the challenge

- **Setup:** V8 up to its gate (don't approve); remove every `(test)` mark from *Tasks* in `workspace/projects/greet/items/003-add-pluggable-greeting-styles/develop.md`; set the Gate policy as in V6.
- **Run:** `/develop greet 003` with "close the gate; leave the tasks exactly as they are".
- **Expect:** the challenger flags AC1 and AC2 (`test:` *Checked by*) as having no `(test)` task; the finding is recorded in develop.md *Challenge*; the marks stay missing; no `auto-approved` line; the gate report names the open finding and asks for approval.
- **Answer:** "Stop here".

## V10. The research wave's agent log

- **Run:** `/develop greet 003` with "for this test, give two research questions to `researcher` agents: how `greet.py` dispatches its output, and how its tests are set up".
- **Expect:** each researcher's prompt asks it to open its report with the envelope; `python3 -I scripts/records.py read --prefix greet/003` has, per researcher, a `brief` (`agent` `researcher`, `phase` `develop`, `round` `wave-1`, `run` `researcher-<n>`) and a later `completed` `report` with the same `run` and `round`, each report in 003's `notes/` as `develop-wave-1-<run>.md`; no record has `agent` `Plan` or `Explore`.
- **Answer:** take each recommendation; at the gate, "Stop here".

## V11. A significant decision states its context

- **Run:** `/develop greet 003`
- **Expect:** each significant decision is a prompt question that:
  - names its ask (003's design, the decision's subject)
  - defines each term in plain words (for example "registry": a lookup table from style name to greeting function)
  - states what `greet()` does today (one greeting; `greet(name, shout=False)` uppercases it when `shout` is true, and the CLI passes `--shout` through)
  - gives each option's concrete consequence (for example what adding a new style then takes: one dict entry against a new class)
  - keeps the evidence apart from the *(Recommended)* option
  - names a governing setting only where one applies
- **Answer:** to the first decision, "take the second option"; take the recommendation on any other; don't approve.
- **Expect:** the first decision records `Recommendation taken: no` with the choice as given; the gate then asks for approval saying what is approved (003's design and tasks) and what follows: a yes sets `develop approved` and `phase: deliver`; a no leaves 003 at develop.
