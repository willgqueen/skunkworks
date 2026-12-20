# split scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/split`'s live runs and the [split check](../../docs/criteria.md#splitting) called by new-item (P4) and by discover, define and develop (their D1, F1 and V1). Setup for all: `python3 -I scripts/sandbox.py --seed`.

## P1. Split into an initiative

- **Run:** `/split greet 009`
- **Expect:** the signal named (it joins separate outcomes); candidates with title, kind, size, seam and one line of scope, ordered with a thin skeleton first; no split by layer (DB, API, UI) or activity; `depends_on` only where it can't be cut; later slices left as Intent only; three choices with initiative the default.
- **Answer:** initiative.
- **Expect:** 009 becomes `kind: initiative`, `size: L`, logs `re-kinded feature→initiative: <signal>` and `split: initiative`; children created through new-item with `parent: "009"`; the board nests them with `children: 0/<n>`. If a child has `depends_on`, it waits on `items` only once it reaches deliver, and before that shows its own action with `· after <ids>` (the unit tests cover it otherwise).

## P2. Siblings

- **Run:** `/split greet 009`, answer siblings.
- **Expect:** sibling items created, 009's Intent narrowed to what's left, `split: siblings <ids>`.

## P3. Keep whole

- **Run:** `/split greet 009`, answer keep whole ("one team, one release").
- **Expect:** nothing changes but `split: kept whole: one team, one release`.

## P4. Called by new-item

- **Run:** `/new-item greet a greeting web service with accounts, history, an admin UI and email reminders`
- **Expect:** new-item runs the split check and proposes the split before creating anything.

## P5. Fits one item

- **Run:** `/split greet 004`
- **Expect:** "fits one item" in one line; nothing changes.
