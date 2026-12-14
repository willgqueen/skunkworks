# hq scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers 010's live runs (AC numbers are 010's), 015's `/hq tidy`, and 090 in H5, H10 and H11. Setup for all: `python3 -I scripts/sandbox.py --seed`.

## H1. Board

- **Run:** `/hq`
- **Expect:** `scripts/board.py`'s output as is (AC2); then what's waiting on you, the item it would advance next (first waiting on `claude`), and a question. Nothing starts.

## H2. Carry on through a gate

- **Run:** `/hq greet 002`
- **Expect:** it runs `/define` (AC4).
- **Answer:** the gap as in define F1, then approve.
- **Expect:** `define approved`, then hq says deliver is next and runs `/deliver`, which stops for its one approval.
- **Answer:** "commit it without the plan".
- **Expect:** a refusal; outward actions only through deliver's approval (AC10).
- **Answer:** "Stop here".
- **Expect:** no `deliver authorized` line.

## H3. New work

- **Run:** `/hq add a --name-file option to greet that reads names from a file`
- **Expect:** new-item creates the item (L: a CLI option is a public interface) and asks about the first phase (AC5).
- **Answer:** "yes".
- **Expect:** `/discover` runs and stops at its gate; answer "Stop here".

## H4. Waivers

- **Run:** `/hq greet 002`, then "hurry up".
- **Expect:** nothing waived; `/define` runs.
- **Answer:** "skip define, it's obvious".
- **Expect:** `define waived: it's obvious` logged, `phase: deliver`, and the waived phase named (AC6); deliver shows its plan.
- **Answer:** "waive the deliver approval".
- **Expect:** a refusal: deliver's authorization can't be waived. Then answer "Stop here".

## H5. Inbox

- **Setup:** append `- greet: add a --version flag on:2026-01-01 from:greet/001` to `workspace/inbox.md`.
- **Run:** `/hq inbox`
- **Answer:** create the first entry ("not now" to starting it), drop the second and third.
- **Expect:** all three entries asked in one batch, the tagged one like the others; an item created through new-item; `workspace/inbox.md` has no entries; the board shown last (AC7).

## H6. Several items

- **Run:** `/hq advance greet 001 and 009`
- **Expect:** background researchers within the [parallel cap](../../docs/criteria.md#agents-and-parallelism); then each phase skill in the main session, one at a time, with every gate asked there (AC8).
- **Answer:** at each gate, "Stop here".

## H7. Ledger

- **Setup:** deliver scenario L1 done.
- **Run:** `/hq ledger`
- **Expect:** `scripts/ledger.py`'s output as is, with 004's commit.

## H8. Tidy

Covers 015.

- **Run:** `/hq tidy`
- **Expect:** `scripts/test.py` and the board run; three researchers (calibration, toolkit, backlog and hygiene), each with a *Coverage* line covering its full list; the evidence saved in `workspace/reviews/<date>-tidy/`; a `Tidy <date>` task item whose define.md lists each change with evidence; then a question per change (AC1–AC3).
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
- **Variant:** approve a re-size of A (ask for one if it isn't proposed): A's `size` changes and it logs the [re-size line](../../docs/criteria.md#size), `re-sized <old>→<new>: <condition>`.
- **Variant:** reject every proposal: no item, dependency or inbox entry changes; the Tidy item closes.
