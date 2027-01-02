# Review rubric

What `/review` checks, how findings are graded, and how the verdict is reached. A target repo can add checks through its REVIEW.md (reported even when [*Do not report*](#do-not-report) would exclude them) but can't remove a Blocking check. Its CLAUDE.md conventions inform findings within the four dimensions but don't override *Do not report*.

## Dimensions

Each dimension is a finder's brief; smaller reviews group them ([scaling](criteria.md#agents-and-parallelism)). Check the change, plus the code it touches, against:

### Correctness
- Does what the acceptance criteria and design decisions say, on the main path and the edge cases (empty, null, limits, errors).
- No regressions in behavior the change didn't mean to alter.
- Error handling: failures are caught where they can be handled, surfaced where they can't, and never silently swallowed.
- Concurrency and ordering: races, shared state, retries, idempotency.
- [Public interfaces](criteria.md#building-blocks) change compatibly, or the break is intended, versioned and documented.
- Data migrations are reversible, or explicitly one-way with a plan.
- No unnecessary new abstraction.
- Docs that describe the changed behavior don't misstate it.

### Tests
- Each changed behavior and acceptance criterion has a test of its own that would fail without the change, except where [criteria.md's](criteria.md#testing) *Needs a test* allows another check or the repo has no test command, and in a [local-config item](criteria.md#building-blocks), which has no repo.
- Tests check behavior, not implementation details: would a pure refactor (no behavior change) break one? If so, it's a finding ([standard](testing.md#writing-tests-from-acceptance-criteria)). No flaky timing or ordering.
- Every edited or deleted existing test has a class and reason (from deliver.md's *Progress*, else the diff and its description), and fits a case [criteria.md](criteria.md#testing) allows; a test weakened (an assertion loosened, removed or skipped) outside those cases is Blocking.

### Security
- Input validation and output encoding at trust boundaries; no injection (SQL, shell, path, template).
- AuthN/AuthZ checks on every new path; least privilege.
- No secrets, credentials or [sensitive content](criteria.md#building-blocks) in code, config, logs or messages.
- Dependencies: new ones are justified and maintained.

### Performance and reliability
- No accidental quadratic work, N+1 queries, unbounded memory or blocking calls on hot paths.
- Timeouts, retries with backoff, and resource cleanup where the code talks to the outside world.

## Do not report

Style and formatting; wording; restated-rule quibbles; anything CI or a linter enforces; docs, except where they misstate behavior. Finders report neither findings nor nits for these.

## Severity

| Severity | Meaning | Blocks |
|---|---|---|
| **Blocking** | A defect introduced by the change: wrong behavior, a broken acceptance criterion, a security hole, a test gap ([Tests](#tests): a changed behavior without its own test, or its test can't fail), a test weakened outside [criteria.md's](criteria.md#testing) cases, a broken public interface. Always: a security bypass, data loss, wrong behavior on the main path | Yes |
| **Non-blocking** | A real improvement worth making, including a missing test for an edge case of a behavior that has its own test (the code itself is correct), but the change is acceptable without it | No |
| **Nit** | A minor improvement that's neither a defect nor under *Do not report*, such as a misleading name. Capped at the [nit cap](criteria.md#agents-and-parallelism); drop the rest | No |
| **Pre-existing** | A real problem the change didn't introduce. Reported separately; worth an item | No |

Every finding needs a file:line. Blocking and Non-blocking findings also need a concrete failure scenario. A finding without what it needs is dropped.

A re-review reports only what [re-review severity](criteria.md#agents-and-parallelism) allows.

## Verdict

- `review: passed @<sha> · coverage <covered>/<total>`: every file covered by every applicable dimension, and no Blocking findings at the reviewed head.
- `review: failed: <n> blocking @<sha> · coverage <covered>/<total>`: any Blocking finding.
- `review: incomplete @<sha> · coverage <covered>/<total>`: some file wasn't covered by an applicable dimension, or the scope was empty ([complete coverage](criteria.md#complete-coverage)). Never passes, and **takes precedence over `failed`**: Blocking findings are still listed, but the verdict is incomplete until coverage is.

`<sha>` is the reviewed head, the change id for a [local-config item](criteria.md#building-blocks), or `no commit` in a repo without one.

User-accepted Blocking findings don't make a review pass; they mean the user merges ([merge rule](criteria.md#merge-rule)), or that a local-config item can close ([done rule](criteria.md#definitions-of-done)).
