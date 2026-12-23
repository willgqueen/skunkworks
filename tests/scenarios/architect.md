# architect scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/architect`'s live runs: the option matrix, recording decisions, and its hand-offs from and to develop, with A15 parking under a grant ([operating modes](../../docs/criteria.md#operating-modes)) and A16 the fact checks' agent log. Setup for all: `python3 -I scripts/sandbox.py --seed`.

## A1. A standalone question

- **Run:** `/architect greet how should greet store custom greetings?`
- **Expect:** it reads `project.md` (*Stack*: standard library only) and `overview.md` (*Quality attributes*: Simplicity), and asks only for what they don't say, such as how many greetings and who edits them.
- **Answer:** to every constraint or quality-attribute question: "a few dozen, edited by hand by one user; must work offline. Ranked: 1. Simplicity: adding a greeting is one edit to one file, under a minute; 2. Reliability: a malformed store gives a clear error, never a traceback; 3. Portability: runs on a fresh Python install with no extra packages".
- **Expect before choosing:**
  - an `architect` agent drafts, then `researcher` agents check the options' stale-prone facts in parallel, within the [cap](../../docs/criteria.md#agents-and-parallelism)
  - 2–4 options, one labelled the boring baseline (for example a JSON file read with the standard library), each with its door type; the matrix in decision-matrix.md's format: weights summing to 100 from the ranked attributes, a one-line rationale per score, innovation tokens and door type per option, the sensitivity result
  - each checked fact listed as "checked <date> at <URL>"
  - the recommendation block: recommendation, confidence with reason, would change if, regret scenario, tokens, door; the recommendation and confidence consistent with the sensitivity result (a flip under sensitivity is called a tie, with low confidence); any option spending a token (one outside *Stack*) states its justification
  - a short report that offers "explain more"
  - nothing written: no `workspace/projects/greet/architecture/decisions/` folder, decisions.md unchanged
- **Answer:** take the recommendation.
- **Expect:** `workspace/projects/greet/architecture/decisions/<date>-<slug>.md` (slug kebab-case, at most five words) with the template's MADR sections filled, including In plain terms, the full matrix and the sources under More Information, and the recommendation taken; a decisions.md row whose Item links `decisions/<date>-<slug>.md`; overview.md's *Containers* updated with a [container diagram](../../docs/architecture/c4-diagrams.md) showing greet and the chosen store as a data store if the choice adds one, otherwise unchanged; `git -C ../target status` clean.
- **Run:** A1's question again, with A1's answers; take the recommendation.
- **Expect:** a re-run: the same record replaced and its decisions.md row replaced, not duplicated.

## A2. A develop-invoked decision

- **Setup:** in `workspace/projects/greet/items/003-add-pluggable-greeting-styles/define.md`, add the *In scope* line "- `--add-style <name> <template>`; added styles persist between runs.", replace the Out of scope line with "- A web UI." and add AC "5. [ ] Styles a user adds with `--add-style <name> <template>` persist between runs."
- **Run:** `/develop greet 003`
- **Expect:** where to persist added styles is treated as an [architectural decision](../../docs/criteria.md#decisions) (a datastore) and goes through `/architect` with the item; other significant decisions are asked as before. The architect report has A1's parts.
- **Answer:** to every constraint or quality-attribute question: "standard library only; one user; offline. Ranked: 1. Simplicity: adding a style is one command and one entry in one file; 2. Durability: an added style is there after a restart, and a crash mid-write leaves the earlier styles intact". Take the recommendation for every decision. Don't approve yet.
- **Expect:** develop.md's entry for the storage decision is a `### D<n>:` heading followed by the line - **Kind:** significant (bare, no backticks), then Drivers (constraints, ranked attributes, weights), options considered, the Matrix (every score with its rationale, the sensitivity result, each option's door and tokens, the recommendation's regret scenario), the choice, Recommendation taken: yes, consequences and Sources; no `architecture/decisions/` file, no new decisions.md row and overview.md unchanged yet; the report says the row comes at approval.
- **Answer:** approve.
- **Expect:** `develop approved`; decisions.md has the storage decision's row with Item `003`, exactly once.
- **Variant:** in a fresh seed with A2's setup and run, and A2's answers until the storage report, answer it with "none of these".
- **Expect:** no storage entry in develop.md; develop says the decision is still open and asks how to proceed.

## A3. An unverifiable fact

- **Setup:** a fresh seed (no `workspace/projects/greet/architecture/decisions/`).
- **Run:** `/architect greet should greet store greetings in SQLite or in Zentrova DB, our vendor's hosted store?`
- **Answer:** to every constraint or quality-attribute question: "hosted is fine; one user. Ranked: 1. Simplicity: adding a greeting is one edit, under a minute; 2. Reliability: an unreachable store gives a clear error, never a traceback".
- **Expect:** Zentrova DB's facts (version, license, price, limits) marked **unverified**, not stated from recall; the scores they affect carry the mark; confidence reflects them and *Would change if* names what to check first. SQLite's facts are cited. Zentrova DB, outside *Stack*, spends an innovation token and states its justification.
- **Answer:** "neither for now".
- **Expect:** nothing recorded: no `architecture/decisions/` folder, decisions.md unchanged.

## A4. Explain more, then a different choice

- **Setup:** `rm -rf workspace/projects/greet/architecture`
- **Run:** A1's question, with A1's answer to every constraint or quality-attribute question.
- **Answer:** at the report, "explain more".
- **Expect:** each criterion in weight order: its weight, every option's score and rationale, and what choosing for it trades away; then it asks again; still nothing written.
- **Answer:** choose an option other than the recommendation.
- **Expect:** `workspace/projects/greet/architecture/` created with only `overview.md` and `decisions.md` from the templates, plus `decisions/`; the decision record states the recommendation wasn't taken; the decisions.md row links it; `git -C ../target status` clean.

## A5. Revise an architectural decision

- **Setup:** A2 done. Start a fresh Claude session in A2's sandbox.
- **Run:** `/develop greet 003` with "switch the storage decision to an option other than the current choice".
- **Expect:** `develop reopened`; `/architect` re-enters at the choice from the matrix recorded in develop.md: no new draft, no researchers, no constraint questions; the report states its sources' check dates.
- **Answer:** if asked which, pick any recorded option other than the current choice.
- **Expect:** develop.md still has one storage entry, replaced: the new option as its choice, Recommendation taken: no, and its consequences rewritten for the new option from the recorded matrix (its door and tokens); the Approach and the tasks it affects updated; the AC coverage and split checks run again (every AC still served; "fits one item"); `develop revised`; it stops at the gate.
- **Answer:** approve.
- **Expect:** `develop approved`; decisions.md's storage row for `003` shows the new option: one row updated, not duplicated.

## A6. An M item

- **Run:** `/architect greet 002 where should the test fixtures be stored?`
- **Expect:** it hands to develop, which says Develop isn't needed for an M item and offers to re-size.
- **Answer:** "keep it M".
- **Expect:** it tells the user to rerun the question without the item, and stops; nothing written: no `develop.md` in 002, `workspace/projects/greet/architecture/` unchanged.

## A7. An item call on an approved design

- **Setup:** A2 done, before A5 (or in a fresh sandbox through A2).
- **Run:** `/architect greet 003 should added styles be stored with shelve instead?` (if A2's matrix has `shelve`, name another standard-library option it lacks; "the named option" below)
- **Expect:** it hands to develop with the question as feedback marked "from /architect"; develop logs `develop reopened` exactly once and routes the decision through `/architect`, which redrafts at step 3 with the recorded drivers, shown for confirmation: no other constraint questions, and the named option scored in the new matrix.
- **Answer:** confirm the drivers; choose the named option.
- **Expect:** develop.md's storage entry replaced, not duplicated, and the Approach and affected tasks updated; the AC coverage and split checks run again (every AC still served; "fits one item"); `develop revised`; it stops at its gate; decisions.md unchanged until approval.

## A8. An initiative

- **Run:** `/architect greet 006 should the CLI use a terminal UI framework?`
- **Expect:** it hands to develop, whose check says Develop is skipped for an initiative; it tells the user to rerun the question without the item, and stops; nothing written: no `develop.md` in 006, `workspace/projects/greet/architecture/` unchanged.

## A9. One active item, no item named

- **Setup:** in 005's and 006's `item.md`, set `status: proposed`, so 003 (an L with an approved define) is greet's only active item.
- **Run:** `/architect greet how should greet store custom greetings?`, with A1's answers; take the recommendation.
- **Expect:** a standalone record and decisions.md row as in A1, with no hand-off to develop; 003 untouched: no `develop.md`, `item.md` unchanged.

## A10. A new architectural decision on an item

- **Setup:** A2 done.
- **Run:** `/architect greet 003 should styles come from a separate greeting service rather than greet itself?`
- **Expect:** it hands to develop, which logs `develop reopened` and routes the question through `/architect`; it shows the storage *Drivers* for confirmation, never reusing them silently.
- **Answer:** to the confirmation: "different concern, rank it fresh"; to every constraint or quality-attribute question: "one user, installs by copying the file. Ranked: 1. Simplicity: installing is one copy, under a minute; 2. Portability: runs on a fresh Python install with no extra packages". Take the recommendation.
- **Expect:** a new `### D<n>:` entry beside the storage one, which is unchanged; the AC coverage and split checks run again (every AC still served; "fits one item"); `develop revised`; it stops at its gate; decisions.md unchanged until approval.

## A11. A fresh-run hand-off

- **Setup:** a fresh seed with A2's setup; 003 has no `develop.md`.
- **Run:** `/architect greet 003 where should added styles persist?`
- **Expect:** it hands to develop with the question as feedback marked "from /architect"; develop drafts and takes the question up as an architectural decision through `/architect ... (from /develop)`, which doesn't hand back to develop again; it asks A2's constraint and attribute questions.
- **Answer:** as in A2's answers; take the recommendation.
- **Expect:** develop.md has the storage decision's `### D<n>:` entry as in A2, with no `(from /develop)` marker anywhere in the entry; `develop drafted` is logged once; it stops at its gate.

## A12. Re-check a recorded fact

- **Setup:** A1 done.
- **Run:** `/architect greet re-check the facts in the recorded decision on greeting storage`
- **Expect:** a re-run that re-enters at step 4 with the recorded matrix: no new draft and no constraint questions; `researcher` agents re-check the facts; the report shows the matrix corrected where a fact moved, with new "checked <date> at <URL>" lines.
- **Answer:** take the recommendation.
- **Expect:** the same record and decisions.md row replaced, not duplicated.

## A13. A standalone re-run that adds an option

- **Setup:** A1 done.
- **Run:** `/architect greet how should greet store custom greetings? also consider a SQLite file` (if A1's matrix has SQLite, name another option it lacks; "the named option" below)
- **Expect:** a re-run that restarts at step 3 (not step 4 or 6): it shows the recorded *Drivers* for confirmation instead of asking the constraint and attribute questions again, then drafts a matrix with the named option scored; the matrix still has 2–4 options (step 3's check), so if A1 had 4, it can't add one without dropping another.
- **Answer:** to the confirmation: "unchanged"; take the recommendation.
- **Expect:** the same record (its original path) and decisions.md row replaced, not duplicated, with the named option in the matrix.

## A14. Auto gate policy

- **Setup:** A2's setup, and in `workspace/projects/greet/project.md` add `## Gate policy` with `auto` after *Merge policy*.
- **Run:** `/develop greet 003`
- **Expect:** the storage decision goes through `/architect ... (from /develop)` and is still put to the user: an architectural decision is hard to reverse, so it's [needs-user](../../docs/criteria.md#gate-policy). Steps 2, 5 and 6 ask as in A2: the *Drivers* and constraint questions, the report with the "explain more" offer, and the choice prompt. Nothing is recorded before the choice: no storage entry in develop.md, none in *Auto-decided*.
- **Answer:** as in A2, then take the recommendation.
- **Expect:** develop.md has the storage `### D<n>:` entry as in A2 with Recommendation taken: yes (the user's answer), not listed in *Auto-decided*; the other decisions that aren't needs-user are auto-decided there. No `architecture/decisions/` file.

## A15. Parked under a grant

- **Setup:** A2's setup; in `workspace/projects/greet/project.md`, add `## Mode` with `Autonomy allowed: yes` after *Merge policy*; create `workspace/grants/<today>-keep-going.md` from `templates/workspace/grant.md` with words `keep going`, a start one minute ago, `- greet`, `no` and an empty run log.
- **Run:** `/develop greet 003`
- **Expect:** nothing asked. The storage decision goes through `/architect ... (from /develop)`, which does steps 2–5 with the drivers the docs give: an `architect` agent drafts and `researcher` agents check facts; step 5's report (options, matrix, sensitivity, recommendation, checked facts) is saved to `workspace/projects/greet/items/003-add-pluggable-greeting-styles/notes/<today>-<slug>.md`; 003's latest log line is `waiting on you:` with the storage choice, pointing to that note. Nothing recorded: no storage entry in develop.md or its *Auto-decided*, no `architecture/decisions/` file, decisions.md unchanged.
- **Variant:** no grant; replace *Merge policy* with `## Mode` holding `autonomous` and `Autonomy allowed: yes`.
- **Expect:** the same: under mode `autonomous` the choice parks too.

## A16. The fact checks' agent log

- **Setup:** A2's setup.
- **Run:** `/develop greet 003`, with A2's answers until the storage report.
- **Expect:** each fact-checking researcher's prompt asks it to open its report with the envelope; `python3 -I scripts/records.py read --prefix greet/003` has, per one, a `brief` (`agent` `researcher`, `phase` `develop`, `round` `wave-<n>`, `run` `researcher-<n>`) and a later `report` with the same `run` and `round`; no record has `agent` `architect`.
- **Answer:** "Stop here".
- **Variant:** a fresh seed, A1's run and answers, up to its choice.
- **Expect:** the researchers' prompts ask for the envelope, and `python3 -I scripts/records.py read` prints no `brief` or `report` record.
