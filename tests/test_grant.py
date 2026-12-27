import contextlib
import datetime
import io
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import grant  # noqa: E402
import reserve_id  # noqa: E402

SCRIPT = ROOT / "scripts/grant.py"
TEMPLATE = (ROOT / "templates/workspace/grant.md").read_text()


def cli(ws, *args):
    return ["python3", "-I", str(SCRIPT), *args, "--workspace", str(ws)]


def run(ws, *args):
    return subprocess.run(cli(ws, *args), capture_output=True, text=True)


class Grant(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()
        self.path = self.write("2026-12-15-run")

    def write(self, stem, text=None, ended=False):
        path = self.ws / f"grants/{stem}.md"
        text = text or TEMPLATE.replace("{{words}}", "keep going").replace("{{start}}", "2026-12-15 10:00") \
            .replace("{{project}}", "p").replace("{{waives}}", "no")
        path.write_text(text + ("\nended: 2026-12-15 12:00: user\n" if ended else ""))
        return path

    def section(self, name):
        text = self.path.read_text()
        return text.split(f"## {name}\n", 1)[1].split("\n## ", 1)[0].strip().splitlines()

    def assertRecent(self, stamp):
        self.assertLess(abs(datetime.datetime.now() - datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M")),
                        datetime.timedelta(minutes=2))

    def test_each_event_lands_last_in_run_log(self):
        for event in board.RUN_EVENTS:
            self.assertEqual((run(self.ws, "append", "p/001", event).returncode), 0)
        log = board.grants(self.ws)[0]["log"]
        self.assertEqual([(ref, e) for _, ref, e in log], [("p/001", e) for e in board.RUN_EVENTS])
        for stamp, _, _ in log:
            self.assertRecent(stamp)
        lines = self.section("Run log")
        self.assertTrue(lines[0].startswith("<!--"))
        self.assertEqual(lines[1:], [f"- {s}: {r} {e}" for s, r, e in log])
        self.assertEqual(self.section("Ended"), ["<!-- ended: YYYY-MM-DD HH:MM: <reason> -->"])

    def test_refusals_exit_2_writing_nothing(self):
        before = self.path.read_bytes()
        cases = [("p/001", e) for e in ("done", "Started", "advanced ", "")] + \
                [(s, "started") for s in ("p/01", "p", "p/abc", "/001", "p/001/x", "p q/001", "p/0001x")] + \
                [("q/001", "started")]
        for scope, event in cases:
            with self.subTest(scope=scope, event=event):
                out = run(self.ws, "append", scope, event)
                self.assertEqual((out.returncode, out.stdout), (2, ""))
                self.assertTrue(out.stderr)
        for reason in ("", "  ", "a\nb"):
            with self.subTest(reason=reason):
                self.assertEqual(run(self.ws, "end", reason).returncode, 2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(run(self.ws, "append", "p/0001", "started").returncode, 0)

    def test_no_active_grant_exits_3(self):
        self.path.unlink()
        ended = self.write("2026-12-14-old", ended=True)
        before = ended.read_bytes()
        for args in (("append", "p/001", "started"), ("end", "user")):
            with self.subTest(args=args):
                out = run(self.ws, *args)
                self.assertEqual((out.returncode, out.stdout), (3, ""))
                self.assertTrue(out.stderr)
        self.assertEqual(ended.read_bytes(), before)
        ended.unlink()
        (self.ws / "grants").rmdir()
        self.assertEqual(run(self.ws, "append", "p/001", "started").returncode, 3)

    def test_ended_gained_before_the_lock_exits_3(self):
        real = reserve_id.workspace_lock

        @contextlib.contextmanager
        def lock_after_end(workspace, wait=None):
            self.path.write_text(self.path.read_text() + "ended: 2026-12-15 12:00: user\n")
            with real(workspace, wait):
                yield

        for args in (["append", "p/001", "started"], ["end", "done"]):
            with self.subTest(args=args):
                self.path = self.write("2026-12-15-run")
                with mock.patch.object(reserve_id, "workspace_lock", lock_after_end), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(grant.main([*args, "--workspace", str(self.ws)]), 3)
                self.assertEqual(self.section("Run log"), ["<!-- - YYYY-MM-DD HH:MM: <project>/<id> "
                                                           "<advanced|closed|parked|started|blocked|failed> -->"])
                self.assertEqual(self.section("Ended")[1:], ["ended: 2026-12-15 12:00: user"])

    def test_end_writes_ended_under_ended(self):
        self.assertEqual(run(self.ws, "end", " run stop: 3 blocked or failed in a row ").returncode, 0)
        lines = self.section("Ended")
        self.assertEqual(len(lines), 2)
        stamp, reason = lines[1][len("ended: "):].split(": ", 1)
        self.assertRecent(stamp)
        self.assertEqual(reason, "run stop: 3 blocked or failed in a row")
        self.assertEqual(board.grants(self.ws), [])
        self.assertEqual(board.grants(self.ws, include_ended=True)[0]["reason"], reason)
        self.assertEqual(run(self.ws, "end", "again").returncode, 3)

    def test_missing_sections_are_added(self):
        self.path.write_text("# Grant\n\n## Start\n2026-12-15 10:00\n\n## Projects\n- p\n")
        self.assertEqual(run(self.ws, "append", "p/001", "started").returncode, 0)
        self.assertEqual([e for _, _, e in board.grants(self.ws)[0]["log"]], ["started"])
        self.assertEqual(run(self.ws, "end", "user").returncode, 0)
        self.assertEqual(board.grants(self.ws), [])
        self.assertEqual(board.grants(self.ws, include_ended=True)[0]["reason"], "user")

    def test_writes_the_newest_active_grant(self):
        old = self.write("2026-12-14-old", self.path.read_text().replace("2026-12-15 10:00", "2026-12-14 10:00"))
        before = old.read_bytes()
        self.assertEqual(run(self.ws, "append", "p/001", "started").returncode, 0)
        self.assertEqual(old.read_bytes(), before)
        self.assertEqual(len(board.grants(self.ws)[0]["log"]), 1)

    def test_concurrent_appends_all_land(self):
        loop = (f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import grant\n"
                "for n in range(25): assert grant.main(['append', f'p/{sys.argv[1]}{n:02}', 'advanced', "
                f"'--workspace', {str(self.ws)!r}]) == 0")
        procs = [subprocess.Popen(["python3", "-I", "-c", loop, str(w)]) for w in range(1, 5)]
        self.assertEqual([p.wait() for p in procs], [0] * 4)
        self.assertEqual(sorted(ref for _, ref, _ in board.grants(self.ws)[0]["log"]),
                         sorted(f"p/{w}{n:02}" for w in range(1, 5) for n in range(25)))
        self.assertEqual([p.name for p in (self.ws / "grants").iterdir()], [self.path.name])

    def test_end_racing_append_loses_neither_write(self):
        with reserve_id.workspace_lock(self.ws):
            append = subprocess.Popen(cli(self.ws, "append", "p/001", "closed"), stderr=subprocess.DEVNULL)
            time.sleep(0.3)
            end = subprocess.Popen(cli(self.ws, "end", "user"), stderr=subprocess.DEVNULL)
            time.sleep(0.3)
        self.assertEqual(end.wait(), 0)
        appended = append.wait()
        self.assertIn(appended, (0, 3))
        text = self.path.read_text()
        self.assertEqual(len(re.findall(r"^ended: ", text, re.M)), 1)
        self.assertEqual("p/001 closed" in text, appended == 0)
        self.assertEqual(len(board.grants(self.ws, include_ended=True)[0]["log"]), int(appended == 0))
        self.assertEqual([p.name for p in (self.ws / "grants").iterdir()], [self.path.name])


if __name__ == "__main__":
    unittest.main()
