---
name: develop
description: Run the Develop phase for an L workspace item. Turn its approved spec into develop.md, with a plain-terms summary, the approach, design decisions made together with the user (architectural ones through /architect), an ordered task list that covers every acceptance criterion, and the risks. Then stop for approval. Use when an L item is in or entering the develop phase, when the user asks to design, architect or plan the implementation of an item, or to revise an existing develop.md.
argument-hint: <project> <item id or slug>
---

# develop

Write the item's design in `develop.md`, following [docs/process.md](../../../docs/process.md). This phase decides **how** the spec in `define.md` gets built. Deliver works through its task list in order.

## 1. Load the item

- [Resolve the item](../../../docs/process.md#resolve-the-item). Read *Resolve the item* before running anything: its board check comes before the claim.
- Read `project.md`, `item.md`, `discover.md` if it exists, and `define.md`.
- Check [phase fit](../../../docs/process.md#phase-fit): **S** and **M** don't need develop (an M item's approach lives in define.md), nor does an **investigation** or **initiative** ([sizing](../../../docs/process.md#sizing)); **L** needs an [approved](../../../docs/criteria.md#phase-state) define.
- If develop is already drafted, it's a [revision](../../../docs/process.md#revision), where steps 2–4 ground and draft, step 5 holds the AC coverage check, split and size check, and step 6 is the update. If the feedback changes a decision or is an architecture question, update or add the decision's record (an architectural one through `/architect` in step 4, which [re-enters](../architect/SKILL.md#re-runs) where the change needs), the Approach and every task it affects, so the doc stays consistent.

Refer to acceptance criteria as **AC1, AC2, …**, numbered by their order in define.md.

## 2. Ground it in the code

For each repo in `repos`, read that repo's `CLAUDE.md`, then the code the design will touch (read-only): the current structure, the patterns to follow, the test setup, and the places where the change has to fit in. Use an Explore subagent when [criteria.md](../../../docs/criteria.md#context) says to. Never write into a target repo in this phase.

## 3. Shape the approach

Draft the overall approach, then list every decision it depends on, plus any question marked "from /architect" (fresh run or revision; one that re-asks a listed decision revises that decision). Classify each one as [significant or minor](../../../docs/criteria.md#decisions); when it's unclear, treat it as significant.

For a broad design, a Plan subagent may draft the options. When research is big enough for a subagent, independent research questions (how an area works, what a library supports) go to `researcher` agents, each with the list of what it must cover. Brief each researcher in the [outline](../../../docs/agents.md#brief-outline), its *Report format* asking for the [envelope](../../../docs/agents.md#report-envelope), and record the wave per [Recording a fan-out step](../../../docs/agents.md#recording-a-fan-out-step) with `--phase develop`. Check their *Coverage* lines ([complete coverage](../../../docs/criteria.md#complete-coverage)). Run them in parallel when the [fan-out rule](../../../docs/criteria.md#agents-and-parallelism) allows, applying the model policy. Their output is input to you, not the decision.

**Spec check:** if the design shows that define.md is wrong or incomplete (an acceptance criterion can't be met as written, something is missing, or the scope is unworkable), stop. Recommend a define revision and say exactly what needs to change. Don't edit define.md, and don't continue designing around the problem.

## 4. Decide with the user

- **Significant decisions:** an [architectural](../../../docs/criteria.md#decisions) one goes through **architect** as `/architect <project> <item> <question> (from /develop)`, which puts it to the user and writes its develop.md entry. Put each other one to the user ([Park or ask](../../../docs/process.md#park-or-ask)) as [questions](../../../docs/criteria.md#questions). The [architecture references](../../../docs/architecture/README.md) help structure them (ranking quality attributes, comparing options in a decision matrix); record the result in the decision's entry, not a separate ADR. Ask independent decisions together. A decision that depends on an earlier one waits for that answer. Don't write a significant decision into develop.md until the user has chosen. Under gate policy `auto`, [Close the gate](../../../docs/process.md#close-the-gate) says which are asked and how the rest are recorded.
- **Minor decisions:** decide, following existing repo patterns, and record them. The user can still change them at the gate.

For every decision, record whether the user took the recommendation (`n/a` for minor ones, `auto (gate policy)` for auto-decided ones). This feeds [calibration](../../../docs/criteria.md#calibration).

## 5. Write develop.md

Start from [the template](../../../templates/workspace/develop.md) if the file doesn't exist.

- **In plain terms:** as [the shared step](../../../docs/process.md#in-plain-terms) says.
- **Approach:** the design as decided: what changes where, and how the pieces fit together.
- **Decisions:** one entry per decision, significant and minor (keeping the entries `/architect` wrote), in the template's format.
- **Tasks:** ordered by dependency. Each one must be a [task](../../../docs/criteria.md#work-units), so split anything larger. Each task lists the ACs it serves. An AC whose *Checked by* is a `test:` is marked `(test)` on the task that writes that test, as `Serves: AC3 (test)`; the test lands in the same task as the behaviour, so the task's checks pass at its commit. Before finishing, check coverage: every AC must be served by at least one task. If one isn't, add a task or go back to the spec check.
- **Risks:** what could go wrong, each with how it's mitigated or how we'll notice.

Run the **split** skill on the task list.

**Size check:** if the design hits a re-size trigger, follow [Size check](../../../docs/process.md#size-check).

## 6. Update the item

[Update the item](../../../docs/process.md#update-the-item) with phase `develop` (log `develop drafted` or `develop revised`).

## 7. Gate

[Close the gate](../../../docs/process.md#close-the-gate). Its manual report: report the path to develop.md, the approach in two or three lines, each decision with its choice, the number of tasks, and the risks. Ask the user to approve the design or request changes. **Stop here.**

When the user approves:
- Add the log line `- <date>: develop approved` and set `phase: deliver`.
- Update `workspace/projects/<project>/architecture/` (if missing, create it with `overview.md` and `decisions.md` from [templates/workspace/architecture/](../../../templates/workspace/architecture/)): set this item's rows in `decisions.md` to one per [significant decision](../../../docs/criteria.md#decisions) (Date, Decision, Choice, and Item: this item's id), replacing its earlier rows; and make `overview.md`'s *Context* and *Containers* match the approved design, adding any quality attributes it ranked to *Quality attributes* (existing ones kept unless the design re-ranks them).
- Name the next step: `/hq <project> <id>`.
