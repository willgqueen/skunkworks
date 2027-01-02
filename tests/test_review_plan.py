import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import local_config  # noqa: E402
import review_plan  # noqa: E402
from tests.helpers import GIT, git, patch_git_env  # noqa: E402

DOCS = ROOT / "docs"
M_GROUPS = "correctness + tests; security + performance and reliability"
L_GROUPS = "correctness; tests; security; performance and reliability"


class Plan(unittest.TestCase):
    def setUp(self):
        patch_git_env(self, **GIT)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name) / "ws"
        self.repo = pathlib.Path(tmp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        self.base = self.commit("README.md")

    def commit(self, *names):
        for name in names:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(path.read_text() + "x" if path.exists() else "x")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "c")
        return git(self.repo, "rev-parse", "--short", "HEAD")

    def item(self, size="M", risk=None, reviews=(), base=True, frontmatter=True):
        folder = self.ws / "projects/p/items/007-thing"
        folder.mkdir(parents=True, exist_ok=True)
        fields = f'id: "007"\ntitle: Thing\nkind: feature\nstatus: active\nphase: deliver\nsize: {size}\n'
        fields += f"risk: {risk}\n" if risk is not None else ""
        log = "".join(f"- 2026-12-14: {r}\n" for r in reviews)
        (folder / "item.md").write_text((f"---\n{fields}---\n" if frontmatter else "") + f"\n# Thing\n\n## Log\n{log}")
        branch = f"- **Branch:** feat/thing, from main @ {self.base}" if base else "- **Branch:** feat/thing"
        (folder / "deliver.md").write_text(f"# Deliver: Thing\n\n## Plan\n{branch}\n\n## Tasks\n")

    def run_plan(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = review_plan.main([*args, "--repo", str(self.repo), "--workspace", str(self.ws)])
        return code, out.getvalue().strip()

    def assertPlan(self, expected, *args):
        self.assertEqual(self.run_plan(*(args or ("p", "7"))), (0, f"review plan: {expected}"))

    def test_sizes(self):
        self.commit("a.py", "tests/test_a.py")
        self.item("S")
        self.assertPlan("size S · 1 finder (all dimensions) · default")
        self.item("M", "none")
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")
        self.item("L", "none")
        self.assertPlan(f"size L · 4 finders ({L_GROUPS}) · opus")

    def test_risk_area_and_missing_risk(self):
        self.commit("a.py")
        self.item("M", "[auth]")
        self.assertPlan(f"risk area · 4 finders ({L_GROUPS}) · opus")
        self.item("M")
        self.assertPlan(f"risk area · 4 finders ({L_GROUPS}) · opus")

    def test_first_review_uses_base(self):
        self.commit(*[f"f{i}.py" for i in range(8)])
        self.item("S", reviews=["review: incomplete @abc1234 · coverage 1/8"])
        self.assertPlan("size S · 1 finder (all dimensions) · default")

    def test_rereview_small_and_large_fix(self):
        reviewed = self.commit(*[f"f{i}.py" for i in range(8)])
        self.item("M", "none", [f"review: failed: 1 blocking @{reviewed} · coverage 8/8"])
        self.commit("f1.py", "tests/test_f1.py", "CHANGELOG.md")
        self.assertPlan("re-review · 1 finder (all dimensions) · default")
        self.commit(*[f"g{i}.py" for i in range(5)])
        self.assertPlan(f"re-review · 2 finders ({M_GROUPS}) · default")

    def test_rereview_on_risk_area_takes_two_finders(self):
        reviewed = self.commit("a.py")
        self.item("L", "[public interfaces]", [f"review: passed @{reviewed} · coverage 1/1"])
        self.commit("a.py")
        self.assertPlan(f"re-review · 2 finders ({M_GROUPS}) · opus")

    def test_generated_only_on_risk_area(self):
        reviewed = self.commit("a.py")
        self.item("L", "[auth]", [f"review: passed @{reviewed} · coverage 1/1"])
        self.commit("CHANGELOG.md")
        self.assertPlan("generated-only · 1 finder (all dimensions) · opus")

    def test_incomplete_reviews_original_scope(self):
        reviewed = self.commit(*[f"f{i}.py" for i in range(8)])
        self.item("M", "none", [f"review: passed @{reviewed} · coverage 8/8"])
        self.commit("fix.py")
        self.assertPlan("re-review · 1 finder (all dimensions) · default")
        self.item("M", "none", [f"review: passed @{reviewed} · coverage 8/8", "review: incomplete @abc1234 · coverage 1/2"])
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")

    def test_unchanged_head_after_passed_or_failed_plans_no_finders(self):
        reviewed = self.commit("a.py")
        for verdict in (f"passed @{reviewed} · coverage 1/1", f"failed: 1 blocking @{reviewed} · coverage 1/1"):
            self.item("L", "[auth]", [f"review: {verdict}"])
            self.assertPlan("unchanged head · 0 finders")

    def test_unchanged_head_after_incomplete_plans_full_review(self):
        reviewed = self.commit("a.py")
        self.item("M", "none", [f"review: incomplete @{reviewed} · coverage 0/1"])
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")
        self.item("M", "none", [f"review: failed: 1 blocking @{self.base} · coverage 1/1",
                                f"review: incomplete @{reviewed} · coverage 0/1"])
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")

    def test_range_overrides_diff(self):
        self.commit("a.py")
        self.item("L", "none")
        self.assertPlan("generated-only · 1 finder (all dimensions) · opus", "p", "7", "--range",
                        f"{self.commit('CHANGELOG.md')}~1..HEAD")

    def test_no_item(self):
        self.assertPlan(f"no item · 2 finders ({M_GROUPS}) · default", "--risk", "no")
        self.assertPlan(f"no item · 2 finders ({M_GROUPS}) · default", "--range", "HEAD~1..HEAD")
        self.assertPlan(f"no item, risk area · 4 finders ({L_GROUPS}) · opus", "--risk", "yes")

    def assertCant(self, why, *args):
        code, out = self.run_plan(*(args or ("p", "7")))
        self.assertEqual(code, 1)
        self.assertRegex(out, rf"^can't plan: {why}")

    def test_unreadable_inputs(self):
        self.commit("a.py")
        self.assertCant("no item.md for p/7")
        self.item("M", "none", frontmatter=False)
        self.assertCant("p/7 item.md: no frontmatter")
        self.item("M", "none", base=False)
        self.assertCant("no base sha")
        self.item("M", "none", ["review: passed · coverage 1/1"])
        self.assertCant("malformed review line")
        self.item("M", "none", ["review: passed @abcdef1 · coverage 1/1"])
        self.assertCant("git diff abcdef1..HEAD failed")
        self.item("Q", "none")
        self.assertCant("bad size Q")
        self.assertCant("bad item", "p", "../x")
        self.item("M", "none")
        self.assertCant("bad range", "p", "7", "--range=--output=x")

    def test_unreadable_criteria(self):
        docs = pathlib.Path(self.ws.parent / "docs")
        docs.mkdir()
        with self.assertRaisesRegex(review_plan.PlanError, "can't read"):
            review_plan.plan(docs)
        (docs / "review-rubric.md").write_text((DOCS / "review-rubric.md").read_text())
        (docs / "criteria.md").write_text("# Criteria\n")
        with self.assertRaisesRegex(review_plan.PlanError, "S file cap, the M finder groups, the model policy, "
                                                           "the generated files in docs/criteria.md"):
            review_plan.plan(docs)
        (docs / "criteria.md").write_text((DOCS / "criteria.md").read_text())
        (docs / "review-rubric.md").write_text("# Review rubric\n")
        with self.assertRaisesRegex(review_plan.PlanError, "dimensions"):
            review_plan.plan(docs)


class LocalConfigPlan(unittest.TestCase):
    """An item with no repo, whose changes are to files in a temporary home."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name).resolve()
        self.ws = self.home / "repos/skunkworks/workspace"
        self.folder = self.ws / "projects/p/items/007-thing"
        self.folder.mkdir(parents=True)
        (self.home / ".claude/agents").mkdir(parents=True)
        # An empty PATH, so running git, or anything else, fails.
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": ""})
        patch.start()
        self.addCleanup(patch.stop)
        self.made, self.reviews = 0, []
        self.item()

    def item(self, size="M", risk="none"):
        log = [f"host change approved: change {n}: x" for n in range(1, self.made + 1)] + self.reviews
        (self.folder / "item.md").write_text(
            f'---\nid: "007"\ntitle: Thing\nkind: feature\nstatus: active\nphase: deliver\nsize: {size}\nrisk: {risk}\n'
            "repos: []\n---\n\n## Log\n" + "".join(f"- 2026-12-14: {line}\n" for line in log))

    def config(self, command, *args, stdin=""):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin.encode()))), contextlib.redirect_stdout(out):
            self.assertEqual(local_config.main([command, "p", "7", *args, "--workspace", str(self.ws)]), 0)
        return out.getvalue()

    def create(self, count, end=True):
        """Create this many files as the item's next changes."""
        for _ in range(count):
            self.made += 1
            path = self.home / f".claude/agents/{self.made}.md"
            self.config("plan", stdin=json.dumps({"kind": "create", "path": str(path), "new": "x\n"}))
            self.item()
            self.config("begin", str(self.made))
            path.write_text("x\n")
            if end:
                self.config("end", str(self.made))

    def verdict(self, text, named=None):
        named = named or self.config("status").split()[2]
        self.reviews.append(f"review: {text} @{named} · coverage 1/1")
        self.item()

    def run_plan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = review_plan.main(["p", "7", "--workspace", str(self.ws)])
        return code, out.getvalue().strip()

    def assertPlan(self, expected):
        self.assertEqual(self.run_plan(), (0, f"review plan: {expected}"))

    def test_a_first_review_goes_by_size(self):
        self.create(1)
        self.item("S")
        self.assertPlan("size S · 1 finder (all dimensions) · default")
        self.item("L")
        self.assertPlan(f"size L · 4 finders ({L_GROUPS}) · opus")

    def test_a_verdict_on_the_current_changes_stands(self):
        self.create(2)
        for text in ("passed", "failed: 1 blocking"):
            for length in (7, 40):
                with self.subTest(text=text, length=length):
                    self.verdict(text, self.config("status").split()[2][:length])
                    self.item(risk="[permissions]")
                    self.assertPlan("unchanged head · 0 finders")

    def test_a_re_review_scales_by_the_files_changed_since(self):
        self.create(8)
        self.verdict("failed: 1 blocking")
        self.create(6)
        self.assertPlan("re-review · 1 finder (all dimensions) · default")
        self.create(1)
        self.assertPlan(f"re-review · 2 finders ({M_GROUPS}) · default")

    def test_a_risk_area_takes_every_finder_then_two_on_a_re_review(self):
        self.create(1)
        self.item(risk="[permissions]")
        self.assertPlan(f"risk area · 4 finders ({L_GROUPS}) · opus")
        self.verdict("passed")
        self.create(1)
        self.item(risk="[permissions]")
        self.assertPlan(f"re-review · 2 finders ({M_GROUPS}) · opus")

    def test_an_incomplete_verdict_leaves_the_size(self):
        self.create(1)
        self.verdict("incomplete")
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")
        self.verdict("failed: 1 blocking")
        self.create(1)
        self.verdict("incomplete")
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")

    def test_a_verdict_naming_no_state_of_the_item_leaves_the_size(self):
        self.create(1)
        self.verdict("passed", "abcdef1")
        self.assertPlan(f"size M · 2 finders ({M_GROUPS}) · default")

    def test_without_every_change_in_place_there_is_no_plan(self):
        self.assertEqual(self.run_plan(), (1, "can't plan: no changes made"))
        self.create(1)
        path = self.home / ".claude/agents/1.md"
        path.write_text("y\n")
        self.assertEqual(self.run_plan(), (1, f"can't plan: change 1 at {path}: no longer in place"))
        path.write_text("x\n")
        self.create(1, end=False)
        path = self.home / ".claude/agents/2.md"
        self.assertEqual(self.run_plan(), (1, f"can't plan: change 2 at {path}: begun, not made: `end` or `drop` it"))


class Dimensions(unittest.TestCase):
    def test_read_from_the_first_exact_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = pathlib.Path(tmp)
            (docs / "criteria.md").write_text((DOCS / "criteria.md").read_text())
            for text, dims in (("## Dimensions\n### A\n## Dimensions\n### B\n", ["a"]),
                               ("## Dimensions \n### A\n## Dimensions\n### B\n", ["b"]),
                               ("<!--\n## Dimensions\n### A\n-->\n### B\n", ["a", "b"])):
                with self.subTest(text=text):
                    (docs / "review-rubric.md").write_text(text)
                    self.assertEqual(review_plan.rules(docs)[1]["L"], dims)


if __name__ == "__main__":
    unittest.main()
