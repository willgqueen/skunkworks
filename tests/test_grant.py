import contextlib
import datetime
import io
import json
import os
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
import sessions  # noqa: E402
import slots  # noqa: E402

SCRIPT = ROOT / "scripts/grant.py"
TEMPLATE = (ROOT / "templates/workspace/grant.md").read_text()


def cli(ws, *args):
    return ["python3", "-I", str(SCRIPT), *args, "--workspace", str(ws)]


def run(ws, *args, sid=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    return subprocess.run(cli(ws, *args), capture_output=True, text=True,
                          env={**env, "CLAUDE_CODE_SESSION_ID": sid} if sid is not None else env)


class GrantCase(unittest.TestCase):
    COMMENT = "<!-- The session in charge: <session id>, or <session id> (<name>); written by grant.py owner set, " \
              "also to take over. -->"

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

    def own(self, line):
        self.path.write_text(self.path.read_text().replace(self.COMMENT, f"{self.COMMENT}\n{line}"))

    def section(self, name):
        text = self.path.read_text()
        return text.split(f"## {name}\n", 1)[1].split("\n## ", 1)[0].strip().splitlines()

    def assertRecent(self, stamp):
        self.assertLess(abs(datetime.datetime.now() - datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M")),
                        datetime.timedelta(minutes=2))


class Grant(GrantCase):
    def setUp(self):
        super().setUp()
        self.own("hq")

    def test_each_event_lands_last_in_run_log(self):
        for event in board.RUN_EVENTS:
            self.assertEqual((run(self.ws, "append", "p/001", event, sid="hq").returncode), 0)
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
                [(s, "started") for s in ("p/01", "p", "p/abc", "/001", "p/001/x", "p q/001", "p/0001x")]
        for scope, event in cases:
            with self.subTest(scope=scope, event=event):
                out = run(self.ws, "append", scope, event, sid="hq")
                self.assertEqual((out.returncode, out.stdout), (2, ""))
                self.assertTrue(out.stderr)
        for reason in ("", "  ", "a\nb"):
            with self.subTest(reason=reason):
                self.assertEqual(run(self.ws, "end", reason, sid="hq").returncode, 2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(run(self.ws, "append", "p/0001", "started", sid="hq").returncode, 0)

    def test_a_scope_ending_in_a_newline_is_refused(self):
        before = self.path.read_bytes()
        self.assertEqual(run(self.ws, "append", "p/001\n", "failed", sid="hq").returncode, 2)
        self.assertEqual(self.path.read_bytes(), before)

    def test_no_active_grant_exits_3(self):
        self.path.unlink()
        ended = self.write("2026-12-14-old", ended=True)
        before = ended.read_bytes()
        for args in (("append", "p/001", "started"), ("end", "user")):
            with self.subTest(args=args):
                out = run(self.ws, *args, sid="hq")
                self.assertEqual((out.returncode, out.stdout), (3, ""))
                self.assertTrue(out.stderr)
        self.assertEqual(ended.read_bytes(), before)
        ended.unlink()
        (self.ws / "grants").rmdir()
        self.assertEqual(run(self.ws, "append", "p/001", "started", sid="hq").returncode, 3)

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
                self.own("hq")
                with mock.patch.object(reserve_id, "workspace_lock", lock_after_end), \
                        mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "hq"}), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(grant.main([*args, "--workspace", str(self.ws)]), 3)
                self.assertEqual(self.section("Run log"), ["<!-- - YYYY-MM-DD HH:MM: <project>/<id> "
                                                           "<advanced|closed|parked|started|blocked|failed> -->"])
                self.assertEqual(self.section("Ended")[1:], ["ended: 2026-12-15 12:00: user"])

    def test_end_writes_ended_under_ended(self):
        self.assertEqual(run(self.ws, "end", " run stop: 3 blocked or failed in a row ", sid="hq").returncode, 0)
        lines = self.section("Ended")
        self.assertEqual(len(lines), 2)
        stamp, reason = lines[1][len("ended: "):].split(": ", 1)
        self.assertRecent(stamp)
        self.assertEqual(reason, "run stop: 3 blocked or failed in a row")
        self.assertEqual(board.grants(self.ws), [])
        self.assertEqual(board.grants(self.ws, include_ended=True)[0]["reason"], reason)
        self.assertEqual(run(self.ws, "end", "again", sid="hq").returncode, 3)

    def test_missing_sections_are_added(self):
        self.path.write_text("# Grant\n\n## Start\n2026-12-15 10:00\n\n## Projects\n- p\n\n## Owner\nhq\n")
        self.assertEqual(run(self.ws, "append", "p/001", "started", sid="hq").returncode, 0)
        self.assertEqual([e for _, _, e in board.grants(self.ws)[0]["log"]], ["started"])
        self.assertEqual(run(self.ws, "end", "user", sid="hq").returncode, 0)
        self.assertEqual(board.grants(self.ws), [])
        self.assertEqual(board.grants(self.ws, include_ended=True)[0]["reason"], "user")

    def test_writes_the_newest_active_grant(self):
        old = self.write("2026-12-14-old", self.path.read_text().replace("2026-12-15 10:00", "2026-12-14 10:00"))
        before = old.read_bytes()
        self.assertEqual(run(self.ws, "append", "p/001", "started", sid="hq").returncode, 0)
        self.assertEqual(old.read_bytes(), before)
        self.assertEqual(len(board.grants(self.ws)[0]["log"]), 1)

    def test_concurrent_appends_all_land(self):
        loop = (f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import grant\n"
                "for n in range(25): assert grant.main(['append', f'p/{sys.argv[1]}{n:02}', 'advanced', "
                f"'--workspace', {str(self.ws)!r}]) == 0")
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "hq"}
        procs = [subprocess.Popen(["python3", "-I", "-c", loop, str(w)], env=env) for w in range(1, 5)]
        self.assertEqual([p.wait() for p in procs], [0] * 4)
        self.assertEqual(sorted(ref for _, ref, _ in board.grants(self.ws)[0]["log"]),
                         sorted(f"p/{w}{n:02}" for w in range(1, 5) for n in range(25)))
        self.assertEqual([p.name for p in (self.ws / "grants").iterdir()], [self.path.name])

    def test_end_racing_append_loses_neither_write(self):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "hq"}
        with reserve_id.workspace_lock(self.ws):
            append = subprocess.Popen(cli(self.ws, "append", "p/001", "closed"), stderr=subprocess.DEVNULL, env=env)
            time.sleep(0.3)
            end = subprocess.Popen(cli(self.ws, "end", "user"), stderr=subprocess.DEVNULL, env=env)
            time.sleep(0.3)
        self.assertEqual(end.wait(), 0)
        appended = append.wait()
        self.assertIn(appended, (0, 3))
        text = self.path.read_text()
        self.assertEqual(len(re.findall(r"^ended: ", text, re.M)), 1)
        self.assertEqual("p/001 closed" in text, appended == 0)
        self.assertEqual(len(board.grants(self.ws, include_ended=True)[0]["log"]), int(appended == 0))
        self.assertEqual([p.name for p in (self.ws / "grants").iterdir()], [self.path.name])


class Owner(GrantCase):
    def session(self, sid, name=None, beat=None, stale=False):
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2 if stale else 0)
        sessions.start(sid, "/w", name=name, now=at, workspace=self.ws)
        if beat:
            sessions.beat(sid, name=beat, now=at, workspace=self.ws)

    def owner(self, sid):
        out = run(self.ws, "owner", sid=sid)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return out.stdout

    def test_set_writes_the_callers_id_and_name(self):
        self.session("a", name="alpha", beat="beta")
        self.session("b", beat="beta")
        self.session("c", beat="c")
        for sid, line in (("a", "a (alpha)"), ("b", "b (beta)"), ("c", "c"), ("d", "d")):
            with self.subTest(sid=sid):
                self.path = self.write("2026-12-15-run")
                self.assertEqual(run(self.ws, "owner", "set", sid=sid).returncode, 0)
                self.assertEqual(self.section("Owner"), [self.COMMENT, line])
                self.assertEqual(board.grants(self.ws)[0]["owner"], {"id": sid, "name": line[3:-1] or None})
                self.assertEqual(self.owner(sid), "mine\n")
        self.path = self.write("2026-12-15-run")
        base = self.path.read_text()
        self.own("a (alpha)")
        self.session("a", name="alpha  two")
        self.assertEqual(run(self.ws, "owner", "set", sid="a").returncode, 0)
        self.assertEqual(self.path.read_text(), base.replace(f"{self.COMMENT}\n", f"{self.COMMENT}\na (alpha two)\n"))

    def test_any_session_name_keeps_the_owner_one_readable_line(self):
        for name, kept in (("x <!-- y", "x y"), ("x --> y", "x y"), ("x <!-- y --> z", "x y z"), ("<!<!----", "<! --"),
                           ("x\n## Run log\r\ny", "x ## Run log y"), ("x\u2028y", "x y"), ("x) (y", "x) (y"),
                           ("<!---->", None)):
            with self.subTest(name=name):
                self.path = self.write("2026-12-15-run")
                self.session("a", name=name)
                self.assertEqual(run(self.ws, "owner", "set", sid="a").returncode, 0)
                self.assertEqual(self.owner("a"), "mine\n")
                self.assertEqual(run(self.ws, "append", "p/001", "failed", sid="a").returncode, 0)
                found = board.grants(self.ws)[0]
                self.assertEqual((found["owner"], [e for *_, e in found["log"]], found["unparsed"]),
                                 ({"id": "a", "name": kept}, ["failed"], []))

    def test_set_adds_a_missing_section_before_run_log(self):
        self.path.write_text(self.path.read_text().replace(f"## Owner\n{self.COMMENT}\n\n", ""))
        self.assertNotIn("## Owner", self.path.read_text())
        self.session("a", name="alpha")
        self.assertEqual(run(self.ws, "owner", "set", sid="a").returncode, 0)
        text = self.path.read_text()
        self.assertIn("no\n\n## Owner\na (alpha)\n\n## Run log\n", text)
        self.assertEqual(board.grants(self.ws)[0]["owner"], {"id": "a", "name": "alpha"})
        self.path.write_text("# Grant\n\n## Start\n2026-12-15 10:00\n\n## Projects\n- p\n")
        self.assertEqual(run(self.ws, "owner", "set", sid="a").returncode, 0)
        self.assertEqual(self.path.read_text(), "# Grant\n\n## Start\n2026-12-15 10:00\n\n## Projects\n- p\n\n"
                                                "## Owner\na (alpha)\n")

    def test_set_refused_while_another_fresh_session_owns_it(self):
        self.session("b", name="bravo")
        self.own("b (bravo)")
        before = self.path.read_bytes()
        out = run(self.ws, "owner", "set", sid="a")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("bravo", out.stderr)
        self.assertEqual(self.path.read_bytes(), before)

    def test_set_takes_over_a_stale_or_gone_owner(self):
        self.session("b", name="bravo", stale=True)
        self.session("a", name="alpha")
        for owner in ("b (bravo)", "gone"):
            with self.subTest(owner=owner):
                self.path = self.write("2026-12-15-run")
                self.own(owner)
                self.assertEqual(self.owner("a"), "none\n")
                self.assertEqual(run(self.ws, "owner", "set", sid="a").returncode, 0)
                self.assertEqual(self.section("Owner"), [self.COMMENT, "a (alpha)"])

    def test_set_refused_when_another_owner_lands_before_the_lock(self):
        self.session("b")
        real = reserve_id.workspace_lock

        @contextlib.contextmanager
        def lock_after_claim(workspace, wait=None):
            self.own("b")
            with real(workspace, wait):
                yield

        with mock.patch.object(reserve_id, "workspace_lock", lock_after_claim), \
                mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "a"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(grant.main(["owner", "set", "--workspace", str(self.ws)]), 1)
        self.assertEqual(self.section("Owner"), [self.COMMENT, "b"])

    def test_clear_by_the_owner_only(self):
        self.session("a", name="alpha")
        self.session("b", name="bravo", stale=True)
        self.own("a (alpha)")
        before = self.path.read_bytes()
        for sid in ("b", "c"):
            with self.subTest(sid=sid):
                out = run(self.ws, "owner", "clear", sid=sid)
                self.assertEqual((out.returncode, out.stdout), (1, ""))
                self.assertTrue(out.stderr)
                self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(run(self.ws, "owner", "clear", sid="a").returncode, 0)
        self.assertEqual(self.section("Owner"), [self.COMMENT])
        self.assertIsNone(board.grants(self.ws)[0]["owner"])
        self.assertEqual(self.owner("a"), "none\n")
        self.assertEqual(run(self.ws, "owner", "clear", sid="a").returncode, 1)

    def test_owner_reports_mine_other_or_none(self):
        self.session("a", name="alpha")
        self.session("b", beat="bravo")
        self.session("u")
        self.session("s", name="sierra", stale=True)
        self.assertEqual(self.owner("a"), "none\n")
        for line, sid, got in (("a (alpha)", "a", "mine"), ("a (alpha)", "b", "other alpha"),
                               ("b (bravo)", "a", "other bravo"), ("u", "a", "other u"), ("u", "u", "mine"),
                               ("s (sierra)", "a", "none"), ("s (sierra)", "s", "mine"), ("gone", "a", "none")):
            with self.subTest(line=line, sid=sid):
                self.path = self.write("2026-12-15-run")
                self.own(line)
                self.assertEqual(self.owner(sid), f"{got}\n")

    def test_bad_session_exits_2_and_no_grant_exits_3(self):
        self.session("a")
        self.own("a")
        before = self.path.read_bytes()
        for args in (("owner",), ("owner", "set"), ("owner", "clear"), ("append", "p/001", "closed"), ("end", "user")):
            for sid in (None, "", "-x", "a/b"):
                with self.subTest(args=args, sid=sid):
                    out = run(self.ws, *args, sid=sid)
                    self.assertEqual((out.returncode, out.stdout), (2, ""))
                    self.assertTrue(out.stderr)
            self.assertEqual(self.path.read_bytes(), before)
        self.path.write_text(self.path.read_text() + "ended: 2026-12-15 12:00: user\n")
        before = self.path.read_bytes()
        for args in (("owner",), ("owner", "set"), ("owner", "clear")):
            with self.subTest(args=args):
                out = run(self.ws, *args, sid="a")
                self.assertEqual((out.returncode, out.stdout), (3, ""))
                self.assertTrue(out.stderr)
        self.assertEqual(self.path.read_bytes(), before)


class Runs(unittest.TestCase):
    ORDERS = ({"a": 2, "b": 1}, {"a": 1, "b": 2})
    SEEN = {"in charge": 5, "silent": 120, "gone": None}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()

    def ago(self, **delta):
        return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**delta)

    def run_file(self, stem, *projects, hours=1.0, owner="", ended=False):
        start = self.ago(hours=hours).astimezone().strftime("%Y-%m-%d %H:%M")
        text = TEMPLATE.replace("{{words}}", "go on").replace("{{start}}", start).replace("{{waives}}", "no") \
            .replace("- {{project}}", "\n".join(f"- {p}" for p in projects)) \
            .replace(GrantCase.COMMENT, f"{GrantCase.COMMENT}\n{owner}".rstrip())
        (self.ws / f"grants/{stem}.md").write_text(
            text + (f"\nended: {start if ended is True else ended}: user\n" if ended else ""))

    def seen(self, sid, minutes=5):
        """Session sid last seen minutes ago; None removes it."""
        if minutes is None:
            return sessions._unlink(self.ws / f"sessions/{sid}.json")
        sessions.start(sid, "/w", now=self.ago(minutes=minutes), workspace=self.ws)

    def slots(self, **runs):
        (self.ws / "slots.json").write_text(json.dumps({"relaunches": {}, "renames": "on", "rows": {
            sid: {"project": "p", "number": 1, "name": "p-1 · 001 deliver", "item": "p/001",
                  "owner": {"id": "hq", "name": None}, "grant": run, "listed": True, "replaced": False, "ending": False}
            for sid, run in runs.items()}}))

    def cli(self, sid, *args):
        """(exit code, stdout, stderr) of the command run by session sid (None: no session id)."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
            if sid:
                os.environ["CLAUDE_CODE_SESSION_ID"] = sid
            code = grant.main([*args, "--workspace", str(self.ws)])
        return code, out.getvalue(), err.getvalue()

    def files(self):
        return {p.name: p.read_bytes() for p in (self.ws / "grants").iterdir()}

    def refused(self, code, sid, *args):
        """Runs the command, which must exit with code, writing nothing, and returns its stderr."""
        before = self.files()
        got, out, err = self.cli(sid, *args)
        self.assertEqual((got, out), (code, ""), err)
        self.assertTrue(err)
        self.assertEqual(self.files(), before)
        return err

    def written(self, sid, *args):
        """The stems of the runs the command, which must exit 0, wrote to."""
        before = self.files()
        code, out, err = self.cli(sid, *args)
        self.assertEqual((code, out, err), (0, "", ""))
        return [name[:-3] for name, data in sorted(self.files().items()) if data != before[name]]

    def owners(self):
        return {g["id"]: g["owner"] and g["owner"]["id"] for g in board.grants(self.ws)}


class SeveralRuns(Runs):
    def test_each_hq_and_its_slots_act_on_their_own_run(self):
        for hq in ("ha", "hb"):
            self.seen(hq)
        for hours in self.ORDERS:
            for hq, slot, own, project in (("ha", "sa", "a", "p"), ("hb", "sb", "b", "q")):
                with self.subTest(hours=hours, hq=hq):
                    self.run_file("a", "p", hours=hours["a"], owner="ha")
                    self.run_file("b", "q", hours=hours["b"], owner="hb")
                    self.slots(sa="a", sb="b")
                    self.assertEqual(self.cli(hq, "owner"), (0, "mine\n", ""))
                    self.assertEqual(self.cli(slot, "owner"), (0, f"other {hq}\n", ""))
                    self.assertEqual(self.written(hq, "append", f"{project}/001", "started"), [own])
                    self.assertEqual(self.written(slot, "append", f"{project}/001", "closed"), [own])
                    self.assertEqual(self.written(hq, "owner", "clear"), [own])
                    self.assertEqual(self.written(hq, "owner", "set"), [own])
                    self.assertEqual(self.written(hq, "end", "user"), [own])
                    self.assertEqual([g["id"] for g in board.grants(self.ws)], [{"a": "b", "b": "a"}[own]])

    def test_a_project_no_active_run_holds_has_no_active_run(self):
        self.seen("hq")
        self.run_file("a", "p", owner="hq")
        self.run_file("gone", "r", owner="hq", ended=True)
        for project in ("q", "r"):
            for args in (("append", f"{project}/001", "started"), ("end", "user", "--run", project),
                         ("owner", "--run", project), ("owner", "set", "--run", project),
                         ("owner", "clear", "--run", project)):
                with self.subTest(args=args):
                    self.assertIn(f"no active run for '{project}'", self.refused(3, "hq", *args))

    def test_run_names_another_sessions_run(self):
        for hq in ("ha", "hb"):
            self.seen(hq)
        self.run_file("a", "p", owner="ha", hours=2)
        self.run_file("b", "q", owner="hb")
        for sid in ("window", "hb"):
            for named in ("a", "p"):
                with self.subTest(sid=sid, named=named):
                    self.assertEqual(self.cli(sid, "owner", "--run", named), (0, "other ha\n", ""))
                    for args in (("end", "user"), ("owner", "set"), ("owner", "clear")):
                        self.assertIn("ha is in charge", self.refused(1, sid, *args, "--run", named))

    def test_several_runs_are_listed_never_guessed(self):
        for hq in ("ha", "hb"):
            self.seen(hq)
        self.run_file("a", "p", owner="ha", hours=2)
        self.assertEqual(self.cli("window", "owner"), (0, "other ha\n", ""))
        self.run_file("b", "q", owner="hb")
        listed = "several active runs: b (q), a (p); name a project or run id with --run"
        for args in (("owner",), ("owner", "clear"), ("end", "user")):
            with self.subTest(args=args):
                self.assertIn(listed, self.refused(2, "window", *args))
        self.run_file("b", "q", owner="ha")
        for args in (("owner",), ("owner", "set"), ("owner", "clear"), ("end", "user")):
            with self.subTest(args=args, owner="both"):
                self.assertIn(listed, self.refused(2, "ha", *args))
        self.assertEqual(self.written("ha", "end", "user", "--run", "a"), ["a"])
        self.assertEqual(self.written("ha", "end", "user"), ["b"])

    def test_former_owner_cannot_end_the_projects_new_run(self):
        self.seen("hq")
        self.seen("new-hq")
        self.run_file("old", "p", owner="hq", ended=True, hours=2)
        self.assertIn("no active run", self.refused(3, "hq", "end", "user"))
        self.run_file("new", "p", owner="new-hq")
        self.assertEqual(self.cli("hq", "owner"), (0, "other new-hq\n", ""))
        self.assertIn("new-hq is in charge", self.refused(1, "hq", "end", "user"))
        self.refused(1, "hq", "append", "p/001", "closed")

    def test_slot_of_an_ended_run_has_no_active_run_beside_its_projects_new_one(self):
        self.run_file("old", "p", owner="hq", ended=True, hours=2)
        self.run_file("new", "p", owner="hq")
        self.slots(s="old")
        sessions.claim("s", "p/001", workspace=self.ws)
        for args in (("append", "p/001", "closed"), ("owner",), ("end", "user"), ("owner", "clear")):
            with self.subTest(args=args):
                self.assertIn("no active run", self.refused(3, "s", *args))

    def test_events_in_a_shared_project_land_in_the_writers_run(self):
        self.slots(**{"old-slot": "old", "new-slot": "new"})
        sessions.claim("window", "p/002", workspace=self.ws)
        for projects in (("p",), ("p", "q")):
            for new_hours, window in ((1, "new"), (-1, "old")):
                self.run_file("old", *projects, hours=2, owner="old-hq")
                self.run_file("new", "p", hours=new_hours, owner="new-hq")
                for sid, item, expected in (("old-hq", "p/001", "old"), ("old-slot", "p/001", "old"),
                                            ("new-hq", "p/001", "new"), ("new-slot", "p/001", "new"),
                                            ("window", "p/002", window)):
                    with self.subTest(projects=projects, new_hours=new_hours, sid=sid):
                        self.assertEqual(self.written(sid, "append", item, "advanced"), [expected])
                self.assertEqual(self.written("old-hq", "end", "user"), ["old"])

    def test_a_window_holding_the_item_logs_beside_an_hq_in_charge(self):
        for hq in ("ha", "hb"):
            self.seen(hq)
        sessions.claim("window", "p/001", workspace=self.ws)
        for hours in self.ORDERS:
            with self.subTest(hours=hours):
                self.run_file("a", "p", hours=hours["a"], owner="ha")
                self.run_file("b", "q", hours=hours["b"], owner="hb")
                self.assertEqual(self.cli("window", "owner", "--run", "p"), (0, "other ha\n", ""))
                self.assertEqual(self.written("window", "append", "p/001", "advanced"), ["a"])

    def test_one_owner_of_both_overlapping_runs_logs_to_the_one_that_applies(self):
        self.run_file("old", "p", hours=2, owner="hq")
        for hours, expected in ((1, "new"), (-1, "old")):
            with self.subTest(hours=hours):
                self.run_file("new", "p", hours=hours, owner="hq")
                self.assertEqual(self.written("hq", "append", "p/001", "closed"), [expected])


class TakeOver(Runs):
    def test_takes_the_only_run_with_no_session_in_charge(self):
        self.seen("ha")
        for sid in ("window", "ha", "former"):
            for hours in self.ORDERS:
                for owner in ("", "gone"):
                    with self.subTest(sid=sid, hours=hours, owner=owner):
                        self.run_file("a", "p", owner="ha", hours=hours["a"])
                        self.run_file("b", "q", owner=owner, hours=hours["b"])
                        self.run_file("past", "p", owner="former", ended=True, hours=5)
                        self.assertEqual(self.written(sid, "owner", "set"), ["b"])
                        self.assertEqual(self.owners(), {"a": "ha", "b": sid})

    def test_several_free_runs_need_a_name(self):
        for owner in ("", "gone"):
            with self.subTest(owner=owner):
                self.run_file("a", "p", hours=2, owner=owner)
                self.run_file("b", "p", owner=owner)
                self.assertIn("several active runs: b (p), a (p)", self.refused(2, "window", "owner", "set"))
                self.assertEqual(self.written("window", "owner", "set", "--run", "a"), ["a"])

    def row_owners(self):
        rows = json.loads((self.ws / "slots.json").read_text())["rows"]
        return {sid: (r["owner"]["id"], r["owner"]["name"]) for sid, r in rows.items()}

    def test_makes_only_that_runs_slot_rows_the_new_owners(self):
        self.seen("window")
        sessions.start("named", "/w", name="second hq", workspace=self.ws)
        self.run_file("b", "q", owner="hb", hours=2)
        self.seen("hb")
        for sid, owner in (("window", ("window", None)), ("named", ("named", "second hq"))):
            with self.subTest(sid=sid):
                self.run_file("a", "p", owner="hq")
                self.slots(sa="a", s2="a", sb="b", left="old")
                self.assertEqual(self.written(sid, "owner", "set"), ["a"])
                self.assertEqual(self.row_owners(),
                                 {"sa": owner, "s2": owner, "sb": ("hq", None), "left": ("hq", None)})

    def test_refused_take_over_moves_no_rows(self):
        self.seen("ha")
        self.run_file("a", "p", owner="ha")
        self.slots(sa="a")
        before = (self.ws / "slots.json").read_bytes()
        self.refused(1, "window", "owner", "set")
        self.assertEqual((self.ws / "slots.json").read_bytes(), before)

    def test_goes_through_with_an_unreadable_slot_record_and_adopt_repairs_it(self):
        self.run_file("a", "p", owner="hq")
        (self.ws / "slots.json").write_text("{")
        code, out, err = self.cli("window", "owner", "set")
        self.assertEqual((code, out, self.owners()), (0, "", {"a": "window"}))
        self.assertRegex(err, r"slot rows weren't moved: unreadable slot record.*slots\.py adopt --run a")
        self.assertEqual((self.ws / "slots.json").read_text(), "{")
        self.slots(sa="a")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "window"}):
            self.assertEqual(slots.main(["adopt", "--run", "a", "--workspace", str(self.ws)]), 0)
        self.assertEqual(self.row_owners(), {"sa": ("window", None)})

    def test_racing_a_slot_write_keeps_both(self):
        self.run_file("b", "q", owner="hb", hours=2)
        self.seen("hb")
        slot_write = ["python3", "-I", str(ROOT / "scripts/slots.py"), "end", "all", "--workspace", str(self.ws)]
        for i in range(5):
            self.run_file("a", "p", owner="hq")
            self.slots(sa="a", sb="b")
            procs = [subprocess.Popen(args, env={**os.environ, "CLAUDE_CODE_SESSION_ID": sid}) for args, sid in
                     ((cli(self.ws, "owner", "set"), "window"), (slot_write, "hb"))]
            try:
                self.assertEqual([p.wait(30) for p in procs], [0, 0])
            finally:
                for p in procs:
                    p.kill()
            rows = json.loads((self.ws / "slots.json").read_text())["rows"]
            self.assertEqual({sid: (r["owner"]["id"], r["ending"]) for sid, r in rows.items()},
                             {"sa": ("window", False), "sb": ("hb", True)})

    def test_refused_while_every_run_has_a_session_in_charge(self):
        for hq in ("ha", "hb"):
            self.seen(hq)
        self.run_file("a", "p", owner="ha", hours=2)
        self.run_file("b", "q", owner="hb")
        err = self.refused(1, "window", "owner", "set")
        self.assertIn("run a: ha is in charge", err)
        self.assertIn("run b: hb is in charge", err)
        self.assertEqual(self.written("ha", "owner", "set"), [])
        self.assertEqual(self.owners(), {"a": "ha", "b": "hb"})


class End(Runs):
    def test_only_the_owner_ends_a_run(self):
        self.slots(slot="a")
        for state in ("in charge", "silent", "gone", "handed off"):
            for sid in ("hq", "slot", "window", None):
                with self.subTest(state=state, sid=sid):
                    self.run_file("a", "p", owner="hq")
                    self.seen("hq", self.SEEN.get(state, 5))
                    if state == "handed off":
                        self.assertEqual(self.written("hq", "owner", "clear"), ["a"])
                    if sid is None:
                        self.refused(2, sid, "end", "user")
                    elif sid == "hq" and state != "handed off":
                        self.assertEqual(self.written(sid, "end", "user"), ["a"])
                    else:
                        err = self.refused(1, sid, "end", "user")
                        self.assertIn("hq is in charge" if state == "in charge" else "take it over first", err)

    def test_ends_after_a_take_over(self):
        for state, minutes in self.SEEN.items():
            with self.subTest(state=state):
                self.run_file("a", "p", owner="hq")
                self.seen("hq", minutes)
                if state == "in charge":
                    self.assertIn("hq is in charge", self.refused(1, "window", "owner", "set"))
                    self.refused(1, "window", "end", "user")
                    continue
                self.assertEqual(self.written("window", "owner", "set"), ["a"])
                self.refused(1, "hq", "end", "user")
                self.assertEqual(self.written("window", "end", "user"), ["a"])

    def test_owner_is_checked_under_the_lock(self):
        real = reserve_id.workspace_lock

        @contextlib.contextmanager
        def lock_after_take_over(workspace, wait=None):
            self.run_file("a", "p", owner="other")
            with real(workspace, wait):
                yield

        for args in (("end", "user"), ("append", "p/001", "closed"), ("owner", "clear")):
            with self.subTest(args=args):
                self.run_file("a", "p", owner="hq")
                with mock.patch.object(reserve_id, "workspace_lock", lock_after_take_over):
                    code = self.cli("hq", *args)[0]
                g = board.grants(self.ws)[0]
                self.assertEqual((code, g["log"], g["owner"]["id"]), (1, [], "other"))


class Log(Runs):
    """Who may log to the run `a` of project p, started an hour ago and owned by hq."""

    ZONES = ("TST+9", "TST-9")

    def setUp(self):
        super().setUp()
        self.run_file("a", "p", owner="hq")

    def claim(self, sid, scope="p/001", minutes=30, **kw):
        self.assertEqual(sessions.claim(sid, scope, now=self.ago(minutes=minutes), workspace=self.ws, **kw)[0], 0)

    def release(self, sid, scope="p/001", minutes=20):
        sessions.release(sid, scope, now=self.ago(minutes=minutes), workspace=self.ws)

    def logged(self, sid, scope="p/001"):
        self.assertEqual(self.written(sid, "append", scope, "parked"), ["a"])

    def not_logged(self, sid, scope="p/001"):
        return self.refused(1, sid, "append", scope, "parked")

    def test_items_session_logs_from_its_claim_until_another_claims_it(self):
        self.not_logged("window")
        self.claim("window")
        self.logged("window")
        self.not_logged("window", "p/002")
        self.assertIn("p/001 is held by window", self.not_logged("other"))
        self.release("window")
        self.logged("window")
        self.not_logged("window", "p/002")
        self.not_logged("other")
        self.claim("other", minutes=10)
        self.assertIn("p/001 is held by other", self.not_logged("window"))
        self.release("other", minutes=5)
        self.logged("other")
        self.not_logged("window")

    def test_release_of_one_item_leaves_the_last_holder_of_another(self):
        self.claim("window")
        self.release("window")
        self.claim("other", "p/002", minutes=15)
        self.release("other", "p/002", minutes=10)
        self.logged("window")
        self.logged("other", "p/002")

    @contextlib.contextmanager
    def zone(self, tz):
        self.addCleanup(time.tzset)
        with self.subTest(tz=tz), mock.patch.dict(os.environ, {"TZ": tz}):
            time.tzset()
            yield

    def test_release_before_the_runs_start_doesnt_count(self):
        for tz in self.ZONES:
            with self.zone(tz):
                self.run_file("a", "p", owner="hq")
                self.claim("window", minutes=65)
                self.release("window", minutes=62)
                self.assertIn("not since the run's start", self.not_logged("window"))

    def test_release_in_the_runs_first_minute_counts(self):
        for tz in self.ZONES:
            with self.zone(tz):
                self.run_file("a", "p", owner="hq", hours=0)
                self.claim("window", minutes=0)
                self.release("window", minutes=0)
                self.logged("window")

    def test_claim_lost_without_a_release_doesnt_count(self):
        self.claim("window")
        self.seen("window", None)
        self.not_logged("window")

    def test_stale_other_holder_still_refuses_the_last_one(self):
        self.claim("window", minutes=50)
        self.release("window", minutes=45)
        path = self.ws / "sessions/quiet.json"
        path.write_text(json.dumps({"id": "quiet", "seen": self.ago(minutes=40).isoformat(), "projects": [],
                                    "items": [{"scope": "p/001", "phase": None}]}))
        self.assertTrue(next(s for s in sessions.read(self.ws) if s["id"] == "quiet")["stale"])
        self.not_logged("window")

    def test_slots_claim_released_by_hq_leaves_the_slot_the_last_holder(self):
        self.slots(slot="a")
        self.claim("slot")
        sessions.release_holder("hq", "slot", "p/001", now=self.ago(minutes=20), workspace=self.ws)
        (self.ws / "slots.json").unlink()
        self.assertEqual(self.written("hq", "owner", "clear"), ["a"])
        self.not_logged("hq")
        self.logged("slot")

    def test_slot_logs_only_to_its_own_run(self):
        self.run_file("b", "q", owner="hb")
        self.slots(slot="a")
        self.claim("slot", "q/001")
        self.logged("slot")
        self.assertIn("a doesn't hold q", self.refused(1, "slot", "append", "q/001", "parked"))

    def test_an_unreadable_slot_record_refuses_all_but_the_runs_owner(self):
        self.run_file("old", "p", owner="hq", ended=True, hours=2)
        self.run_file("b", "q", owner="hb")
        self.slots(slot="old")
        self.claim("slot")
        self.assertIn("no active run", self.refused(3, "slot", "append", "p/001", "parked"))
        for text, why in (("{", "unreadable slot record"), ("[]", "the slot record isn't")):
            (self.ws / "slots.json").write_text(text)
            for sid in ("slot", "hb"):
                with self.subTest(text=text, sid=sid):
                    self.assertIn(why, self.refused(2, sid, "append", "p/001", "parked"))
            self.logged("hq")
        (self.ws / "slots.json").unlink()
        self.logged("slot")

    def test_logs_with_no_session_in_charge(self):
        self.slots(slot="a")
        self.claim("window")
        self.assertEqual(self.written("hq", "owner", "clear"), ["a"])
        self.logged("window")
        self.logged("slot")

    def test_no_session_id_is_refused(self):
        self.refused(2, None, "append", "p/001", "parked")

    def test_limits_count_every_writer(self):
        self.slots(slot="a")
        record = self.ws / "slots.json"
        record.write_text(record.read_text().replace('"ending": false', '"ending": true'))
        self.claim("window")
        items = [{"project": "p", "id": "009", "status": "active", "waiting_on": "claude"}]
        fired = []
        for sid in ("hq", "slot", "window"):
            self.logged(sid)
            fired.append(board.run_stop(self.ws, board.grants(self.ws)[0], items, datetime.datetime.now()))
        self.assertEqual(fired, [None, None, "3 parked since the last advanced or closed"])


if __name__ == "__main__":
    unittest.main()
