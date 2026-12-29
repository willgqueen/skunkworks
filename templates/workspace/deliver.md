# Deliver: {{title}}

## Plan
<!-- A local-config item (docs/criteria.md#building-blocks) has, instead of Worktree to Checkout baseline: `- **Changes:** change <n>: <what> at <where> via <how>`, one per change, as `scripts/local_config.py show` prints them. -->
- **Definition of done:** <kind> · <repo setup> (docs/criteria.md#definitions-of-done)
- **Worktree:** workspace/worktrees/<repo>/<branch>
- **Branch:** <branch>, from <default branch> @ <sha>
- **Commit tickets:** <the repo's required format with the item's first ticket, no closing keyword; or none>
- **Checkout baseline:** <`git status --porcelain` of the user's checkout at the first run, or "clean">
- **Authorized actions:** <commits, push, PR, review; merge only if the merge rule can allow it>

## Tasks
<!-- Copied from develop.md (L), define.md's approach (M) or the Intent (S). Check off with the commit sha, or the change id for a local-config item, whose tasks name their changes and checks. An optional story id goes at the end, after any `Serves:`. -->
- [ ] 1. <task> (story: <id>)

## Progress
<!-- Dated notes: what was done, what was found, blockers; per test added, edited or deleted: `tests: <name> (fails if <change>)` or `tests: <name> (deleted)`, plus `; edit: <class>: <reason>` for an edit or deletion. -->

## Verification
<!-- One line per acceptance criterion, numbered as in define.md. -->
- AC1: verified: <how>[ (tests: <names>)] | pending: <why> | deferred to <NNN>: <why it can't run here>

Coverage: <accounted>/<total> ACs

## Review
<!-- Review result, findings, and how each was resolved or accepted. -->

## CI
<!-- PR checks and their results, or "no CI". -->

## Outcome
<!-- PR link and merge sha; findings and a recommendation for investigations; for a local-config item, each changed file, how to undo it, and accepted findings. -->
