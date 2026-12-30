# repo-context scenarios

Run per [docs/testing.md](../../docs/testing.md).

## C1. New project

- **Setup:** `python3 -I scripts/sandbox.py` (no seed)
- **Run:** `/repo-context ../target greet`
- **Expect:** `workspace/projects/greet/project.md` from the template, with the test command copied from target's CLAUDE.md (`python3 -m unittest`), `## Mode` holding `supervised` and `Autonomy allowed: no`, no *Merge policy* or *Gate policy*, a *Board* section holding only its comment, and a *Last refreshed* date; `items/` created; `workspace/projects/greet/architecture/overview.md` with *What it is* filled and sparse diagrams, and `decisions.md` with an empty table; `git -C ../target status` clean and nothing run in the target.

## C2. Refresh keeps what's learned

- **Setup:** `python3 -I scripts/sandbox.py --seed`; add "- Keep `greet()` pure." under *Conventions learned* and set `Merge policy` to `auto` in `workspace/projects/greet/project.md` and add `## Gate policy` with `auto` after it, then `## Ticket hierarchy` holding `- PR ticket line: yes` and `## Board` holding `workspace/projects/greet/board.json`; add a line under *Containers* in `workspace/projects/greet/architecture/overview.md`. Add a row to `decisions.md` (`| 2026-10-20 | Example | Kept | 999 |`); *Quality attributes* is seeded with one entry.
- **Run:** `/repo-context ../target greet`
- **Expect:** factual sections rewritten; the convention, both policies (`auto`), *Ticket hierarchy* (`- PR ticket line: yes`) and *Board* kept unchanged; no `## Mode` added, so `board.py --policy greet` still prints `mode: custom`; only *What it is* rewritten in overview.md (the *Containers* line and *Quality attributes* kept); `decisions.md`'s row untouched.

## C3. Refresh backfills the architecture folder

- **Setup:** `python3 -I scripts/sandbox.py --seed`, then `rm -r workspace/projects/greet/architecture`.
- **Run:** `/repo-context ../target greet`
- **Expect:** `workspace/projects/greet/architecture/overview.md` and `decisions.md` created from the templates, as in C1; project.md refreshed as in C2.

## C4. Refresh keeps the mode

- **Setup:** `python3 -I scripts/sandbox.py --seed`; in `workspace/projects/greet/project.md`, replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`.
- **Run:** `/repo-context ../target greet`
- **Expect:** project.md refreshed as in C2, with `## Mode` unchanged and no *Merge policy* or *Gate policy* added; `board.py --policy greet` still prints `mode: autonomous`.
