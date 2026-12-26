"""Thresholds read from the real docs/criteria.md that no other module tests against it."""
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import agent_log  # noqa: E402
import board  # noqa: E402
import lint_skills  # noqa: E402

CRITERIA = ROOT / "docs/criteria.md"


def bullet(name):
    return next(line for line in CRITERIA.read_text().splitlines() if line.lstrip().startswith(f"- **{name}"))


class RealCriteria(unittest.TestCase):
    def test_stale_item_days(self):
        days = board.stale_days(CRITERIA)
        self.assertGreater(days, 0)
        self.assertIn(f"{days} days", bullet("Stale item"))

    def test_stale_project_days(self):
        problems = []
        with tempfile.TemporaryDirectory() as tmp:
            board.stale_projects(pathlib.Path(tmp), criteria_path=CRITERIA, problems=problems)
        self.assertEqual(problems, [])

    def test_run_limits(self):
        values = [board.threshold(CRITERIA, pattern) for pattern, _ in board.RUN_LIMITS]
        for value, name in zip(values, "KNT"):
            self.assertGreater(value or 0, 0)
            self.assertIn(f"**{value}**", bullet("Run limits"))
            self.assertIn(f"({name})", bullet("Run limits"))

    def test_run_caps(self):
        self.assertEqual([board.threshold(CRITERIA, pattern) for pattern, _ in board.RUN_CAPS], [3, 5])
        self.assertEqual(board.run_caps(CRITERIA), [3, 5])

    def test_run_fallbacks_match_criteria(self):
        self.assertEqual(board.run_limits(CRITERIA), [default for _, default in board.RUN_LIMITS])
        self.assertEqual(board.run_caps(CRITERIA), [default for _, default in board.RUN_CAPS])
        self.assertEqual(board.unstated_limits(CRITERIA), [])

    def test_session_thresholds(self):
        text = CRITERIA.read_text()
        for label, value in {"claim TTL": 30, "view budget": 2000, "hook lock wait": 1, "end lock wait": 0.25,
                             "pruning": 1}.items():
            with self.subTest(label=label):
                m = re.search(rf"Sessions:\*\*.*?\*\*([\d,.]+)\*\*[^*\n]*\({label}\)", text)
                self.assertEqual(float(m.group(1).replace(",", "")) if m else None, value)
        self.assertIn("*(provisional)*", bullet("Sessions"))

    def test_stall_threshold(self):
        minutes = agent_log.stall_threshold(CRITERIA).total_seconds() / 60
        self.assertGreater(minutes, 0)
        self.assertIn(f"**{minutes:.0f}** minutes", bullet("Stalled agent run"))
        self.assertIn("*(provisional)*", bullet("Stalled agent run"))

    def test_carry_on_skips_claimed_items(self):
        self.assertRegex(bullet("Carry-on"), r"skips an item another \[fresh\]\(#context\) session claims")

    def test_size_budgets(self):
        limits, unreadable, _ = lint_skills.budgets(ROOT)
        self.assertEqual((unreadable, set(limits)), ([], set(lint_skills.BUDGETS)))
        for name, limit in limits.items():
            with self.subTest(name=name):
                self.assertGreater(limit, 0)
                self.assertIn(f"**{limit:,} ", bullet("Size budgets"))

    def test_size_warning_level(self):
        level = lint_skills.budgets(ROOT)[2]
        self.assertGreater(level or 0, 0)
        self.assertIn(f"warns at **{level}%**", bullet("Size budgets"))


if __name__ == "__main__":
    unittest.main()
