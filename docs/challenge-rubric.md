# Challenge rubric

What the [challenger](../.claude/agents/challenger.md) checks in a planning doc under the [gate policy](criteria.md#gate-policy). Any finding blocks auto-approval. The verdict is `pass` only with no findings and every item for the phase covered.

## discover
- The problem is stated without a solution.
- *In plain terms* decides nothing.
- Every context fact has a source.
- Options are options: no decision written as settled, unless auto-decided with a rationale in *Auto-decided* and not needs-user.
- Every open question is numbered and directly answerable.
- Nothing outside the item's intent is added as scope.

## define
- The goal is an outcome.
- Every AC is checkable per [work units](criteria.md#work-units).
- Every feature or task AC has a *Checked by* line, and it agrees with [needs a test](criteria.md#testing): a `test:`, or another check with its reason.
- ACs cover the main path, error and edge cases, and regressions where relevant.
- Scope in and out is concrete.
- Every assumption is a minor [gap](criteria.md#gaps); scope-changing gaps were asked, or auto-decided with a rationale in *Auto-decided* unless needs-user.
- No invented requirements.
- discover's answers are reflected.
- item.md's `risk:` is set: `none`, or every [risk area](criteria.md#building-blocks) the spec touches.

## develop
- Every AC is served by at least one task.
- Every AC whose *Checked by* is a `test:` is marked `(test)` on the task that builds its behaviour ([develop](../.claude/skills/develop/SKILL.md#5-write-developmd)).
- Each task is a task per [work units](criteria.md#work-units).
- Decisions are recorded with their kind; significant ones classified per [decisions](criteria.md#decisions).
- Every risk has a mitigation.
- The approach is consistent with define.
- No spec change smuggled in.
