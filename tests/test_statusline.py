import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import runs  # noqa: E402
import sessions  # noqa: E402
import statusline  # noqa: E402

SCRIPT = ROOT / "scripts/statusline.py"


class Render(unittest.TestCase):
    def test_below_threshold(self):
        self.assertEqual(statusline.render(49, 50), "context 49%")

    def test_at_threshold(self):
        self.assertIn(statusline.NUDGE, statusline.render(50, 50))

    def test_above_threshold(self):
        line = statusline.render(80, 50)
        self.assertTrue(line.startswith("context 80%"))
        self.assertIn(statusline.NUDGE, line)

    def test_unknown(self):
        self.assertEqual(statusline.render(None, 50), "context -")

    def test_no_threshold_no_nudge(self):
        self.assertEqual(statusline.render(99, None), "context 99%")

    def test_mode_before_nudge(self):
        self.assertEqual(statusline.render(10, 50, " · custom"), "context 10% · custom")
        self.assertTrue(statusline.render(90, 50, " · custom").startswith("context 90% · custom | "))
        self.assertEqual(statusline.render(None, 50, " · custom"), "context - · custom")


class UsedPercentage(unittest.TestCase):
    def test_rounds(self):
        self.assertEqual(statusline.used_percentage('{"context_window":{"used_percentage":62.4}}'), 62)
        self.assertEqual(statusline.used_percentage('{"context_window":{"used_percentage":62.6}}'), 63)

    def test_unknown_input(self):
        for raw in ["", "not json", "[]", "null", "{}", '{"context_window":null}', '{"context_window":{}}',
                    '{"context_window":{"used_percentage":null}}', '{"context_window":{"used_percentage":"x"}}',
                    '{"context_window":{"used_percentage":true}}', '{"context_window":{"used_percentage":NaN}}',
                    '{"context_window":{"used_percentage":Infinity}}', '{"context_window":{"used_percentage":-Infinity}}']:
            with self.subTest(raw=raw):
                self.assertIsNone(statusline.used_percentage(raw))


class Installed(unittest.TestCase):
    def run_script(self, stdin):
        result = subprocess.run([sys.executable, "-I", str(SCRIPT)], input=stdin, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_below_threshold(self):
        out = self.run_script('{"context_window":{"used_percentage":10}}')
        self.assertIn("context 10%", out)
        self.assertNotIn(statusline.NUDGE, out)

    def test_above_threshold(self):
        out = self.run_script('{"context_window":{"used_percentage":90}}')
        self.assertIn("context 90%", out)
        self.assertIn(statusline.NUDGE, out)

    def test_unknown_input(self):
        for raw in ["", "not json", '{"context_window":{"used_percentage":Infinity}}']:
            with self.subTest(raw=raw):
                self.assertRegex(self.run_script(raw).strip(), r"^context -( · \w+)*$")


class Threshold(unittest.TestCase):
    def test_real_criteria(self):
        self.assertIsInstance(statusline.fill_threshold(), int)

    def test_parses_bullet(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            path.write_text("- **Hand off** ... or context fill, as the user reports it, reaches **35%** *(provisional)*")
            self.assertEqual(statusline.fill_threshold(path), 35)

    def test_parse_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            path.write_text("nothing here")
            self.assertIsNone(statusline.fill_threshold(path))
            self.assertIsNone(statusline.fill_threshold(pathlib.Path(tmp) / "missing.md"))


class Mode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)

    def project(self, body):
        (self.ws / "projects/skunkworks").mkdir(parents=True)
        (self.ws / "projects/skunkworks/project.md").write_text(f"# skunkworks\n\n{body}\n")

    def grant(self, projects, hours=1):
        (self.ws / "grants").mkdir(exist_ok=True)
        start = (board.datetime.datetime.now() - board.datetime.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")
        (self.ws / "grants/2026-12-15-run.md").write_text(
            f"# Grant\n\n## Start\n{start}\n\n## Projects\n" + "".join(f"- {p}\n" for p in projects))

    def test_supervised(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: no\n")
        self.assertEqual(statusline.mode(self.ws), " · supervised")

    def test_autonomous(self):
        self.project("## Mode\nautonomous\nAutonomy allowed: yes\n")
        self.assertEqual(statusline.mode(self.ws), " · autonomous")

    def test_custom(self):
        self.project("## Mode\nAutonomy allowed: yes\n\n## Gate policy\nauto\n\n## Merge policy\nmanual\n")
        self.assertEqual(statusline.mode(self.ws), " · custom")

    def test_any_active_grant(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: no\n")
        self.grant(["other"])
        self.assertEqual(statusline.mode(self.ws), " · supervised · grant")
        self.grant(["other"], hours=100)
        self.assertEqual(statusline.mode(self.ws), " · supervised")

    def test_missing_project(self):
        self.assertEqual(statusline.mode(self.ws), "")

    def test_board_raises(self):
        self.project("## Mode\nsupervised\n")
        with mock.patch.object(runs, "project_policy", side_effect=RuntimeError):
            self.assertEqual(statusline.mode(self.ws), "")


class Heartbeat(unittest.TestCase):
    def test_no_workspace_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "workspace"
            statusline.heartbeat(json.dumps({"session_id": "a", "session_name": "n"}), workspace=missing)
            self.assertFalse(missing.exists())

    def test_writes_the_beat_with_the_session_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            for raw in ("", "not json", "[]", '{"session_name": "n"}', '{"session_id": "../x"}'):
                statusline.heartbeat(raw, ws)
            self.assertFalse((ws / "sessions").exists())
            statusline.heartbeat('{"session_id": "a", "session_name": "n"}', ws)
            beat = json.loads((ws / "sessions/a.beat").read_text())
            self.assertEqual(beat["name"], "n")
            self.assertTrue(sessions._seen(beat))

    def main(self, raw):
        out = io.StringIO()
        with mock.patch.object(statusline.sys, "stdin", io.StringIO(raw)), contextlib.redirect_stdout(out):
            statusline.main()
        return out.getvalue()

    def test_main_beats_then_prints_its_line(self):
        raw = '{"session_id": "a", "session_name": "n", "context_window": {"used_percentage": 10}}'
        with mock.patch.object(sessions, "beat") as beat:
            self.assertTrue(self.main(raw).startswith("context 10%"))
        beat.assert_called_once_with("a", "n", workspace=None)

    def test_line_printed_when_sessions_fails(self):
        with mock.patch.object(sessions, "beat", side_effect=RuntimeError):
            self.assertTrue(self.main('{"session_id": "a", "context_window": {"used_percentage": 10}}')
                            .startswith("context 10%"))


if __name__ == "__main__":
    unittest.main()
