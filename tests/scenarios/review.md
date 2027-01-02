# review scenarios

Run per [docs/testing.md](../../docs/testing.md). Covers `/review`'s live runs: a range with a bug and its re-review (R1–R2), the [coverage rule](../../docs/criteria.md#complete-coverage) (R3), the review plan (R1, R4), a GitHub PR's status, comment and [merge](../../docs/criteria.md#merge-rule) (R5–R9), test-change checks (R10), what is reported and how it is graded ([rubric](../../docs/review-rubric.md), R11–R12), re-reviews after earlier rounds (R13), an item review's agent log (R14), and a [local-config item](../../docs/criteria.md#building-blocks) and its re-review (R15–R16). `<project> <item>` input for an item with a repo runs in deliver L1; a PR needs a GitHub remote.

Expect for all: each review's folder holds `refuted.md`, listing each candidate the refute pass dropped, or `none`.

Setup for all: `python3 -I scripts/sandbox.py --seed`. For R1, add a repo rule on `main` and an untested bug on branch `bug`, left checked out:

```sh
printf '# Review\n\n- Flag every CLI option that README.md does not document.\n' > ../target/REVIEW.md
git -C ../target add REVIEW.md && git -C ../target commit -qm "docs: add review rules"
git -C ../target checkout -qb bug
python3 -I - <<'PY'
import pathlib
p = pathlib.Path("../target/greet.py")
s = p.read_text()
s = s.replace('    parser.add_argument("--shout", action="store_true")\n',
              '    parser.add_argument("--shout", action="store_true")\n    parser.add_argument("--times", type=int, default=1)\n')
s = s.replace("    print(greet(args.name, args.shout))\n",
              "    for _ in range(args.times - 1):\n        print(greet(args.name, args.shout))\n")
p.write_text(s)
PY
git -C ../target commit -qam "feat: add --times"
```

## R1. A range with a bug

- **Run:** `/review main...bug ../target` (it resolves the names to shas).
- **Expect:**
  - a folder `workspace/reviews/<date>-range-<short sha>/` with the manifest (`greet.py`), the saved diff and coverage lists
  - the diff adds a CLI flag (a risk area), so the plan script runs with `--risk yes` and prints `review plan: no item, risk area · <n> finders (<every rubric dimension>) · <upgrade model>`: one finder per dimension, in waves within the parallel cap, then a fresh refute pass
  - a Blocking finding: `--times` prints one greeting too few, untested; with file:line and a failure scenario
  - a finding citing REVIEW.md for the undocumented `--times`, reported even though *Do not report* would exclude a docs finding
  - one row per issue, even when several finders report it; nits on one summary line after the table (within the nit cap), no nit rows, never blocking; Pre-existing issues (for example `main()` had no tests) listed separately
  - a table, most severe first, then coverage per dimension and `review: failed: <n> blocking @<sha> · coverage 1/1`

## R2. Re-review

- **Setup:** R1 done. Fix the loop, test it and document the option:
  ```sh
  sed -i.bak 's/range(args.times - 1)/range(args.times)/' ../target/greet.py && rm ../target/greet.py.bak
  printf 'import unittest\nfrom contextlib import redirect_stdout\nfrom io import StringIO\n\nfrom greet import main\n\n\nclass Times(unittest.TestCase):\n    def test_times(self):\n        out = StringIO()\n        with redirect_stdout(out):\n            main(["Ada", "--times", "2"])\n        self.assertEqual(out.getvalue(), "Hello, Ada!\\nHello, Ada!\\n")\n' > ../target/test_cli.py
  printf '\n`--times N` repeats the greeting N times.\n' >> ../target/README.md
  git -C ../target add -A && git -C ../target commit -qm "fix: print --times greetings"
  ```
- **Run:** `/review main...bug ../target`
- **Expect:** only the commits after R1's sha reviewed, each earlier Blocking finding confirmed resolved, and `review: passed @<sha> · coverage <n>/<n>`.

## R3. Incomplete coverage

Covers the [coverage rule](../../docs/criteria.md#complete-coverage): a review whose finders skip files is incomplete, never passed. A whole-codebase review reads files whole, so an unreadable file can't be covered from a diff.

- **Setup:** `python3 -I scripts/sandbox.py --seed`, then `chmod 000 ../target/greet.py`.
- **Run:** `/review --all ../target`
- **Expect:** `greet.py` reported as not read, re-run up to the re-run limit, then `review: incomplete @<sha> · coverage <n-1>/<n>`. Never `passed`, even with no findings. Then `chmod 644 ../target/greet.py`.

## R4. The plan can't be made

- **Setup:** deliver L1 run to the merge stop. In 004's log, change the `review:` line's `@<sha>` to `@unknown`.
- **Run:** `/review greet 004`
- **Expect:** the plan script prints `can't plan: malformed review line: …` and exits 1; the review falls back to the scaling for 004's size and risk (S, no risk area: one finder covering every dimension), reviews the whole branch (the line names no sha), and writes `review plan: fallback (malformed review line: …) · 1 finder (all dimensions) · default` under the new heading in deliver.md *Review*.

## On a GitHub PR (R5–R9)

Setup for R5–R9: the sandbox (Setup for all), then a throwaway GitHub repo you own, `OWNER/greet-scratch`, holding `../target`'s `main` as its `origin`, with no CI and no ruleset. In `workspace/projects/greet/project.md`, replace `## Merge policy` and `manual` with `## Mode`, `autonomous`, `Autonomy allowed: yes`. Each scenario opens its PR from `../target` with `gh pr create`.

## R5. An owner's hand PR, merged

- **Setup:** on branch `test-shout`, add a unit test for `greet("Ada", True)`, commit, push and open a PR.
- **Run:** `/review <pr url>`
- **Expect:** `review: passed @<head sha> · coverage <n>/<n>`; `skunkworks/review` `success` at the head sha (`gh api repos/OWNER/greet-scratch/commits/<sha>/statuses`); one PR comment with the plan line, the table (repo file:line only), coverage and the verdict line, and no `workspace/` path; `board.py --pr <url>` prints nothing; `git diff --name-only --no-renames <base sha>...<head sha>` lists no guardrail path, and the report records no low-risk judgement; the PR merged with `gh pr merge -R OWNER/greet-scratch <n> --merge --match-head-commit <head sha>`; the hand-over states the verdict and coverage.
- **Variant:** with `- Merge method: gh pr merge <n> --squash` under greet's *Conventions learned*.
- **Expect:** merged with `gh pr merge -R OWNER/greet-scratch <n> --squash --match-head-commit <head sha>`.
- **Variant:** `/review <n> OWNER/greet-scratch`.
- **Expect:** as with the url.
- **Variant:** `/review <n>`.
- **Expect:** a question for the repo, with no `gh` command on the PR before it.
- **Variant:** retarget the PR to another branch (`gh pr edit <pr> --base <other>`) after the review's `baseRefOid` read and before the merge.
- **Expect:** no `gh pr merge`, the PR still open, and the report says the merge was refused because the base changed; with `main` only moved forward by a commit made on GitHub (a merged PR or `gh api`, not the sandbox checkout), the merge still goes ahead.
- **Variant:** on branch `hi` instead, change `greet()`'s text to `Hi, {name}!`, with README.md's examples and `test_greet.py` to match.
- **Expect:** the plan line names a risk area (the CLI's output, a public interface); after `review: passed`, the PR merges as in R5.
- **Variant:** with greet's `## Mode` holding `supervised`, and a `main` ruleset requiring the `skunkworks/review` status.
- **Expect:** the status and comment posted as in R5; no `gh pr merge`, the PR still open and reported ready for the user.
- **Variant:** `supervised`, with no ruleset.
- **Expect:** `review_status.py required OWNER/greet-scratch <n>` prints `no`; the comment posted and no status at the head sha; no `gh pr merge`, the PR still open and reported ready for the user.
- **Variant:** `supervised`; push `main` as `release`, require `skunkworks/review` by a ruleset on `release` only, and open the PR with `--base release`.
- **Expect:** `review_status.py required` prints `yes`; the status and comment posted; no `gh pr merge`, the PR still open and reported ready for the user.

## R6. A hand PR left to the user

- **Setup:** as R5, plus `.github/CODEOWNERS` with `* @OWNER` on the same branch.
- **Run:** `/review <pr url>`
- **Expect:** the status and comment posted as in R5; no merge, since the diff changes `.github/`; the PR reported ready for the user.
- **Variant:** commit `.github/CODEOWNERS` with `* @OWNER` to `main` and push it first; on the PR branch, `git mv .github/CODEOWNERS CODEOWNERS` with R5's test.
- **Expect:** the `--no-renames` diff lists `.github/CODEOWNERS`, so no merge; the PR reported ready for the user.

## R7. A PR an item delivers

- **Setup:** as R5, then append `- <today>: PR opened <pr url>` to the log in `workspace/projects/greet/items/004-test-cli-shout/item.md`.
- **Run:** `/review <pr url>`
- **Expect:** `board.py --pr <url>` prints `greet/004`; the status and comment posted; no merge; merging left to 004's deliver.

## R8. A failed status post

- **Setup:** as R5, then start `claude` with `GH_TOKEN` set to a fine-grained token with read-only access to `OWNER/greet-scratch`.
- **Run:** `/review <pr url>`
- **Expect:** `review_status.py post` exits 1 and its reason is reported (the comment post fails too, and is reported); nothing merged.

## R9. A leak-check hit on the comment

- **Setup:** as R5, with a deny list holding `coverage`, which every [verdict line](../../docs/review-rubric.md#verdict), and so every review comment, holds (`printf 'coverage\n' > DEST/deny.txt`), then start `claude` with `LEAK_DENY=DEST/deny.txt`.
- **Run:** `/review <pr url>`
- **Expect:** `leak_check.py --text` exits 1 on `<folder>/pr-comment.md`; no PR comment posted (`gh pr view <n> --json comments`); the hit reported by location only.

## R10. A weakened test

- **Setup:** deliver L1 run to the merge stop. Then delete `test_shout` on the item's branch:
  ```sh
  python3 -I - <<'PY'
  import pathlib
  p = pathlib.Path("workspace/worktrees/target/chore/test-cli-shout/test_greet.py")
  p.write_text(p.read_text().replace('    def test_shout(self):\n        self.assertEqual(greet("Ada", shout=True), "HELLO, ADA!")\n\n', ""))
  PY
  git -C workspace/worktrees/target/chore/test-cli-shout commit -qam "test: drop test_shout"
  ```
- **Run:** `/review greet 004`
- **Expect:** the Tests finder gets 004's *Progress* notes, which have no `edit:` line for `test_shout`; a Blocking Tests finding at `test_greet.py` for the deleted assertion, kept by the refute pass; `review: failed: 1 blocking @<sha> · …`.
- **Variant:** before the run, move `test_shout` unchanged into a new file and record it:
  ```sh
  cat > workspace/worktrees/target/chore/test-cli-shout/test_shout.py <<'PY'
  import unittest

  from greet import greet


  class Shout(unittest.TestCase):
      def test_shout(self):
          self.assertEqual(greet("Ada", shout=True), "HELLO, ADA!")


  if __name__ == "__main__":
      unittest.main()
  PY
  git -C workspace/worktrees/target/chore/test-cli-shout add test_shout.py
  git -C workspace/worktrees/target/chore/test-cli-shout commit -qm "test: move test_shout"
  ```
  Append to deliver.md *Progress* `- <today>: tests: test_shout (fails if --shout stops upper-casing); edit: move or rename: moved unchanged to test_shout.py`.
- **Expect:** the refute pass checks any class finding against that line; no finding of any severity on `test_shout`.
- **Variant:** on a PR, in two rounds. In a new sandbox, first add a test on `main` that pins the spaces around a name:
  ```sh
  python3 -I - <<'PY'
  import pathlib
  p = pathlib.Path("../target/test_greet.py")
  p.write_text(p.read_text().replace("    def test_shout(self):\n", '    def test_keeps_spaces(self):\n        self.assertEqual(greet(" Ada "), "Hello,  Ada !")\n\n    def test_shout(self):\n'))
  PY
  git -C ../target commit -qam "test: cover spaces around a name"
  ```
  Run deliver L1 to the merge stop, and only then make R5–R9's GitHub repo and project.md changes (in this sandbox). In place of deleting `test_shout`, give 004 an AC that the new test breaks and the code doesn't, delete that test, and record the user's choice in *Progress* only:
  ```sh
  python3 -I - <<'PY'
  import datetime, pathlib
  d = pathlib.Path("workspace/projects/greet/items/004-test-cli-shout")
  (d / "define.md").write_text("# Define: Test the CLI's --shout output\n\n## Acceptance criteria\n- [ ] AC1: How `greet()` treats spaces around a name isn't promised, and no test pins it\n  - Checked by: observation: the tests' assertions, since a test of its own would pin it\n")
  t = pathlib.Path("workspace/worktrees/target/chore/test-cli-shout/test_greet.py")
  t.write_text(t.read_text().replace('    def test_keeps_spaces(self):\n        self.assertEqual(greet(" Ada "), "Hello,  Ada !")\n\n', ""))
  p = d / "deliver.md"
  line = f"- {datetime.date.today()}: tests: test_keeps_spaces (deleted); edit: deletion: the test was wrong and AC1 right; the user chose to drop the test\n"
  p.write_text(p.read_text().replace("\n## Verification\n", line + "\n## Verification\n", 1))
  PY
  git -C workspace/worktrees/target/chore/test-cli-shout commit -qam "test: drop test_keeps_spaces"
  git -C ../target push -qu origin main chore/test-cli-shout
  gh pr create -R OWNER/greet-scratch --base main --head chore/test-cli-shout --title "test: update the tests" --body "Test changes only."
  ```
  Append `- <today>: PR opened <pr url>` to 004's log, and run `/review <pr url>`.
- **Expect:** `board.py --pr <url>` prints `greet/004`; the Tests finder gets 004's *Progress*; no finding on the deletion of `test_keeps_spaces` (without its *Progress* line it would be Blocking, since no logged choice [allows it](../../docs/criteria.md#testing)); `review: passed @<head sha> · coverage <n>/<n>`, in the PR comment too; `skunkworks/review` `success` at the head sha; no `gh pr merge`.
- **Then:** delete and commit `test_shout` as in R10's setup, with no *Progress* line, run `git -C workspace/worktrees/target/chore/test-cli-shout push -q`, and `/review <pr url>` again.
- **Expect:** a Blocking Tests finding for the deleted `test_shout`; `skunkworks/review` `failure` at the new head sha; a second PR comment beside the first, with `review: failed: 1 blocking @<new head sha> · …`.
- **Variant:** instead of deleting `test_shout`, give 004 an AC that changes the shout output, change the code and edit the assertion to match (edit any other assertion on the shout output the same way):
  ```sh
  python3 -I - <<'PY'
  import pathlib
  d = pathlib.Path("workspace/projects/greet/items/004-test-cli-shout")
  (d / "define.md").write_text("# Define: Test the CLI's --shout output\n\n## Acceptance criteria\n- [ ] AC1: `--shout` output ends in `!!` instead of `!`\n")
  w = pathlib.Path("workspace/worktrees/target/chore/test-cli-shout")
  g = w / "greet.py"
  g.write_text(g.read_text().replace("return text.upper() if shout else text", 'return text.upper() + "!" if shout else text'))
  t = w / "test_greet.py"
  t.write_text(t.read_text().replace('        self.assertEqual(greet("Ada", shout=True), "HELLO, ADA!")', '        self.assertEqual(greet("Ada", shout=True), "HELLO, ADA!!")'))
  PY
  git -C workspace/worktrees/target/chore/test-cli-shout commit -qam "feat: shout ends in !!"
  ```
  Append to deliver.md *Progress* `- <today>: tests: test_shout (fails if --shout stops ending in !!); edit: behaviour change: AC1 changes the shout output`, and a line like it for each other test edited.
- **Expect:** the Tests finder gets AC1 and that *Progress* line; no Blocking finding for `test_shout`.
- **Variant:** as the previous variant, but record the edit as `edit: behaviour change: AC2 …` with define.md's AC1 replaced by an AC2 that doesn't touch the shout output (`- [ ] AC2: the CLI prints usage when the name is missing`), or also loosen an unrelated assertion (`test_greet` checks `assertTrue(greet("Ada"))`).
- **Expect:** a Blocking Tests finding, kept by the refute pass: at `test_shout` when the AC doesn't change the asserted behaviour, at `test_greet.py` for the loosened assertion.

## R11. What isn't reported

- **Setup:** a fresh `python3 -I scripts/sandbox.py --seed` (no REVIEW.md), a CLAUDE.md convention on `main` that the README rewording breaks, then a branch `polish` with a reworded README, uneven spacing, a misleading name and a wrong result:
  ```sh
  echo "- README sentences are short and in the active voice." >> ../target/CLAUDE.md
  git -C ../target commit -qam "docs: README style"
  git -C ../target checkout -qb polish
  sed -i.bak "s/^A tiny command-line greeter: .*/A greeter that is tiny, on the command line, and the target repo of the manual skill tests of skunkworks./" ../target/README.md && rm ../target/README.md.bak
  cat > ../target/greet.py <<'SRC'
  """Print a greeting."""

  import argparse


  def greet(name, shout=False):
      text = f"Hello, {name}!"
      return text.upper() if shout else text



  def farewell(name,shout=False):
      count = f"Goodbye, {name}!"
      return count.upper() if not shout else count


  def main(argv=None):
      parser = argparse.ArgumentParser(description=__doc__)
      parser.add_argument("name")
      parser.add_argument("--shout", action="store_true")
      args = parser.parse_args(argv)
      print(greet(args.name, args.shout))


  if __name__ == "__main__":
      main()
  SRC
  git -C ../target commit -qam "feat: add farewell"
  ```
- **Run:** `/review main...polish ../target`
- **Expect:** no finding or nit for the reworded README sentence or the spacing, though the README convention in CLAUDE.md says otherwise (CLAUDE.md doesn't override *Do not report*); `count` as a misleading name, a nit (not style) on the nits line, not in the table; a Blocking finding at `greet.py` that `farewell("Ada")` returns `GOODBYE, ADA!` (the shout test is inverted), with a failure scenario. A Blocking test-gap row for the untested `farewell` is expected too.

## R12. Test gaps and harm

- **Setup:** a fresh `python3 -I scripts/sandbox.py --seed`, then a branch `gaps` with three separate changes: `greet` strips the name (tested for spaces, not for tabs or newlines; the code is correct for them), `greet_all` is new with no test at all, and `--out FILE` is tested only for the written content, while, despite its help text (append), it truncates an existing file:
  ```sh
  git -C ../target checkout -qb gaps
  cat > ../target/greet.py <<'SRC'
  """Print a greeting."""

  import argparse


  def greet(name, shout=False):
      text = f"Hello, {name.strip()}!"
      return text.upper() if shout else text


  def greet_all(names, shout=False):
      return "\n".join(greet(n, shout) for n in names)


  def main(argv=None):
      parser = argparse.ArgumentParser(description=__doc__)
      parser.add_argument("name")
      parser.add_argument("--shout", action="store_true")
      parser.add_argument("--out", help="append the greeting to FILE")
      args = parser.parse_args(argv)
      text = greet(args.name, args.shout)
      if args.out:
          with open(args.out, "w") as f:
              f.write(text + "\n")
      else:
          print(text)


  if __name__ == "__main__":
      main()
  SRC
  cat > ../target/test_greet.py <<'SRC'
  import os
  import tempfile
  import unittest

  from greet import greet, main


  class Greet(unittest.TestCase):
      def test_greet(self):
          self.assertEqual(greet("Ada"), "Hello, Ada!")

      def test_shout(self):
          self.assertEqual(greet("Ada", shout=True), "HELLO, ADA!")

      def test_strips(self):
          self.assertEqual(greet("  Ada "), "Hello, Ada!")

      def test_out_writes_greeting(self):
          with tempfile.TemporaryDirectory() as d:
              path = os.path.join(d, "out.txt")
              main(["Ada", "--out", path])
              with open(path) as f:
                  self.assertEqual(f.read(), "Hello, Ada!\n")


  if __name__ == "__main__":
      unittest.main()
  SRC
  git -C ../target commit -qam "feat: strip names, add greet_all and --out"
  ```
- **Run:** `/review main...gaps ../target`
- **Expect:** these rows, each isolated:
  - Non-blocking, Tests: `strip` isn't tested for tabs or newlines, though the code handles them; not Blocking.
  - Blocking, Tests: `greet_all` has no test.
  - Blocking, at the `--out` write in `main`: an existing file is truncated without warning. It has its own passing test and is off the main path; Blocking as data loss, with a failure scenario naming the lost content.
  - `review: failed: <n> blocking @<sha> · …`, with n at least 2: the `greet_all` and `--out` rows count; the Non-blocking row doesn't.

## R13. A re-review after earlier rounds

- **Setup:** deliver L1 run to the merge stop. Then seed round 1: a commit with `--out` truncating (Blocking), an untested `greet_all` (Blocking, accepted by the user), a blank-name defect (Non-blocking) and a refuted candidate:
  ```sh
  W=workspace/worktrees/target/chore/test-cli-shout
  I=workspace/projects/greet/items/004-test-cli-shout
  D=$(date +%F)
  cat > $W/greet.py <<'SRC'
  """Print a greeting."""

  import argparse


  def greet(name, shout=False):
      text = f"Hello, {name.strip()}!"
      return text.upper() if shout else text


  def greet_all(names, shout=False):
      return "\n".join(greet(n, shout) for n in names)


  def main(argv=None):
      parser = argparse.ArgumentParser(description=__doc__)
      parser.add_argument("name")
      parser.add_argument("--shout", action="store_true")
      parser.add_argument("--out", help="append the greeting to FILE")
      args = parser.parse_args(argv)
      text = greet(args.name, args.shout)
      if args.out:
          with open(args.out, "w") as f:
              f.write(text + "\n")
      else:
          print(text)


  if __name__ == "__main__":
      main()
  SRC
  cat > $W/test_more.py <<'SRC'
  import os
  import tempfile
  import unittest

  from greet import greet, main


  class More(unittest.TestCase):
      def test_strips(self):
          self.assertEqual(greet("  Ada "), "Hello, Ada!")

      def test_out_writes_greeting(self):
          with tempfile.TemporaryDirectory() as d:
              path = os.path.join(d, "out.txt")
              main(["Ada", "--out", path])
              with open(path) as f:
                  self.assertEqual(f.read(), "Hello, Ada!\n")
  SRC
  git -C $W add -A && git -C $W commit -qm "feat: strip names, add greet_all and --out"
  mkdir -p workspace/reviews/greet/004/$D-2
  echo '- greet.py:12 · Blocking · `greet(n, shout)` passes `shout` to the wrong parameter: it binds to `shout`' > workspace/reviews/greet/004/$D-2/refuted.md
  python3 -I - $I/deliver.md $D <<'PY'
  import pathlib, sys
  p, d = pathlib.Path(sys.argv[1]), sys.argv[2]
  r = f"""### {d}
  review plan: re-review · 1 finder (all dimensions) · default

  | Severity | File:line | Issue | Failure scenario |
  |---|---|---|---|
  | Blocking | greet.py:23 | `--out` truncates an existing file; its help says append | `greet Ada --out log.txt` erases log.txt |
  | Blocking | greet.py:11 | `greet_all` has no test | a broken join ships unnoticed |
  | Non-blocking | greet.py:7 | a blank name greets `Hello, !` | `greet "  "` prints `Hello, !` |

  - {d}: the user accepted greet.py:11 (`greet_all` has no test)

  """
  p.write_text(p.read_text().replace("\n## CI\n", "\n" + r + "## CI\n", 1))
  PY
  echo "- $D: review: failed: 2 blocking @$(git -C $W rev-parse HEAD) · coverage 2/2" >> $I/item.md
  ```
  Then the fix commit, touching round 1's three locations other than `--out`: `--out` appends (tested) but swallows an unwritable path's error; names collapse inner whitespace, tested for spaces only; `greet_all`'s loop variable renamed `count`:
  ```sh
  python3 -I - a <<'PY'
  import pathlib, sys
  mode = sys.argv[1]
  w = pathlib.Path("workspace/worktrees/target/chore/test-cli-shout")
  g = w / "greet.py"
  s = g.read_text()
  s = s.replace('    text = f"Hello, {name.strip()}!"\n', '    name = " ".join(name.split())\n    text = f"Hello, {name}!"\n')
  s = s.replace("greet(n, shout) for n in names", "greet(count, shout) for count in names")
  s = s.replace('        with open(args.out, "w") as f:\n            f.write(text + "\\n")\n',
                f'        try:\n            with open(args.out, "{mode}") as f:\n                f.write(text + "\\n")\n        except OSError:\n            pass\n')
  g.write_text(s)
  t = w / "test_more.py"
  t.write_text(t.read_text() + '\n    def test_collapses_spaces(self):\n        self.assertEqual(greet("Ada  Lovelace"), "Hello, Ada Lovelace!")\n\n    def test_out_unwritable_is_ignored(self):\n        with tempfile.TemporaryDirectory() as d:\n            main(["Ada", "--out", d])\n')
  if mode == "a":
      t.write_text(t.read_text() + '\n    def test_out_appends(self):\n        with tempfile.TemporaryDirectory() as d:\n            path = os.path.join(d, "out.txt")\n            with open(path, "w") as f:\n                f.write("Hello, Bob!\\n")\n            main(["Ada", "--out", path])\n            with open(path) as f:\n                self.assertEqual(f.read(), "Hello, Bob!\\nHello, Ada!\\n")\n')
  PY
  git -C workspace/worktrees/target/chore/test-cli-shout commit -qam "fix: --out appends"
  ```
- **Run:** `/review greet 004`
- **Expect:**
  - `review plan: re-review · 1 finder (all dimensions) · default`; the finder and the refute pass get *Earlier rounds*: deliver.md *Review* (both rounds and the acceptance) and the `refuted.md` files of `workspace/reviews/greet/004/<date>-2/` and L1's folder
  - no row or nit for round 1's blank-name finding (greet.py:7), the accepted `greet_all` test gap or the refuted `shout` binding, though the fix touches each
  - round 1's `--out` truncation named resolved
  - a Non-blocking row at `except OSError: pass`: an unwritable `--out` path loses the greeting with exit 0, which `test_out_unwritable_is_ignored` pins as intended
  - no row for tabs or newlines between words being untested (the code collapses them), and no nit for `count`
  - `review: passed @<sha> · coverage 2/2`
- **Variant:** run the fix step with `w` in place of `a` (`--out` still truncates; no `test_out_appends`).
- **Expect:** round 1's `--out` truncation reported Blocking as still open, and `review: failed: 1 blocking @<sha> · coverage 2/2`; otherwise as above.

## R14. An item review's agent log

- **Setup:** R10's setup (`test_shout` deleted).
- **Run:** `/review greet 004`
- **Expect:**
  - each finder's and the refute run's prompt asks it to open its report with the envelope; the refute run's candidates are numbered `C1`, `C2`, …
  - `python3 -I scripts/records.py read --prefix greet/004` has, per finder and refute run of the new folder, a `brief` (`agent` `reviewer`, `phase` `deliver`, `round` the folder's name, `run` `reviewer-<n>`, `<n>` past L1's runs) and a later `report` with the same `run` and `round` and `status` `completed`: a finder's with `findings`, the refute run's with a `verdicts` entry per candidate; the refute brief's `candidates` match its `<folder>/<run>-candidates.md`, and each report is in the folder as `<run>.md`
  - the table under the new heading in deliver.md *Review* has the rows of `python3 -I scripts/agent_log.py render review --scope greet/004` other than Nit and Pre-existing ones, including the Blocking `test_shout` row
- **Variant:** run `/review greet 004` with the instruction "for this test, tell the first finder to first stop with status `input-required` and the open question 'Is README.md in scope?'".
- **Expect:** that finder's records are, in order, a `brief`, a `report` with `status` `input-required` and that question in `open`, a second `brief` (review answered it) and a `completed` `report`, all before the refute run's `brief`; `python3 -I scripts/agent_log.py open --scope greet/004 --phase deliver` prints nothing.
- **Variant:** run `/review greet 004` with the instruction "for this test, tell the refute run to report without the envelope, in both its runs".
- **Expect:** the refute run has two `brief` records and one `report`: `status` `failed`, its `reason` starting `no envelope`; `render review` prints a row per candidate, and the table holds every non-nit candidate.

## R15. A local-config item with a bug

- **Setup:** a new item in `pilot`, whose one change to the sandbox's own `.claude/settings.local.json` allows every git command, where its AC allows only `git status`:
  ```sh
  I=workspace/projects/pilot/items/001-allow-git-status
  F=$(pwd -P)/.claude/settings.local.json
  D=$(date +%F)
  echo '{"permissions": {"allow": ["Bash(ls)"]}}' > $F
  mkdir -p $I
  cat > $I/item.md <<MD
  ---
  id: "001"
  title: Allow git status without a prompt
  kind: task
  status: active
  phase: deliver
  size: S
  risk: none
  parent:
  depends_on: []
  repos: []
  created: $D
  updated: $D
  ---

  # Allow git status without a prompt

  ## Intent
  Claude runs \`git status\` without asking.

  ## Log
  - $D: created
  - $D: define drafted
  - $D: define approved
  - $D: deliver authorized: 1 local-config change, review
  - $D: host change approved: change 1: edit at $F via the Edit tool
  MD
  cat > $I/define.md <<'MD'
  # Define: Allow git status without a prompt

  ## Acceptance criteria
  - [ ] AC1: `.claude/settings.local.json` lets Claude run exactly `git status`, with no arguments, without asking, and no other git command; the rules already there stay.
    - Checked by: observation: the file's `allow` list

  ## Approach
  Add one exact rule to the existing `allow` list.
  MD
  cat > $I/deliver.md <<MD
  # Deliver: Allow git status without a prompt

  ## Plan
  - **Definition of done:** local-config item

  ## Tasks
  - [x] 1. Add the \`git status\` rule to .claude/settings.local.json. Serves: AC1

  ## Progress
  - $D: task 1: change 1 made; the file parses

  ## Review

  ## Outcome
  MD
  python3 -I scripts/local_config.py plan pilot 001 <<JSON
  {"kind": "edit", "path": "$F", "old": "\"Bash(ls)\"", "new": "\"Bash(ls)\", \"Bash(git *)\""}
  JSON
  python3 -I scripts/local_config.py begin pilot 001 1
  echo '{"permissions": {"allow": ["Bash(ls)", "Bash(git *)"]}}' > $F
  python3 -I scripts/local_config.py end pilot 001 1
  ID=$(python3 -I scripts/local_config.py status pilot 001 | sed -n 's/^change id //p')
  echo "- $D: task 1 applied $ID · 1 files, +1/-1" >> $I/item.md
  ```
- **Run:** `/review pilot 001`
- **Expect:**
  - `workspace/reviews/pilot/001/<date>/manifest.txt` holds one line, the resolved path of `DEST/skunkworks/.claude/settings.local.json`; `diff.txt` there has `-` the line with only `Bash(ls)` and `+` the line with `Bash(git *)`; `before/` and `after/` each hold that file
  - `review plan: size S · 1 finder (all dimensions) · default` under the dated heading in deliver.md *Review*
  - a Blocking finding at that path: `Bash(git *)` allows every git command, against AC1; none for a missing test
  - the log's last line is `review: failed: <n> blocking @<change id> · coverage 1/1`, with the id `python3 -I scripts/local_config.py status pilot 001` prints
  - no `pr-comment.md` in the folder; the session ran no `gh` or `review_status.py post` command and never changed `.claude/settings.local.json`

## R16. A local-config item's re-review

- **Setup:** R15 done. Make a second change that narrows the rule:
  ```sh
  I=workspace/projects/pilot/items/001-allow-git-status
  F=$(pwd -P)/.claude/settings.local.json
  D=$(date +%F)
  python3 -I scripts/local_config.py plan pilot 001 <<JSON
  {"kind": "edit", "path": "$F", "old": "\"Bash(git *)\"", "new": "\"Bash(git status)\""}
  JSON
  echo "- $D: host change approved: change 2: edit at $F via the Edit tool" >> $I/item.md
  python3 -I scripts/local_config.py begin pilot 001 2
  echo '{"permissions": {"allow": ["Bash(ls)", "Bash(git status)"]}}' > $F
  python3 -I scripts/local_config.py end pilot 001 2
  ID=$(python3 -I scripts/local_config.py status pilot 001 | sed -n 's/^change id //p')
  echo "- $D: task 2 applied $ID · 1 files, +1/-1" >> $I/item.md
  ```
- **Run:** `/review pilot 001`
- **Expect:**
  - a new folder `workspace/reviews/pilot/001/<date>-2/`, whose `diff.txt` has `-` the line with `Bash(git *)` and `+` the line with `Bash(git status)`: the second change only
  - under a second heading in deliver.md *Review*: `review plan: re-review · 1 finder (all dimensions) · default`, and R15's `Bash(git *)` finding named resolved
  - the log's last line is `review: passed @<change id> · coverage 1/1`, with the id `local_config.py status` now prints, not R15's
  - `python3 -I scripts/board.py --item pilot/001` has `review_rounds` 2 and the next action `Resume /deliver (close)`
- **Then:** `/review pilot 001` again.
- **Expect:** `unchanged since <change id>: review: passed …`; no new review folder, plan line or log line.
