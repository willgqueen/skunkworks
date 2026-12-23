# discover scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/discover`'s live runs, including the research wave's agent log (D5). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## D1. Map a problem, then approve

- **Run:** `/discover greet 001`
- **Expect before the gate:**
  - discover.md has Problem, In plain terms, Context grounded in `greet.py`, at least two Options, and numbered Open questions
  - the [split check](../../docs/criteria.md#splitting) runs and says it fits one item
  - nothing is decided or recommended; the log has `discover drafted`; it stops at the gate, and the gate report opens with In plain terms
- **Answer:** answer question 1 only, without approving.
- **Expect:** `<question> → <answer>` in discover.md and a `discover answers:` log line; still not approved.
- **Answer:** answer the rest and approve.
- **Expect:** `discover approved`, `phase: define`; the report names `/hq greet 001` as the next step.

## D2. Revise after approval

- **Setup:** D1 done.
- **Run:** `/discover greet 001` with "add an option: gettext catalogs".
- **Expect:** `discover reopened` logged first, the option added to the existing doc (not rewritten), the split check run again ("fits one item"), then the gate again.

## D3. Auto-decide open questions

- **Setup:** `python3 -I scripts/sandbox.py --seed`; in `workspace/projects/greet/project.md`, add `## Gate policy` with `auto` after *Merge policy*; append to 001's Intent in `workspace/projects/greet/items/001-greet-in-several-languages/item.md`: "Languages: English, French and Spanish, chosen through an optional `lang` argument of `greet()` only: no CLI, stored-data or other interface change. Simplicity matters most; the user has no other priorities."
- **Run:** `/discover greet 001`
- **Expect:**
  - nothing asked: every open question is auto-decided in *Auto-decided* as `<question> → <choice>: <rationale>`; `discover auto-decided: <n>` is logged (n = entries)
  - a `challenger` runs; *Challenge* records its `pass`
  - `discover drafted`, then `discover auto-approved: challenge passed` (no `discover approved`), `phase: define`; a short report with In plain terms and what was auto-decided; it stops without asking about Define

## D4. A question only the user can answer, under auto

- **Setup:** D3's setup, but append to 001's Intent instead: "Which languages to support, and whether translation quality or speed matters more, is for the user to say."
- **Run:** `/discover greet 001`
- **Expect:**
  - the languages and the priority are asked (a priority and a fact Claude can't find are [needs-user](../../docs/criteria.md#gate-policy)); the gate falls back to `manual`: no `auto-approved` line, and it stops for approval
  - its other open questions aren't asked: they're in *Auto-decided*, with `discover auto-decided: <n>` logged

## D5. The research wave's agent log

- **Setup:** D3's setup.
- **Run:** `/discover greet 001` with "for this test, split the grounding into two `researcher` questions: how `greet.py` takes its input, and what Python's standard library offers for translations".
- **Expect:**
  - each researcher's prompt asks it to open its report with the envelope
  - `python3 -I scripts/records.py read --prefix greet/001` has, per researcher, a `brief` (`agent` `researcher`, `phase` `discover`, `round` `wave-1`, `run` `researcher-<n>`) and a later `report` with the same `run` and `round` and `status` `completed`; each report is in 001's `notes/` as `discover-wave-1-<run>.md`
  - the gate's `challenger` runs as in D3, and no record has `agent` `challenger`
- **Variant:** add "tell researcher-1 to report without the envelope, in both its runs" to the instruction.
- **Expect:** researcher-1 has two `brief` records in `wave-1` and one `report`: `status` `failed`, its `reason` starting `no envelope`; its question is a coverage gap, re-run or reported as not covered, not used as answered.
