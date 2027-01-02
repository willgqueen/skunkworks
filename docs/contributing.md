# Contributing

How to change this repo: its skills, agents, templates, rules, scripts and docs. Changes go through the same process as any other work: they're tracked as items in the `skunkworks` project, built through the phases, and reviewed and merged through PRs.

## The ground rules

These add to [CLAUDE.md's rules](../CLAUDE.md#rules).

1. **Track it.** Every change starts as an item (`/new-item skunkworks <description>`), sized by [criteria.md](criteria.md#size), and goes through its phases and gates.
2. **Update the docs in the same change.** If you change what something does, update every doc that describes it: [skills.md](skills.md), [agents.md](agents.md), [templates.md](templates.md), [how-to.md](how-to.md), [getting-started.md](getting-started.md), the README, CLAUDE.md. Then run the checks (see [Testing](#testing)).
3. **Reach `main` through a PR.** `ci-ok / ok`, the `skunkworks/review` status and the force-push and deletion blocks apply to everyone; others' PRs need the owner's approval, and the owner merges their own through the admin bypass, deliberately skipping the code-owner review ([branch protection](ci.md#rules)).

## Adding or changing a skill

1. Create `.claude/skills/<name>/SKILL.md` with frontmatter:
   - `name`: the command name
   - `description`: what it does and when to use it. Claude matches requests against this, so name the situations.
   - `argument-hint`: for example `<project> <item id or slug>`
2. Follow the shape of the existing phase skills: load → ground → work → write → update item → gate. Link to the [shared steps](process.md#phase-skill-steps) (resolving an item, revision, size check, *In plain terms*, updating the item) instead of copying their wording.
3. Link every condition to criteria.md with relative links (`../../../docs/criteria.md#<section>`). Never write a threshold into a skill.
4. Use the [log vocabulary](workspace.md#log-vocabulary). If the skill needs a new log line, add it to that table in the same change.
5. Spawn only roster agents, and apply the [model policy](criteria.md#agents-and-parallelism).
6. Document it: an entry in [skills.md](skills.md), whose **Calls** row follows the convention that page states.
7. Add or update its scenarios in `tests/scenarios/<name>.md` ([testing.md](testing.md#3-run-the-scenario); cite docs, not workspace items), and run them in a sandbox.

## Adding or changing an agent

1. Create or edit `.claude/agents/<name>.md` with `name`, `description`, `model`, `effort` and `tools`. Read-only roles get no Write or Edit. `verifier`, `reviewer` and `researcher` also follow the [brief outline and report envelope](agents.md#briefs-and-reports), which `lint_skills.py` checks.
2. If `tools` names one that isn't on the guard's [allowed list](agents.md#safety-subagents-cant-act-outward), add it there.
3. Add or update its row in the [roster](agents.md#roster), with the skills that call it under *Called by*.
4. Skills refer to the agent by name.

A client-specific agent is user-scope (`~/.claude/agents/`), not committed and not in the roster ([local overlays](integrations.md#local-overlays)).

## Adding or changing a template

Edit or add the file in `templates/workspace/` or `templates/repo/`, keep its placeholders in the [style](templates.md) of its directory, update every skill that fills it, and update [templates.md](templates.md).

## Adding or changing a doc

A page under `docs/` has one kind, set by its reader and the question it answers.

Pick the page's kind, and list a new page under it in README's [*Where next*](../README.md#where-next), the only list of which page is which kind; [`check_docs.py`](../scripts/check_docs.py) checks the list.

Changing a [skill](#adding-or-changing-a-skill), [agent](#adding-or-changing-an-agent), [template](#adding-or-changing-a-template) (listed in [templates.md](templates.md)) or [script](#adding-or-changing-a-script) also follows its own section.

| Kind | Reader and question | Holds | Leaves | Layout |
|---|---|---|---|---|
| Walkthrough | A newcomer: "What does one piece of work look like, start to finish?" | One example: its steps in order and what each shows | Options and variants to recipes; details to reference | Numbered steps, one example throughout |
| Recipes | Someone with one task: "How do I …?" | The command or steps, what to expect, the choices the task needs | Every option and full behaviour to reference; conditions to rules; teaching to the walkthrough | One heading per task, worded as the task; command first |
| Reference | Someone looking something up: "What is this, and what does it do?" | Facts: every entry, its arguments, fields and limits | Steps to recipes; conditions skills branch on to rules; how to change it to the contributor guide | Mirrors what it describes; same shape for every entry; tables for repeated fields |
| Rules | Claude and skills, and a user checking them: "What must happen, and when?" | Conditions, thresholds, definitions, steps skills share | What a part is to reference; how a user does a task to recipes; history to a record | One rule per bullet or row, name or condition first, under a linkable heading |
| Rubric | Whoever reviews or challenges: "Does this pass?" | Checks, grades, verdict | When it runs, and its limits, to rules | Check bullets grouped by what's checked, then any grading and verdict |
| Architecture guide | `/architect` and `/develop`: "How do we weigh this choice?" | Shared methods, checklists and notation, with sources | When they apply and thresholds to rules; a project's own decisions to its workspace | One topic per page; a table, checklist or template to fill in; sources linked, unverified ones marked |
| Contributor guide | Someone changing skunkworks, or writing the tests its work needs: "How do I change this, and to what standard?" | Steps, standards, checks | What a part does to reference; thresholds to rules | One section per thing changed; numbered steps where order matters |
| Record | Someone asking "What changed, when and why?" | Dated entries, only added to | The rule in force to rules | One dated row or entry each, newest last |

The first three follow [Diátaxis](https://www.diataxis.fr/start-here/)'s tutorial, how-to and reference. Its fourth, explanation, gets no page: a reason goes beside what it explains.

Outside `docs/`, `README.md` holds what skunkworks is, setup, first steps and the index; `CLAUDE.md` holds what Claude needs in every session.

On every page:
- The first line says what the page is for.
- A heading names everything under it.
- A [paragraph](https://developers.google.com/style/paragraph-structure) or bullet holds one idea, its main point first.
- A fact has one home: the kind whose question it answers. Other pages link to it, adding at most a line of their own.
- A reason or background takes a sentence or two beside what it explains.

## Changing a rule or threshold

Edit [criteria.md](criteria.md) only. Every skill that links to the rule follows automatically. Changes to *(provisional)* numbers go through [calibration](criteria.md#calibration): a proposal citing completed items, approved by you, and recorded in the calibration history. A change that would breach a size cap first condenses the file ([rule](criteria.md#context)), unless an [audit](#condensing-at-a-size-cap) finds it already as concise as possible and you approve raising the cap; `lint_skills.py` warns as a file nears its cap.

## Condensing at a size cap

When a file would breach its [size cap](criteria.md#context), condense it: cut its text (this isn't backlog consolidation). A condition stays in criteria.md, its single source, even where it's restated. Audit every entry, recording the evidence with the change's planning notes, not in the repo:

1. **Inventory.** Tag every entry as a condition, threshold, definition, procedure, rationale or example; record coverage n/n.
2. **Script-read phrases.** Freeze the phrases `scripts/board.py`, `runs.py`, `staleness.py`, `sessions.py`, `slots.py`, `agent_log.py`, `lint_skills.py`, `review_plan.py` and `statusline.py` read by regex; record checks showing no `can't read`.
3. **Inbound links.** Read each link into a changed entry and confirm its target still answers what the linker needs; the docs check alone isn't enough.
4. **Restatement.** Record each pair (file:line ↔ file:line) and the copy chosen as source.
5. **Misplacement.** Record each move, its destination and that destination's cap headroom.
6. **Wordiness.** Record each trim's before, after and character difference.
7. **Meaning.** For every trimmed sentence, record its branches (inputs → outcome) before and after, confirmed blind by a challenger or reviewer. A lost exception, qualifier or "never" fails.
8. **Verdict.** Mark every entry kept (with a reason), moved, merged or trimmed, none failing steps 4–6. The result is "condensed" or "as concise as possible".

The caps' sources: CLAUDE.md's and SKILL.md's from vendor guidance; the description cap is where descriptions truncate; criteria.md's is its size when set plus room.

## Adding or changing a script

Scripts live in `scripts/`. They use python3 and the standard library only, and are run with `python3 -I`. Helpers that several scripts share, such as the frontmatter and section readers, go in `scripts/common.py`, which imports no other script. A script that implements a rule from process.md or criteria.md cites the section it implements, and changes to that rule update the script in the same change.

## Recording the change

Deliver [regenerates the changelog and runs `test.py`](../.claude/skills/deliver/SKILL.md#6-publish-and-review) before every push of a skunkworks item.

## Reviewing a change

[Deliver](../.claude/skills/deliver/SKILL.md#6-publish-and-review) runs `/review` on the item's PR and records it. Fix, or explicitly accept, every Blocking finding before merging. Run `/review` yourself any time on the working tree.

## Testing

Run `python3 -I scripts/test.py` before every commit. [testing.md](testing.md) covers what it runs, when to add tests, and testing skills by hand in a sandbox.

## Known caveats

- **New skills register after a delay.** A skill written mid-session shows up a few minutes later, without a restart.
- **Loaded skills are snapshots.** Once a skill has loaded in a session, edits to its file don't reach that session. Test changed skills in a fresh session.
- **Hooks apply immediately.** Changes to hooks in `.claude/settings.json` take effect in the running session.
