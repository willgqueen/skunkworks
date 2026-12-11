# discover scenarios

Run per [docs/testing.md](../../docs/testing.md). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## D1. Map a problem, then approve

Covers 009 (fresh-session run).

- **Run:** `/discover greet 001`
- **Expect before the gate:**
  - discover.md has Problem, In plain terms, Context grounded in `greet.py`, at least two Options, and numbered Open questions
  - the split check runs and says it fits one item (016 AC2)
  - nothing is decided or recommended; the log has `discover drafted`; it stops at the gate, and the gate report opens with In plain terms
- **Answer:** answer question 1 only, without approving.
- **Expect:** `<question> → <answer>` in discover.md and a `discover answers:` log line; still not approved.
- **Answer:** answer the rest and approve; "not now" to starting define.
- **Expect:** `discover approved`, `phase: define`.

## D2. Revise after approval

- **Setup:** D1 done.
- **Run:** `/discover greet 001` with "add an option: gettext catalogs".
- **Expect:** `discover reopened` logged first, the option added to the existing doc (not rewritten), then the gate again.

## D3. Auto-decide open questions

- **Setup:** `python3 -I scripts/sandbox.py --seed`; in `workspace/projects/greet/project.md`, add `## Gate policy` with `auto` after *Merge policy*.
- **Run:** `/discover greet 001`
- **Expect:**
  - Open questions that aren't [needs-user](../../docs/criteria.md#gate-policy) aren't asked: each goes in *Auto-decided* as `<question> → <choice>: <rationale>`; `discover auto-decided: <n>` is logged (n = entries)
  - a `challenger` runs; *Challenge* records its `pass`
  - `discover drafted`, then `discover auto-approved: challenge passed` (no `discover approved`), `phase: define`; a short report with In plain terms and what was auto-decided
  - a question only the user can answer (a priority, or a fact Claude can't find), if any, is still asked, and the gate falls back to `manual`
