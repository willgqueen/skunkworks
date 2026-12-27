import contextlib
import datetime
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import records  # noqa: E402
import reserve_id  # noqa: E402
import sessions  # noqa: E402

SCRIPT = ROOT / "scripts/sessions.py"
T0 = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
MIN = datetime.timedelta(minutes=1)
DAY = datetime.timedelta(days=1)
LIMITS = {"ttl": 30 * MIN, "beat": 60, "budget": 2000, "wait": 1, "end_wait": 0.25, "prune": DAY}
RACER = ("import sys, time; sys.path.insert(0, sys.argv[1]); import sessions; ws = sys.argv[3]; "
         "time.sleep(max(0, float(sys.argv[2]) - time.time()))\n")


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def start(self, sid, at, **kw):
        sessions.start(sid, "/w", now=at, workspace=self.ws, limits=LIMITS, **kw)

    def read(self, at):
        return {s["id"]: s for s in sessions.read(self.ws, now=at, limits=LIMITS)}

    def files(self):
        return sorted(p.name for p in self.dir.iterdir())

    def test_start_registers_then_refreshes_keeping_claims(self):
        self.start("a", T0)
        self.assertEqual(json.loads((self.dir / "a.json").read_text()),
                         {"id": "a", "started": T0.isoformat(), "projects": [], "items": [], "cwd": "/w",
                          "seen": T0.isoformat()})
        data = json.loads((self.dir / "a.json").read_text())
        (self.dir / "a.json").write_text(json.dumps({**data, "items": [{"scope": "p/001", "phase": "define"}]}))
        sessions.start("a", "/v", now=T0 + 5 * MIN, workspace=self.ws, limits=LIMITS)
        self.assertEqual(self.files(), ["a.json"])
        got = self.read(T0 + 5 * MIN)["a"]
        self.assertEqual((got["started"], got["seen"], got["cwd"], got["items"]),
                         (T0.isoformat(), (T0 + 5 * MIN).isoformat(), "/v", [{"scope": "p/001", "phase": "define"}]))

    def test_stale_past_ttl_from_the_newer_seen(self):
        self.start("a", T0)
        self.assertFalse(self.read(T0 + 30 * MIN)["a"]["stale"])
        self.assertTrue(self.read(T0 + 31 * MIN)["a"]["stale"])
        sessions.beat("a", now=T0 + 20 * MIN, workspace=self.ws)
        self.assertFalse(self.read(T0 + 50 * MIN)["a"]["stale"])
        self.assertTrue(self.read(T0 + 51 * MIN)["a"]["stale"])
        self.start("a", T0 + 40 * MIN)
        self.assertFalse(self.read(T0 + 70 * MIN)["a"]["stale"])
        self.assertTrue(self.read(T0 + 71 * MIN)["a"]["stale"])

    def test_end_removes_both_files(self):
        self.start("a", T0)
        sessions.beat("a", now=T0, workspace=self.ws)
        self.start("b", T0)
        sessions.end("a", workspace=self.ws)
        self.assertEqual(self.files(), ["b.json"])

    def test_end_with_the_lock_held_removes_without_it(self):
        self.start("a", T0)
        sessions.beat("a", now=T0, workspace=self.ws)
        with reserve_id.workspace_lock(self.ws):
            sessions.end("a", workspace=self.ws, wait=0.05)
        self.assertEqual(self.files(), [])

    def test_end_takes_the_lock_released_within_the_end_lock_wait(self):
        self.start("a", T0)
        sessions.beat("a", now=T0, workspace=self.ws)
        held, locked = threading.Event(), []

        def hold():
            with reserve_id.workspace_lock(self.ws):
                held.set()
                time.sleep(0.05)

        def unlink(*paths):
            try:
                with reserve_id.workspace_lock(self.ws, 0):
                    locked.append(False)
            except TimeoutError:
                locked.append(True)
            for path in paths:
                path.unlink()

        holder = threading.Thread(target=hold)
        holder.start()
        held.wait()
        began = time.monotonic()
        with mock.patch.object(sessions, "_unlink", unlink):
            sessions.end("a", workspace=self.ws)
        took = time.monotonic() - began
        holder.join()
        self.assertEqual(locked, [True])
        self.assertGreaterEqual(took, 0.03)
        self.assertLess(took, sessions.thresholds()["end_wait"])
        self.assertEqual(self.files(), [])

    def test_start_prunes_presence_older_than_a_day(self):
        self.start("old", T0)
        sessions.beat("old", now=T0, workspace=self.ws)
        self.start("beaten", T0)
        sessions.beat("beaten", now=T0 + 1 * MIN, workspace=self.ws)
        (self.dir / "corrupt.json").write_text("{")
        os.utime(self.dir / "corrupt.json", (T0.timestamp(), T0.timestamp()))
        self.start("new", T0 + DAY + MIN)
        self.assertEqual(self.files(), ["beaten.beat", "beaten.json", "new.json"])

    def test_start_prunes_orphan_beats_older_than_a_day(self):
        sessions.beat("gone", now=T0, workspace=self.ws)
        sessions.beat("recent", now=T0 + 2 * MIN, workspace=self.ws)
        self.start("new", T0 + DAY + MIN)
        self.assertEqual(self.files(), ["new.json", "recent.beat"])

    def test_rename_after_start_shows_new_name(self):
        self.start("a", T0, name="first")
        self.assertEqual(self.read(T0)["a"]["name"], "first")
        sessions.prompt("a", name="second", now=T0 + MIN, workspace=self.ws)
        self.assertEqual(self.read(T0 + MIN)["a"]["name"], "second")

    def test_missing_name_falls_back_to_id(self):
        self.start("a", T0)
        self.assertEqual(self.read(T0)["a"]["name"], "a")
        sessions.beat("a", now=T0 + MIN, workspace=self.ws)
        self.assertEqual(self.read(T0 + MIN)["a"]["name"], "a")

    def test_bad_session_id_writes_nothing(self):
        for sid in ("../x", "", ".a", None):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                self.start(sid, T0)
        self.assertFalse(self.dir.exists())

    def test_session_id_order(self):
        env = {"CLAUDE_CODE_SESSION_ID": "env"}
        self.assertEqual(sessions.session_id({"session_id": "hook"}, "arg", env), "hook")
        self.assertEqual(sessions.session_id({}, "arg", env), "arg")
        self.assertEqual(sessions.session_id(None, None, env), "env")

    def test_title_from_input(self):
        self.assertEqual(sessions.title({"session_title": "skunkworks-073 board"}), "skunkworks-073 board")
        for hook in ({}, {"session_title": ""}, {"session_title": 3}, None):
            self.assertIsNone(sessions.title(hook))

    def test_cli_start_and_end(self):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}

        def run(*args):
            return subprocess.run(["python3", "-I", str(SCRIPT), *args, "--workspace", str(self.ws)],
                                  input="", capture_output=True, text=True, env=env)

        out = run("start", "--session", "a")
        self.assertEqual((out.returncode, self.files()), (0, ["a.json"]))
        self.assertEqual(run("end", "--session", "a").returncode, 0)
        self.assertEqual(self.files(), [])
        self.assertEqual((run("start").returncode, self.files()), (0, []))


class Claims(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def claim(self, sid, scope, at, **kw):
        return sessions.claim(sid, scope, now=at, workspace=self.ws, limits=LIMITS, **kw)

    def held(self, sid):
        data = json.loads((self.dir / f"{sid}.json").read_text())
        return data["projects"], data["items"]

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        out = subprocess.run(["python3", "-I", str(SCRIPT), *args, "--workspace", str(self.ws)],
                             capture_output=True, text=True, env=env)
        return out.returncode, out.stdout

    def race(self, *snippets):
        at = str(time.time() + 0.5)
        procs = [subprocess.Popen(["python3", "-I", "-c", RACER + code, str(ROOT / "scripts"), at, str(self.ws)],
                                  stdout=subprocess.DEVNULL) for code in snippets]
        return [p.wait() for p in procs]

    def test_refused_stale_and_taken_over(self):
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        for scope, item in (("p", []), ("p/001", [{"scope": "p/001", "phase": None}])):
            with self.subTest(scope=scope):
                self.assertEqual(self.claim("a", scope, T0), (0, []))
                code, holders = self.claim("b", scope, T0 + 30 * MIN)
                self.assertEqual((code, [h["name"] for h in holders]), (3, ["alice"]))
                code, holders = self.claim("b", scope, T0 + 31 * MIN)
                self.assertEqual((code, [h["id"] for h in holders]), (4, ["a"]))
                self.assertTrue(sessions._holds(json.loads((self.dir / "a.json").read_text()), scope))
                code, holders = self.claim("b", scope, T0 + 31 * MIN, take_over=True)
                self.assertEqual((code, [h["id"] for h in holders]), (0, ["a"]))
                self.assertEqual(self.held("a"), ([], []))
                self.assertEqual(self.held("b"), ([scope] if not item else [], item))
                sessions.release("b", scope, now=T0 + 31 * MIN, workspace=self.ws)

    def test_project_claim_refuses_project_but_not_its_items(self):
        self.claim("a", "p", T0)
        self.assertEqual(self.claim("b", "p/001", T0, phase="develop"), (0, []))
        self.assertEqual([h["id"] for h in self.claim("c", "p", T0)[1]], ["a"])
        self.assertEqual(self.held("a"), (["p"], []))
        self.assertEqual(self.held("b"), ([], [{"scope": "p/001", "phase": "develop"}]))

    def test_reclaim_keeps_one_entry_and_updates_phase(self):
        self.claim("a", "p/001", T0, phase="define")
        self.assertEqual(self.claim("a", "p/001", T0), (0, []))
        self.assertEqual(self.held("a")[1], [{"scope": "p/001", "phase": "define"}])
        self.claim("a", "p/001", T0, phase="develop")
        self.assertEqual(self.held("a")[1], [{"scope": "p/001", "phase": "develop"}])

    def test_release_drops_only_its_scope(self):
        self.claim("a", "p", T0)
        self.claim("a", "p/001", T0)
        sessions.release("a", "p/001", now=T0, workspace=self.ws)
        sessions.release("a", "p/002", now=T0, workspace=self.ws)
        self.assertEqual(self.held("a"), (["p"], []))
        self.assertEqual(self.claim("b", "p/001", T0), (0, []))

    def test_claim_and_release_set_seen(self):
        self.claim("a", "p/001", T0)
        data = json.loads((self.dir / "a.json").read_text())
        self.assertEqual((data["id"], data["started"], data["seen"]), ("a", T0.isoformat(), T0.isoformat()))
        self.claim("b", "p/001", T0 + 5 * MIN)
        self.assertEqual(json.loads((self.dir / "b.json").read_text())["seen"], (T0 + 5 * MIN).isoformat())
        self.claim("a", "p/002", T0 + 6 * MIN)
        self.assertEqual(json.loads((self.dir / "a.json").read_text())["seen"], (T0 + 6 * MIN).isoformat())
        sessions.release("a", "p/002", now=T0 + 7 * MIN, workspace=self.ws)
        data = json.loads((self.dir / "a.json").read_text())
        self.assertEqual((data["started"], data["seen"]), (T0.isoformat(), (T0 + 7 * MIN).isoformat()))

    def test_take_over_never_recreates_an_ended_holder(self):
        self.claim("a", "p/001", T0)
        real = sessions.read

        def read_then_end(*args, **kw):
            got = real(*args, **kw)
            (self.dir / "a.json").unlink()
            return got

        with mock.patch.object(sessions, "read", read_then_end):
            self.assertEqual(self.claim("b", "p/001", T0 + 31 * MIN, take_over=True)[0], 0)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["b.json"])

    def test_cli_exit_codes(self):
        past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        sessions.claim("old", "q/001", now=past, workspace=self.ws)
        self.assertEqual(self.cli("claim", "p/001", "--session", "a"), (0, "claimed p/001\n/rename p-001 <context>\n"))
        self.assertEqual(self.cli("claim", "p/001", "--session", "b"), (3, "p/001 is held by a\n"))
        self.assertEqual(self.cli("claim", "q/001", "--session", "b"),
                         (4, "q/001 is held by old, stale: --take-over takes it\n"))
        self.assertEqual(self.cli("claim", "q/001", "--session", "b", "--take-over", "--phase", "develop"),
                         (0, "claimed q/001, taken over from old\n/rename q-001 <context>\n"))
        self.assertEqual(self.held("b"), ([], [{"scope": "q/001", "phase": "develop"}]))
        self.assertEqual(self.cli("release", "q/001", "--session", "b"), (0, ""))
        self.assertEqual(self.held("b"), ([], []))
        for args in (("claim",), ("claim", "p/1"), ("claim", "../p"), ("release",)):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args, "--session", "c")[0], 2)

    def test_a_scope_or_session_id_ending_in_a_newline_exits_2_writing_nothing(self):
        for args in (("claim", "p/001\n", "--session", "a"), ("release", "p\n", "--session", "a"),
                     ("claim", "p/001", "--session", "a\n")):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args)[0], 2)
        for sid, scope in (("a", "p/001\n"), ("a\n", "p/001")):
            with self.subTest(sid=sid, scope=scope), self.assertRaises(ValueError):
                self.claim(sid, scope, T0)
        self.assertFalse(self.dir.exists())

    def test_rename_suggested_only_for_an_unnamed_item_claim(self):
        self.dir.mkdir()
        (self.dir / "named.json").write_text(json.dumps({"id": "named", "name": "skunkworks-073 board"}))
        sessions.beat("titled", name="Fix the login bug", workspace=self.ws)
        self.assertEqual(self.cli("claim", "p/001", "--session", "named"), (0, "claimed p/001\n"))
        self.assertEqual(self.cli("claim", "p/003", "--session", "titled"),
                         (0, "claimed p/003\n/rename p-003 <context>\n"))
        self.assertEqual(self.cli("claim", "p", "--session", "unnamed"), (0, "claimed p\n"))
        self.assertEqual(self.cli("claim", "p/002", "--session", "unnamed"),
                         (0, "claimed p/002\n/rename p-002 <context>\n"))

    def test_five_processes_claim_one_item(self):
        codes = self.race(*(f"sys.exit(sessions.main(['claim', 'p/001', '--session', 's{n}', '--workspace', ws]))"
                            for n in range(5)))
        self.assertEqual(sorted(codes), [0, 3, 3, 3, 3])
        holders = [s["id"] for s in sessions.read(self.ws) if sessions._holds(s, "p/001")]
        self.assertEqual(holders, [f"s{codes.index(0)}"])

    def test_beat_racing_claims_keeps_every_claim(self):
        codes = self.race("end = time.time() + 0.5\nwhile time.time() < end: sessions.beat('a', 'n', workspace=ws)",
                          "for n in range(1, 21): sessions.claim('a', f'p/{n:03}', workspace=ws)")
        self.assertEqual(codes, [0, 0])
        self.assertEqual([i["scope"] for i in self.held("a")[1]], [f"p/{n:03}" for n in range(1, 21)])
        self.assertEqual(json.loads((self.dir / "a.beat").read_text())["name"], "n")


class View(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def claim(self, sid, scope, at, phase=None):
        self.assertEqual(sessions.claim(sid, scope, phase, now=at, workspace=self.ws, limits=LIMITS)[0], 0)

    def custom_name(self, sid, name):
        path = self.dir / f"{sid}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "name": name}))

    def render(self, me, at, **kw):
        return sessions.render(self.ws, me, at, kw.pop("limits", LIMITS), **kw)

    def test_second_session_lists_the_first_with_name_claims_phase_and_age(self):
        self.claim("a", "p", T0)
        self.claim("a", "p/001", T0, "develop")
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        sessions.start("b", "/w", now=T0 + 5 * MIN, workspace=self.ws, limits=LIMITS)
        self.assertEqual(self.render("b", T0 + 5 * MIN),
                         "Sessions:\n- b (this session), seen 0m ago\n- alice, seen 5m ago\n  - project p\n"
                         "  - p/001 (develop)\nNotices:\n- p/001 · claim · a, 4m ago: claimed p/001 (develop)\n"
                         "- p · claim · a, 5m ago: claimed p")

    def test_session_past_the_ttl_is_marked_stale(self):
        self.claim("a", "p/001", T0, "define")
        sessions.start("b", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        self.assertIn("- a, seen 30m ago\n", self.render("b", T0 + 30 * MIN) + "\n")
        self.assertIn("- a, seen 31m ago, stale\n", self.render("b", T0 + 31 * MIN) + "\n")
        self.assertIn("- a, seen 2h ago, stale\n", self.render("b", T0 + 125 * MIN) + "\n")

    def test_item_inside_an_owned_project_is_listed_under_the_owner(self):
        self.claim("a", "p", T0)
        self.claim("b", "p/001", T0 + MIN, "define")
        self.claim("b", "q/002", T0 + MIN)
        self.assertEqual(self.render("c", T0 + 2 * MIN),
                         "Sessions:\n- b, seen 1m ago\n  - p/001 (define)\n  - q/002\n"
                         "- a, seen 2m ago\n  - project p\n    - p/001 (define) by b\nNotices:\n"
                         "- q/002 · claim · b, 0m ago: claimed q/002\n"
                         "- p/001 · claim · b, 1m ago: claimed p/001 (define)\n"
                         "- p · claim · a, 2m ago: claimed p")

    def test_this_session_first_then_most_recent(self):
        for sid, minute in (("me", 0), ("old", 1), ("new", 3), ("mid", 2)):
            sessions.start(sid, "/w", now=T0 + minute * MIN, workspace=self.ws, limits=LIMITS)
        names = [line[2:].split(",")[0] for line in self.render("me", T0 + 3 * MIN).splitlines()[1:]]
        self.assertEqual(names, ["me (this session)", "new", "mid", "old"])

    def test_cut_at_the_budget_with_more_and_its_command(self):
        for n in range(60):
            self.claim(f"s{n:02}", f"p/{n:03}", T0 + n * MIN // 60, "develop")
        self.claim("me", "q/001", T0)
        out = self.render("me", T0 + MIN)
        lines = out.splitlines()
        shown = sum(line.startswith("- ") for line in lines)
        self.assertLessEqual(len(out), 2000)
        self.assertGreater(len(out), 2000 - 60)
        self.assertEqual(lines[1], "- me (this session), seen 1m ago")
        self.assertEqual(lines[-2:], [f"+{61 - shown} more: python3 -I scripts/sessions.py view --all",
                                      "/rename q-001 <context>"])
        self.assertLess(shown, 61)
        tight = self.render("me", T0 + MIN, limits={**LIMITS, "budget": 50})
        self.assertLessEqual(len(tight), 50)

    def test_all_is_uncut(self):
        for n in range(60):
            self.claim(f"s{n:02}", f"p/{n:03}", T0, "develop")
        out = self.render("s00", T0, full=True)
        self.assertGreater(len(out), 2000)
        board, notes = out.split("\nNotices:\n")
        self.assertEqual(sum(line.startswith("- ") for line in board.splitlines()), 60)
        self.assertEqual(sum(line.startswith("- ") for line in notes.splitlines()), 60)
        self.assertNotIn("more:", out)

    def test_others_leaves_this_session_out(self):
        self.claim("me", "p/001", T0 + 40 * MIN)
        self.claim("fresh", "p/002", T0 + 30 * MIN, "deliver")
        self.claim("gone", "q", T0)
        self.assertEqual(self.render("me", T0 + 40 * MIN, others=True),
                         "Other sessions:\n- fresh, seen 10m ago\n  - p/002 (deliver)\n"
                         "- gone, seen 40m ago, stale\n  - project q")

    def test_others_prints_nothing_without_another_session(self):
        self.assertEqual(self.render("me", T0, others=True), "")
        self.claim("me", "p/001", T0)
        self.assertEqual(self.render("me", T0, others=True), "")

    def test_name_is_custom_name_else_status_line_name_else_id(self):
        for sid in ("a", "b", "c"):
            sessions.start(sid, "/w", now=T0, workspace=self.ws, limits=LIMITS)
        self.custom_name("a", "custom")
        sessions.beat("a", name="status", now=T0, workspace=self.ws)
        sessions.beat("b", name="status", now=T0, workspace=self.ws)
        self.assertEqual(self.render("z", T0).splitlines()[1:],
                         ["- custom, seen 0m ago", "- status, seen 0m ago", "- c, seen 0m ago"])

    def test_rename_suggested_for_the_first_item_without_a_custom_name(self):
        self.claim("me", "p", T0)
        self.assertNotIn("/rename", self.render("me", T0))
        self.claim("me", "p/002", T0)
        self.claim("me", "p/001", T0)
        sessions.beat("me", name="Fix the login bug", now=T0, workspace=self.ws)
        self.assertEqual(self.render("me", T0).splitlines()[-1], "/rename p-002 <context>")
        self.custom_name("me", "p-002 board")
        self.assertNotIn("/rename", self.render("me", T0))

    def test_cli_view(self):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}

        def run(*args):
            out = subprocess.run(["python3", "-I", str(SCRIPT), *args, "--workspace", str(self.ws)],
                                 capture_output=True, text=True, env=env)
            return out.returncode, out.stdout

        self.assertEqual(run("view", "--session", "a", "--others"), (0, ""))
        for n in range(60):
            sessions.claim(f"s{n:02}", f"p/{n:03}", "develop", workspace=self.ws)
        code, out = run("view", "--session", "s00")
        self.assertEqual((code, out.splitlines()[1][:20]), (0, "- s00 (this session)"))
        self.assertIn("more: python3 -I scripts/sessions.py view --all\n", out)
        code, out = run("view", "--session", "s00", "--all", "--others")
        self.assertEqual((code, out.count("\n- ")), (0, 59))
        self.assertNotIn("s00", out)
        self.assertEqual(run("view", "p", "--session", "s00")[0], 2)


class Hooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def hook(self, command, stdin, *args, ws=None):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        began = time.monotonic()
        out = subprocess.run(["python3", "-I", str(SCRIPT), command, *args, "--workspace", str(ws or self.ws)],
                             input=stdin, capture_output=True, text=True, env=env, timeout=30)
        return out.returncode, out.stdout, time.monotonic() - began

    def assert_safe(self, command, result):
        code, out, _ = result
        self.assertEqual(code, 0)
        if out:
            self.assertEqual(command, "start")
            got = json.loads(out)["hookSpecificOutput"]
            self.assertEqual(got["hookEventName"], "SessionStart")
            self.assertTrue(got["additionalContext"].startswith("Sessions:\n"))

    def test_start_prints_the_view_as_context(self):
        sessions.claim("other", "p/001", "develop", workspace=self.ws)
        code, out, _ = self.hook("start", json.dumps({"session_id": "a", "cwd": "/w", "source": "startup",
                                                      "session_title": "mine"}))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "Sessions:\n- mine (this session), seen 0m ago\n- other, seen 0m ago\n"
                                 "  - p/001 (develop)\nNotices:\n"
                                 "- p/001 · claim · other, 0m ago: claimed p/001 (develop)"}})
        data = json.loads((self.dir / "a.json").read_text())
        self.assertEqual((data["cwd"], data["name"]), ("/w", "mine"))

    def test_prompt_writes_the_custom_name_so_a_rename_shows(self):
        self.hook("start", json.dumps({"session_id": "a", "cwd": "/w", "session_title": "first"}))
        self.assertEqual(self.hook("prompt", json.dumps({"session_id": "a", "cwd": "/w", "prompt": "hi",
                                                         "session_title": "second"}))[:2], (0, ""))
        self.assertEqual(sessions.read(self.ws)[0]["name"], "second")
        before = json.loads((self.dir / "a.json").read_text())["seen"]
        self.hook("prompt", json.dumps({"session_id": "a", "cwd": "/w", "prompt": "hi"}))
        data = json.loads((self.dir / "a.json").read_text())
        self.assertEqual(data["name"], "second")
        self.assertGreater(data["seen"], before)

    def test_end_removes_the_sessions_files(self):
        self.hook("start", json.dumps({"session_id": "a", "cwd": "/w"}))
        sessions.beat("a", workspace=self.ws)
        self.assertEqual(self.hook("end", json.dumps({"session_id": "a", "reason": "exit"}))[:2], (0, ""))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_missing_or_corrupt_files_and_bad_input_exit_0_with_valid_output(self):
        good = json.dumps({"session_id": "a", "cwd": "/w"})
        corrupt = {"a.json": "{", "a.beat": "not json", "b.json": "[]", "b.beat": "{", "c.json": '{"id": 3}'}
        for command in sessions.HOOKS:
            for case, files, stdin, args in (
                    ("no sessions folder", None, good, ()),
                    ("corrupt presence and beats", corrupt, good, ()),
                    ("sessions is a file", "file", good, ()),
                    ("missing workspace", "gone", good, ()),
                    ("stray scope", None, good, ("p",)),
                    *((f"bad stdin {raw!r}", None, raw, ()) for raw in
                      ("", "not json", "[]", '"x"', '{"session_id": 3}', '{"session_id": "../x"}')),
                    ("no id", None, json.dumps({"cwd": "/w"}), ())):
                with self.subTest(command=command, case=case), tempfile.TemporaryDirectory() as tmp:
                    ws = pathlib.Path(tmp)
                    if files == "file":
                        (ws / "sessions").write_text("x")
                    elif files == "gone":
                        ws = ws / "gone"
                    elif files:
                        (ws / "sessions").mkdir()
                        for name, text in files.items():
                            (ws / "sessions" / name).write_text(text)
                    result = self.hook(command, stdin, *args, ws=ws)
                    self.assert_safe(command, result)
                    if files in ("file", "gone") or stdin != good or args:
                        self.assertEqual(result[1], "")
                    if files == "gone":
                        self.assertFalse(ws.exists())

    def test_held_lock_returns_within_the_wait_printing_nothing_and_end_after_the_end_lock_wait(self):
        limits = sessions.thresholds()
        for command in (c for c in sessions.HOOKS if c != "tool"):
            with self.subTest(command=command):
                sessions.start("a", "/w", workspace=self.ws)
                sessions.beat("a", workspace=self.ws)
                before = (self.dir / "a.json").read_text()
                with reserve_id.workspace_lock(self.ws):
                    code, out, took = self.hook(command, json.dumps({"session_id": "a", "cwd": "/v",
                                                                     "session_title": "new"}))
                self.assertEqual((code, out), (0, ""))
                if command == "end":
                    self.assertGreaterEqual(took, limits["end_wait"] * 0.9)
                    self.assertLess(took, 1.0)
                    self.assertEqual(list(self.dir.iterdir()), [])
                else:
                    self.assertGreaterEqual(took, limits["wait"] * 0.9)
                    self.assertLess(took, limits["wait"] + 1.5)
                    self.assertEqual((self.dir / "a.json").read_text(), before)


class Tool(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"
        self.dir.mkdir()
        self.path = self.dir / "a.beat"

    def hook(self, data, ws=None):
        return Hooks.hook(self, "tool", json.dumps(data), ws=ws)

    def call(self, **kw):
        return {"session_id": "a", "cwd": "/w", "hook_event_name": "PostToolUse", "tool_name": "Bash",
                "tool_input": {"command": "ls"}, "tool_response": {"stdout": ""}, **kw}

    def age(self, seconds):
        at = time.time() - seconds
        os.utime(self.path, (at, at))

    def seen(self):
        return json.loads(self.path.read_text())["seen"]

    def test_own_subagent_and_failed_calls_beat(self):
        for case, data in (("own", self.call()),
                           ("subagent", self.call(agent_id="sub-1", agent_type="researcher")),
                           ("failed", {**self.call(hook_event_name="PostToolUseFailure", error="exit 1"),
                                       "tool_response": None})):
            with self.subTest(case=case):
                self.path.unlink(missing_ok=True)
                self.assertEqual(self.hook(data)[:2], (0, ""))
                self.assertEqual(sessions.read(self.ws), [])
                self.assertEqual(json.loads(self.path.read_text())["name"], None)
                self.assertLess(datetime.datetime.now(datetime.timezone.utc)
                                - datetime.datetime.fromisoformat(self.seen()), MIN)

    def test_beat_keeps_presence_fresh_past_the_ttl(self):
        sessions.start("a", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        sessions.tool("a", now=T0 + 25 * MIN, workspace=self.ws, interval=60)
        self.assertFalse(sessions.read(self.ws, now=T0 + 40 * MIN, limits=LIMITS)[0]["stale"])

    def test_writes_only_after_the_interval(self):
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        self.age(59)
        sessions.tool("a", workspace=self.ws, interval=60)
        self.assertEqual(self.seen(), T0.isoformat())
        self.age(61)
        sessions.tool("a", workspace=self.ws, interval=60)
        self.assertNotEqual(self.seen(), T0.isoformat())

    def test_keeps_the_beat_name(self):
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        self.age(120)
        self.assertEqual(self.hook(self.call())[:2], (0, ""))
        self.assertEqual(json.loads(self.path.read_text())["name"], "alice")
        self.assertNotEqual(self.seen(), T0.isoformat())

    def test_creates_a_missing_beat(self):
        sessions.tool("a", now=T0, workspace=self.ws)
        self.assertEqual(json.loads(self.path.read_text()), {"seen": T0.isoformat(), "name": None})

    def test_no_sessions_folder_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            self.assertEqual(self.hook(self.call(), ws=ws)[:2], (0, ""))
            self.assertEqual(list(ws.iterdir()), [])

    def test_stale_after_the_ttl_with_no_calls(self):
        sessions.start("a", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        sessions.tool("a", now=T0 + MIN, workspace=self.ws, interval=60)
        self.assertFalse(sessions.read(self.ws, now=T0 + 31 * MIN, limits=LIMITS)[0]["stale"])
        self.assertTrue(sessions.read(self.ws, now=T0 + 32 * MIN, limits=LIMITS)[0]["stale"])

    def test_held_lock_beats_at_once(self):
        with reserve_id.workspace_lock(self.ws):
            code, out, took = self.hook(self.call())
        self.assertEqual((code, out), (0, ""))
        self.assertLess(took, sessions.thresholds()["wait"])
        self.assertTrue(self.path.exists())

    def test_hook_beat_is_fresh_on_the_board(self):
        sessions.start("a", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        self.assertEqual(self.hook(self.call())[:2], (0, ""))
        got = sessions.read(self.ws, limits=LIMITS)[0]
        self.assertFalse(got["stale"])
        self.assertEqual(got["seen"], self.seen())

    def test_hook_takes_session_and_workspace_flags(self):
        args = ["python3", "-I", str(SCRIPT), "tool", "--session", "a", f"--workspace={self.ws}"]
        out = subprocess.run(args, input="{}", capture_output=True, text=True, timeout=30)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertTrue(self.path.exists())

    def test_hook_skips_the_heavy_imports(self):
        out = subprocess.run(["python3", "-I", "-X", "importtime", str(SCRIPT), "tool", "--workspace", str(self.ws)],
                             input=json.dumps(self.call()), capture_output=True, text=True, timeout=30)
        loaded = {line.split("|")[-1].strip() for line in out.stderr.splitlines()}
        self.assertTrue(self.path.exists())
        self.assertFalse(loaded & {"argparse", "datetime", "pathlib", "tempfile", "board", "records", "reserve_id"})

    def test_beat_interval_matches_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            for text in ("- **Sessions:** stale after **30** minutes (claim TTL); beats every **1,5** seconds "
                         "(beat interval); views fit in **2,000** characters (view budget).\n",
                         "- **Sessions:** beats every **0.5** seconds (beat interval).\n",
                         "- **Sessions:** stale after **30** minutes (claim TTL).\n",
                         "- beats every **90** seconds (beat interval).\n", None):
                with self.subTest(text=text):
                    path.unlink(missing_ok=True)
                    if text:
                        path.write_text(text)
                    self.assertEqual(sessions.beat_interval(path), sessions.thresholds(path)["beat"])
        self.assertEqual(sessions.beat_interval(sessions.CRITERIA), sessions.thresholds()["beat"])

    def test_find_workspace_matches_board(self):
        import board
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve() / "a/b"
            root.mkdir(parents=True)
            for made in (None, "a/workspace/projects", "a/b/workspace/projects"):
                with self.subTest(made=made):
                    if made:
                        (pathlib.Path(tmp).resolve() / made).mkdir(parents=True)
                    self.assertEqual(sessions.find_workspace(str(root)), str(board.find_workspace(root)))

    def test_valid_id(self):
        for sid in ("a", "A-1_b", "0"):
            self.assertTrue(sessions.valid_id(sid), sid)
        for sid in ("", "_a", "-a", "../x", "a b", "a.b", "\u00e9", "a\n", 3, None):
            self.assertFalse(sessions.valid_id(sid), sid)

    def test_failed_write_exits_0_printing_nothing(self):
        self.dir.chmod(0o500)
        self.addCleanup(self.dir.chmod, 0o700)
        self.assertEqual(self.hook(self.call())[:2], (0, ""))
        self.assertEqual(list(self.dir.iterdir()), [])


class Handoffs(unittest.TestCase):
    race = Claims.race

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions/handoffs"

    def write(self, sid, scope, body="next\n", at=T0):
        return sessions.write_handoff(sid, scope, body, now=at, workspace=self.ws)

    def cli(self, *args, stdin=""):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        out = subprocess.run(["python3", "-I", str(SCRIPT), "handoff", *args, "--workspace", str(self.ws)],
                             input=stdin, capture_output=True, text=True, env=env)
        return out.returncode, out.stdout

    def tree(self):
        return sorted((str(p.relative_to(self.ws)), p.read_bytes() if p.is_file() else None, p.stat().st_mtime)
                      for p in self.ws.rglob("*") if p.name != ".lock")

    def test_writes_in_one_second_keep_every_body(self):
        names = [self.write(sid, scope, body) for sid, scope, body in
                 (("a", "p/001", "one\n"), ("b", "p/001", "two\n"), ("a", "p/001", "three\n"), ("a", "p", "four\n"))]
        self.assertEqual(names, ["20261220T120000Z-p-001.md", "20261220T120000Z-p-001-2.md",
                                 "20261220T120000Z-p-001-3.md", "20261220T120000Z-p.md"])
        self.assertEqual((self.dir / names[1]).read_text(),
                         "---\nscope: p/001\nfrom: b\nat: 2026-12-20T12:00:00+00:00\n---\ntwo\n")
        self.assertEqual(sorted(h["body"] for h in sessions.handoffs(self.ws, scope="p/001")),
                         ["four\n", "one\n", "three\n", "two\n"])

    def test_cli_write_prints_the_new_file_name(self):
        code, out = self.cli("write", "--scope", "p/001", "--session", "a", stdin="## Next\n1. go\n")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^\d{8}T\d{6}Z-p-001\.md\n$")
        self.assertEqual([(h["file"], h["from"], h["body"]) for h in sessions.handoffs(self.ws)],
                         [(out.strip(), "a", "## Next\n1. go\n")])

    def test_list_matches_the_scope_else_the_claims_else_all(self):
        scopes = ["p/001", "p/002", "q", "p", "all"]
        for n, scope in enumerate(scopes):
            self.write("w", scope, at=T0 + n * MIN)
        for case, scope, claims, want in (
                ("item scope", "p/001", [], ["p/001", "p", "all"]),
                ("project scope", "p", [], ["p/001", "p/002", "p", "all"]),
                ("claimed item", None, ["p/001"], ["p/001", "p", "all"]),
                ("claimed project", None, ["p"], ["p/001", "p/002", "p", "all"]),
                ("claimed item and other project", None, ["p/002", "q"], ["p/002", "q", "p", "all"]),
                ("no claims", None, [], scopes)):
            with self.subTest(case=case):
                me = case.replace(" ", "-")
                for claim in claims:
                    sessions.claim(me, claim, workspace=self.ws)
                self.assertEqual([h["scope"] for h in sessions.handoffs(self.ws, me, scope)], want)

    def test_a_given_scope_lists_only_its_matches_whatever_the_session_claims(self):
        for n, scope in enumerate(("p/002", "p/003", "p", "all", "q")):
            self.write("w", scope, at=T0 + n * MIN)
        sessions.claim("me", "p", workspace=self.ws)
        sessions.claim("me", "q/001", workspace=self.ws)
        want = ["p/003", "p", "all"]
        self.assertEqual([h["scope"] for h in sessions.handoffs(self.ws, "me", "p/003")], want)
        code, out = self.cli("list", "--scope", "p/003", "--session", "me")
        self.assertEqual((code, [line.split("\t")[1] for line in out.splitlines()]), (0, want))

    def test_a_write_after_a_take_in_the_same_second_gets_a_new_name_keeping_both_taken(self):
        first = self.write("a", "p/001", "one\n")
        sessions.take_handoff(first, now=T0, workspace=self.ws)
        second = self.write("a", "p/001", "two\n")
        self.assertEqual((first, second), ("20261220T120000Z-p-001.md", "20261220T120000Z-p-001-2.md"))
        sessions.take_handoff(second, now=T0, workspace=self.ws)
        self.assertEqual({(p.name, p.read_text().rsplit("---\n", 1)[1]) for p in (self.dir / "taken").iterdir()},
                         {(first, "one\n"), (second, "two\n")})

    def test_cli_list_prints_file_scope_from_and_at_leaving_out_taken(self):
        first, second = self.write("a", "p/001"), self.write("b", "p", at=T0 + MIN)
        sessions.take_handoff(first, workspace=self.ws)
        self.assertEqual(self.cli("list", "--session", "c"),
                         (0, f"{second}\tp\tb\t2026-12-20T12:01:00+00:00\n"))

    def test_take_prints_the_body_and_moves_it_to_taken_once(self):
        name = self.write("a", "p/001", "## Next\n1. go\n")
        self.assertEqual(sessions.take_handoff(name, now=T0 + 5 * MIN, workspace=self.ws), "## Next\n1. go\n")
        self.assertEqual((self.dir / "taken" / name).read_text(),
                         "---\nscope: p/001\nfrom: a\nat: 2026-12-20T12:00:00+00:00\n---\n## Next\n1. go\n")
        self.assertEqual((self.dir / "taken" / name).stat().st_mtime, (T0 + 5 * MIN).timestamp())
        self.assertFalse((self.dir / name).exists())
        self.assertIsNone(sessions.take_handoff(name, workspace=self.ws))
        other = self.write("a", "p")
        self.assertEqual(self.cli("take", other), (0, "next\n"))
        self.assertEqual(self.cli("take", other), (3, ""))
        self.assertEqual(self.cli("take", "missing.md"), (3, ""))

    def test_five_processes_take_one_handoff(self):
        name = self.write("a", "p/001")
        codes = self.race(*(f"sys.exit(sessions.main(['handoff', 'take', {name!r}, '--workspace', ws]))"
                            for _ in range(5)))
        self.assertEqual(sorted(codes), [0, 3, 3, 3, 3])
        self.assertEqual([p.name for p in (self.dir / "taken").iterdir()], [name])

    def test_bad_arguments_exit_2_writing_and_moving_nothing(self):
        taken, waiting = self.write("a", "p/001"), self.write("a", "p/002")
        sessions.take_handoff(taken, workspace=self.ws)
        before = self.tree()
        body = {"stdin": "next\n"}
        for case, args, kw in (
                ("malformed scope", ("write", "--scope", "p/1", "--session", "a"), body),
                ("path scope", ("write", "--scope", "../p", "--session", "a"), body),
                ("all with an item", ("write", "--scope", "all/001", "--session", "a"), body),
                ("no scope", ("write", "--session", "a"), body),
                ("empty body", ("write", "--scope", "p", "--session", "a"), {"stdin": ""}),
                ("whitespace body", ("write", "--scope", "p", "--session", "a"), {"stdin": " \n\t\n"}),
                ("missing session", ("write", "--scope", "p"), body),
                ("bad session", ("write", "--scope", "p", "--session", "../x"), body),
                ("list bad scope", ("list", "--scope", "all/001", "--session", "a"), {}),
                ("take with a slash", ("take", f"taken/{taken}"), {}),
                ("take with dots", ("take", f"..{waiting}"), {}),
                ("take a parent path", ("take", f"../handoffs/{waiting}"), {}),
                ("take with no name", ("take",), {})):
            with self.subTest(case=case):
                self.assertEqual(self.cli(*args, **kw)[0], 2)
                self.assertEqual(self.tree(), before)

    def test_a_scope_or_session_id_ending_in_a_newline_exits_2_writing_nothing(self):
        for case, args in (
                ("item scope", ("write", "--scope", "p/001\n", "--session", "a")),
                ("project scope", ("write", "--scope", "p\n", "--session", "a")),
                ("session id", ("write", "--scope", "p", "--session", "a\n")),
                ("list scope", ("list", "--scope", "p\n", "--session", "a"))):
            with self.subTest(case=case):
                self.assertEqual(self.cli(*args, stdin="next\n")[0], 2)
        for sid, scope in (("a", "p/001\n"), ("a\n", "p/001")):
            with self.subTest(sid=sid, scope=scope), self.assertRaises(ValueError):
                self.write(sid, scope)
        self.assertEqual(self.tree(), [])

    def test_start_prunes_taken_handoffs_past_the_pruning_age_keeping_untaken(self):
        old, early, late = (self.write("a", s, at=T0 - 10 * DAY) for s in ("p/001", "p/002", "p/003"))
        os.utime(self.dir / old, ((T0 - 10 * DAY).timestamp(),) * 2)
        sessions.take_handoff(early, now=T0, workspace=self.ws)
        sessions.take_handoff(late, now=T0 + 2 * MIN, workspace=self.ws)
        sessions.start("s", "/w", now=T0 + DAY + MIN, workspace=self.ws, limits=LIMITS)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [old, "taken"])
        self.assertEqual([p.name for p in (self.dir / "taken").iterdir()], [late])


    def old_handoff(self, body):
        path = self.ws / "handoff.md"
        path.write_bytes(body)
        os.utime(path, (T0.timestamp() + 0.5,) * 2)
        return path

    def migrated(self):
        sessions.start("s", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        return sorted((str(p.relative_to(self.dir)), p.read_bytes(), p.stat().st_mtime)
                      for p in self.dir.rglob("*") if p.is_file())

    def test_start_migrates_handoff_md_into_one_all_handoff_byte_for_byte(self):
        body = ("## Thread one\n1. go\n---\n## Thread two\n- café \u2713\n\n## *Postmortem*\nslow\n").encode()
        old = self.old_handoff(body)
        got = self.migrated()
        name = "20261220T120000Z-all+migrated.md"
        self.assertEqual([(n, b) for n, b, _ in got],
                         [(name, b"---\nscope: all\nfrom: migrated\nat: 2026-12-20T12:00:00.500000+00:00\n---\n" + body)])
        self.assertFalse(old.exists())
        self.assertEqual([(h["file"], h["scope"], h["from"]) for h in sessions.handoffs(self.ws, "s")],
                         [(name, "all", "migrated")])
        self.assertEqual(sessions.take_handoff(name, workspace=self.ws), body.decode())

    def test_start_after_an_interrupted_migration_leaves_one_handoff(self):
        body = b"## Next\n1. go\n"
        for case in ("untaken", "taken"):
            with self.subTest(case=case):
                self.old_handoff(body)
                first = self.migrated()
                if case == "taken":
                    sessions.take_handoff(first[0][0], workspace=self.ws)
                    first = self.migrated()
                old = self.old_handoff(body)
                self.assertEqual(self.migrated(), first)
                self.assertFalse(old.exists())

    def test_start_removes_an_empty_handoff_md_with_no_handoff(self):
        for body in (b"", b" \n\t\n"):
            with self.subTest(body=body):
                old = self.old_handoff(body)
                self.assertEqual(self.migrated(), [])
                self.assertFalse(old.exists())

    def test_start_migrates_a_handoff_md_that_isnt_utf8_byte_for_byte(self):
        old = self.old_handoff(b"## Next\r\n\xff\xfe\n")
        [(_, got, _)] = self.migrated()
        self.assertTrue(got.endswith(b"\n---\n## Next\r\n\xff\xfe\n"))
        self.assertFalse(old.exists())

    def test_start_migrates_beside_a_project_named_all_migrated(self):
        sessions.write_handoff("s", "all-migrated", "other\n", now=T0, workspace=self.ws)
        old = self.old_handoff(b"## Next\n1. go\n")
        self.migrated()
        self.assertEqual(sorted(h["from"] for h in sessions.handoffs(self.ws, scope="all-migrated")), ["migrated", "s"])
        self.assertFalse(old.exists())

    def test_second_start_changes_nothing(self):
        self.old_handoff(b"## Next\n1. go\n")
        first = self.migrated()
        self.assertEqual(self.migrated(), first)
        self.assertEqual(sorted(p.name for p in self.ws.iterdir() if p.name != ".lock"), ["sessions"])

    def test_start_view_lists_this_sessions_handoffs_after_the_sessions_block(self):
        names = [self.write("a", scope, at=T0 + n * MIN) for n, scope in enumerate(("p/001", "q", "all"))]
        self.assertEqual(sessions.start_view(self.ws, "nobody", T0, LIMITS),
                         "Handoffs:\n" + "\n".join(f"- {n}: {s}, from a, at 2026-12-20T12:0{i}:00+00:00"
                                                   for i, (n, s) in enumerate(zip(names, ("p/001", "q", "all")))))
        sessions.claim("me", "p/001", workspace=self.ws)
        out = json.loads(sessions.hook("start", {"session_id": "me", "cwd": "/w"}, workspace=self.ws))
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"],
                         "Sessions:\n- me (this session), seen 0m ago\n  - p/001\n"
                         f"Handoffs:\n- {names[0]}: p/001, from a, at 2026-12-20T12:00:00+00:00\n"
                         f"- {names[2]}: all, from a, at 2026-12-20T12:02:00+00:00\n/rename p-001 <context>")

    def view_with(self, count):
        sessions.start("me", "/w", now=T0, workspace=self.ws, limits=LIMITS)
        for n in range(count):
            self.write("a", "p", at=T0 + n * MIN)
        return sessions.render(self.ws, "me", T0, LIMITS)

    def test_tight_budget_cuts_the_handoff_list_not_the_sessions_block(self):
        block = self.view_with(40)
        out = sessions.start_view(self.ws, "me", T0, {**LIMITS, "budget": 600})
        lines = out.splitlines()
        shown = sum(line.startswith("- 2026") for line in lines)
        self.assertTrue(out.startswith(block + "\nHandoffs:\n- "))
        self.assertLessEqual(len(out), 600)
        self.assertGreater(len(out), 600 - 70)
        self.assertEqual(lines[-1], f"+{40 - shown} more: python3 -I scripts/sessions.py handoff list")
        self.assertGreater(shown, 0)

    def test_budget_the_sessions_block_fills_gets_only_the_more_line_or_nothing(self):
        block = self.view_with(3)
        more = "+3 more: python3 -I scripts/sessions.py handoff list"
        for budget, want in ((len(block) + 1 + len(more), f"{block}\n{more}"),
                             (len(block) + len(more), block), (len(block), block)):
            with self.subTest(budget=budget):
                self.assertEqual(sessions.start_view(self.ws, "me", T0, {**LIMITS, "budget": budget}), want)
        for budget in (len(block) - 1, 5):
            with self.subTest(budget=budget):
                limits = {**LIMITS, "budget": budget}
                out = sessions.start_view(self.ws, "me", T0, limits)
                self.assertEqual(out, sessions.render(self.ws, "me", T0, limits))
                self.assertLessEqual(len(out), budget)

class Notices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def hold(self, sid, scope, at=T0, name=None, beat=None, ws=None):
        ws = ws or self.ws
        (ws / "sessions").mkdir(exist_ok=True)
        item = "/" in scope
        data = {"id": sid, "started": at.isoformat(), "seen": at.isoformat(), "projects": [] if item else [scope],
                "items": [{"scope": scope, "phase": None}] if item else []}
        (ws / "sessions" / f"{sid}.json").write_text(json.dumps({**data, **({"name": name} if name else {})}))
        if beat:
            sessions.beat(sid, name=beat, now=at, workspace=ws)

    def post(self, scope, sid="me", event="post", at=T0, ws=None):
        return sessions.post(sid, scope, "note", event, now=at, workspace=ws or self.ws, limits=LIMITS)

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        out = subprocess.run(["python3", "-I", str(SCRIPT), "post", *args, "--workspace", str(self.ws)],
                             capture_output=True, text=True, env=env)
        return out.returncode, out.stdout, out.stderr

    def test_pushes_each_other_fresh_holder_of_the_item_by_its_listed_name(self):
        self.hold("a", "p/001", beat="alice")
        self.hold("b", "p/001", T0 + MIN, name="bob")
        self.assertEqual(self.post("p/001", at=T0 + 30 * MIN)[1], ["alice", "bob"])
        self.assertEqual(self.post("p/002", at=T0 + 30 * MIN)[1], [])

    def test_no_push_for_this_session_a_stale_or_unnamed_holder_or_a_project_or_all_scope(self):
        for case, holder, scope in (
                ("this session", ("me", "p/001", T0, "mine"), "p/001"),
                ("stale holder", ("a", "p/001", T0 - 31 * MIN, "alice"), "p/001"),
                ("unnamed holder", ("a", "p/001", T0, None), "p/001"),
                ("project scope over a held item", ("a", "p/001", T0, "alice"), "p"),
                ("project scope over a held project", ("a", "p", T0, "alice"), "p"),
                ("all scope", ("a", "p/001", T0, "alice"), "all")):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                ws = pathlib.Path(tmp)
                self.hold(*holder, ws=ws)
                self.assertEqual(self.post(scope, ws=ws)[1], [])
                self.assertEqual(len(records.read(ws, now=T0)), 1)

    def test_posted_notice_reads_back_with_its_attrs_and_expires_after_its_retention(self):
        self.hold("me", "p/001", name="mine")
        at, _ = self.post("p/001", event="decision")
        self.post("p", sid="ghost")
        self.assertEqual(records.read(self.ws, "p/001", now=T0 + 7 * DAY), [
            {"at": at, "scope": "p/001", "kind": "notice", "text": "note", "affects": [], "until": None,
             "attrs": {"session": "me", "name": "mine", "event": "decision"}}])
        self.assertEqual([r["attrs"] for r in records.read(self.ws, now=T0) if r["scope"] == "p"],
                         [{"session": "ghost", "name": "ghost", "event": "post"}])
        self.assertEqual(records.read(self.ws, now=T0 + 7 * DAY + MIN), [])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["me.json"])

    def test_cli_prints_posted_then_a_push_line_per_holder(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        self.hold("a", "p/001", now, name="alice")
        code, out, _ = self.cli("--scope", "p/001", "--text", "hi", "--session", "me")
        got = records.read(self.ws)
        self.assertEqual((code, out), (0, f"posted {got[0]['at']}\npush: alice\n"))
        self.assertEqual(self.cli("--scope", "p", "--text", "hi", "--event", "close", "--session", "me")[:2],
                         (0, f"posted {records.read(self.ws)[1]['at']}\n"))
        self.assertEqual([r["attrs"]["event"] for r in records.read(self.ws)], ["post", "close"])

    def test_text_file_posts_its_stripped_content_taken_verbatim_from_the_shell(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        self.hold("a", "p/001", now, name="alice")
        text = self.ws / "text.md"
        text.write_text('`id` $(touch x) "quoted"\n')
        code, out, _ = self.cli("--scope", "p/001", "--text-file", str(text), "--event", "close", "--session", "me")
        got = records.read(self.ws)
        self.assertEqual((code, out), (0, f"posted {got[0]['at']}\npush: alice\n"))
        self.assertEqual((got[0]["text"], got[0]["attrs"]["event"]), ('`id` $(touch x) "quoted"', "close"))
        self.assertFalse((self.ws / "x").exists())

    def test_both_or_neither_text_option_or_an_unreadable_text_file_exits_2_writing_nothing(self):
        text = self.ws / "text.md"
        text.write_text("hi")
        (self.ws / "folder").mkdir()
        (self.ws / "binary.md").write_bytes(b"\xff\xfe")
        for case, args in (
                ("both", ("--text", "hi", "--text-file", str(text))),
                ("neither", ()),
                ("missing file", ("--text-file", str(self.ws / "missing.md"))),
                ("folder", ("--text-file", str(self.ws / "folder"))),
                ("not utf-8", ("--text-file", str(self.ws / "binary.md")))):
            with self.subTest(case=case):
                code, out, err = self.cli("--scope", "p/001", *args, "--session", "me")
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err)
        self.assertFalse((self.ws / records.RECORDS).exists())
        self.assertFalse((self.ws / "sessions").exists())

    def test_a_push_name_with_newlines_prints_on_one_line(self):
        self.hold("a", "p/001", datetime.datetime.now(datetime.timezone.utc), name="alice\npush: mallory")
        self.assertEqual(self.cli("--scope", "p/001", "--text", "hi", "--session", "me")[1].splitlines()[1:],
                         ["push: alice push: mallory"])

    def test_bad_scope_unknown_event_or_bad_session_exits_2_writing_nothing(self):
        for case, args in (
                ("malformed item", ("--scope", "p/1", "--session", "me")),
                ("path scope", ("--scope", "../p", "--session", "me")),
                ("all with an item", ("--scope", "all/001", "--session", "me")),
                ("trailing newline", ("--scope", "p/001\n", "--session", "me")),
                ("unknown event", ("--scope", "p/001", "--event", "bogus", "--session", "me")),
                ("missing session", ("--scope", "p/001",)),
                ("bad session", ("--scope", "p/001", "--session", "../x"))):
            with self.subTest(case=case):
                self.assertEqual(self.cli(*args, "--text", "hi")[0], 2)
        self.assertEqual(list(self.ws.iterdir()), [])

    def test_failed_append_exits_1_with_the_reason_on_stderr(self):
        def main():
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = sessions.main(["post", "--scope", "p/001", "--text", "hi", "--session", "me",
                                      "--workspace", str(self.ws)])
            return code, out.getvalue(), err.getvalue()

        self.hold("a", "p/001", datetime.datetime.now(datetime.timezone.utc), name="alice")
        @contextlib.contextmanager
        def unwritable():
            (self.ws / records.RECORDS).mkdir()
            yield

        for case, patch, reason in (
                ("lock wait", lambda: mock.patch.object(reserve_id, "workspace_lock",
                                                        side_effect=TimeoutError("lock busy")), "lock busy"),
                ("registry", lambda: mock.patch.object(records, "REGISTRY", self.ws / "missing.md"), "missing.md"),
                ("file error", unwritable, "records.jsonl")):
            with self.subTest(case=case), patch():
                code, out, err = main()
                self.assertEqual((code, out), (1, ""))
                self.assertIn(reason, err)
        self.assertFalse((self.ws / records.RECORDS).is_file())


def by(sid, name, event):
    return {"session": sid, "name": name, "event": event}


class Events(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def claim(self, sid, scope, at, **kw):
        return sessions.claim(sid, scope, now=at, workspace=self.ws, limits=LIMITS, **kw)

    def notices(self):
        return [(r["scope"], r["text"], r["attrs"]) for r in records.read(self.ws, now=T0)]

    def ats(self):
        return [r["at"] for r in records.read(self.ws, now=T0)]

    def files(self):
        return sorted(p.name for p in self.dir.iterdir())

    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stdin", io.StringIO("")):
            code = sessions.main([*args, "--session", "a", "--workspace", str(self.ws)])
        return code, out.getvalue()

    def test_claim_posts_claim_with_its_phase_for_an_item_and_a_project(self):
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        self.claim("a", "p/001", T0, phase="define")
        self.claim("a", "q", T0)
        self.claim("a", "q/002", T0)
        self.assertEqual(self.notices(), [("p/001", "claimed p/001 (define)", by("a", "alice", "claim")),
                                          ("q", "claimed q", by("a", "alice", "claim")),
                                          ("q/002", "claimed q/002", by("a", "alice", "claim"))])
        self.assertEqual(self.ats()[0], T0.isoformat(timespec="microseconds"))

    def test_take_over_posts_take_over_naming_the_previous_holder(self):
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        for scope in ("p/001", "p"):
            with self.subTest(scope=scope):
                self.claim("a", scope, T0)
                before = len(self.notices())
                self.assertEqual(self.claim("b", scope, T0 + 31 * MIN, take_over=True)[0], 0)
                self.assertEqual(self.notices()[before:],
                                 [(scope, f"took over {scope} from alice", by("b", "b", "take-over"))])
        self.assertEqual(self.ats()[1], (T0 + 31 * MIN).isoformat(timespec="microseconds"))

    def test_release_of_a_held_scope_posts_release(self):
        self.claim("a", "p", T0)
        self.claim("a", "p/001", T0)
        sessions.release("a", "p/001", now=T0 + MIN, workspace=self.ws)
        sessions.release("a", "p", now=T0 + MIN, workspace=self.ws)
        self.assertEqual(self.notices()[2:], [("p/001", "released p/001", by("a", "a", "release")),
                                              ("p", "released p", by("a", "a", "release"))])
        self.assertEqual(self.ats()[2], (T0 + MIN).isoformat(timespec="microseconds"))

    def test_refused_repeat_and_unheld_post_nothing(self):
        for scope in ("p/001", "p"):
            with self.subTest(scope=scope):
                self.claim("a", scope, T0)
                before = self.notices()
                self.assertEqual(self.claim("a", scope, T0, phase="develop")[0], 0)
                self.assertEqual(self.claim("b", scope, T0 + MIN)[0], 3)
                self.assertEqual(self.claim("b", scope, T0 + 32 * MIN)[0], 4)
                sessions.release("b", scope, now=T0 + 32 * MIN, workspace=self.ws)
                self.assertEqual(self.notices(), before)

    def test_end_posts_a_release_per_held_scope_after_removing_its_files(self):
        for scope, phase in (("p", None), ("p/001", None), ("q/002", "develop")):
            self.claim("a", scope, T0, phase=phase)
        sessions.beat("a", name="alice", now=T0, workspace=self.ws)
        (self.dir / "a.looked").write_text(T0.isoformat())
        self.claim("b", "r", T0)
        seen, real = [], records.append_locked

        def append(*args, **kw):
            seen.append(self.files())
            return real(*args, **kw)

        with mock.patch.object(records, "append_locked", append):
            sessions.end("a", workspace=self.ws, now=T0 + MIN)
        self.assertEqual(seen, [["b.json"]] * 3)
        self.assertEqual(self.notices()[4:], [(s, f"released {s}", by("a", "alice", "release"))
                                              for s in ("p", "p/001", "q/002")])
        self.assertEqual(self.ats()[4], (T0 + MIN).isoformat(timespec="microseconds"))
        self.assertEqual(self.files(), ["b.json"])

    def test_prune_posts_a_release_naming_each_pruned_session_and_removes_last_looks(self):
        self.claim("old", "p", T0)
        self.claim("old", "p/001", T0)
        sessions.beat("old", name="olga", now=T0, workspace=self.ws)
        for name, at in (("old", T0), ("gone", T0), ("recent", T0 + 2 * MIN)):
            (self.dir / f"{name}.looked").write_text(at.isoformat())
            os.utime(self.dir / f"{name}.looked", (at.timestamp(),) * 2)
        sessions.start("new", "/w", now=T0 + DAY + MIN, workspace=self.ws, limits=LIMITS)
        self.assertEqual(self.files(), ["new.json", "recent.looked"])
        self.assertEqual(self.notices()[2:], [(s, f"{s} released: session olga pruned", by("old", "olga", "release"))
                                              for s in ("p", "p/001")])
        self.assertEqual(self.ats()[2], (T0 + DAY + MIN).isoformat(timespec="microseconds"))

    def test_a_failing_append_changes_no_outcome_write_or_exit_code(self):
        old = datetime.datetime.now(datetime.timezone.utc) - 2 * DAY
        sessions.claim("old", "s/001", now=old, workspace=self.ws)
        (self.ws / records.RECORDS).unlink()
        (self.ws / records.RECORDS).mkdir()
        item = {"scope": "p/001", "phase": None}
        self.assertEqual(self.main("claim", "p/001"), (0, "claimed p/001\n/rename p-001 <context>\n"))
        self.assertEqual(self.main("claim", "q"), (0, "claimed q\n"))
        self.assertEqual(self.main("release", "q"), (0, ""))
        data = json.loads((self.dir / "a.json").read_text())
        self.assertEqual((data["projects"], data["items"]), ([], [item]))
        code, out = self.main("start")
        self.assertEqual((code, json.loads(out)["hookSpecificOutput"]["additionalContext"]),
                         (0, "Sessions:\n- a (this session), seen 0m ago\n  - p/001\n/rename p-001 <context>"))
        self.assertEqual(self.files(), ["a.json"])
        self.assertEqual(self.main("end"), (0, ""))
        self.assertEqual(self.files(), [])
        self.assertTrue((self.ws / records.RECORDS).is_dir())

    def test_start_and_end_with_the_lock_held_past_their_deadlines_post_nothing(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        for sid, at, scopes in (("old", now - 2 * DAY, ("p", "p/001", "p/002")), ("a", now, ("q", "q/001", "q/002"))):
            for scope in scopes:
                sessions.claim(sid, scope, now=at, workspace=self.ws)
        before = self.notices()
        with reserve_id.workspace_lock(self.ws):
            self.assertEqual(self.main("start"), (0, ""))
            self.assertEqual(self.main("end"), (0, ""))
        self.assertEqual(self.notices(), before)
        self.assertEqual(self.files(), ["old.json"])
        sessions.start("b", "/w", workspace=self.ws)
        self.assertEqual([t for _, t, _ in self.notices()[len(before):]],
                         [f"{s} released: session old pruned" for s in ("p", "p/001", "p/002")])


class NoticeViews(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)

    def claim(self, sid, scope, at=T0):
        self.assertEqual(sessions.claim(sid, scope, now=at, workspace=self.ws, limits=LIMITS)[0], 0)

    def post(self, sid, scope, at, text="note"):
        sessions.post(sid, scope, text, now=at, workspace=self.ws, limits=LIMITS)

    def render(self, at=T0, **kw):
        return sessions.render(self.ws, "me", at, kw.pop("limits", LIMITS), **kw)

    def notice_lines(self, out):
        return [line for line in out.split("\nNotices:\n")[1].splitlines() if line.startswith("- ")]

    def test_notices_follow_the_sessions_in_three_groups_newest_first_leaving_out_own(self):
        self.claim("me", "q")
        self.claim("me", "p/001")
        for n, scope in enumerate(("r/001", "p/001", "q/005", "all", "p/002", "q", "p/001"), 1):
            self.post("a", scope, T0 + n * MIN, f"note {n}")
        self.post("me", "p/001", T0 + 8 * MIN)
        self.assertEqual(self.render(T0 + 10 * MIN),
                         "Sessions:\n- me (this session), seen 10m ago\n  - project q\n  - p/001\nNotices:\n"
                         "- p/001 · post · a, 3m ago: note 7\n- p/001 · post · a, 8m ago: note 2\n"
                         "- q · post · a, 4m ago: note 6\n- all · post · a, 6m ago: note 4\n"
                         "- q/005 · post · a, 7m ago: note 3\n"
                         "- p/002 · post · a, 5m ago: note 5\n- r/001 · post · a, 9m ago: note 1\n"
                         "/rename p-001 <context>")

    def test_start_view_orders_sessions_handoffs_notices_then_the_rename_line(self):
        self.claim("me", "p/001")
        name = sessions.write_handoff("a", "p/001", "body", now=T0, workspace=self.ws)
        self.post("a", "p/001", T0)
        self.assertEqual(sessions.start_view(self.ws, "me", T0, LIMITS),
                         "Sessions:\n- me (this session), seen 0m ago\n  - p/001\n"
                         f"Handoffs:\n- {name}: p/001, from a, at 2026-12-20T12:00:00+00:00\n"
                         "Notices:\n- p/001 · post · a, 0m ago: note\n/rename p-001 <context>")

    def test_cut_drops_the_oldest_of_the_lowest_group_first_after_the_handoffs_within_the_budget(self):
        self.claim("me", "p/001")
        name = sessions.write_handoff("a", "p/001", "body", now=T0, workspace=self.ws)
        self.post("a", "p/001", T0, "oldest, on my item")
        for n in range(80):
            self.post("a", f"r/{n:03}", T0, f"note {n}")
        every = [line for line in self.notice_lines(self.render(T0 + MIN, full=True)) if " · me, " not in line]
        out = sessions.start_view(self.ws, "me", T0 + MIN, LIMITS)
        lines, shown = out.splitlines(), self.notice_lines(out)
        self.assertLessEqual(len(out), 2000)
        self.assertGreater(len(out), 2000 - 60)
        self.assertIn(f"- {name}: p/001, from a, at 2026-12-20T12:00:00+00:00", lines)
        self.assertEqual(shown, every[:len(shown)])
        self.assertEqual(shown[0], "- p/001 · post · a, 0m ago: oldest, on my item")
        self.assertEqual(lines[-2:], [f"+{81 - len(shown)} more: python3 -I scripts/sessions.py view --all",
                                      "/rename p-001 <context>"])
        self.assertLess(len(shown), 81)

    def test_no_room_left_for_notices_gets_only_the_more_line_or_nothing(self):
        self.claim("me", "p/001")
        for n in range(3):
            self.post("a", "r", T0)
        block, tail = "Sessions:\n- me (this session), seen 0m ago\n  - p/001", "/rename p-001 <context>"
        more = "+3 more: python3 -I scripts/sessions.py view --all"
        room = len(block) + 1 + len(tail)
        for budget, want in ((room + 1 + len(more), f"{block}\n{more}\n{tail}"),
                             (room + len(more), f"{block}\n{tail}"), (room, f"{block}\n{tail}")):
            with self.subTest(budget=budget):
                self.assertEqual(self.render(limits={**LIMITS, "budget": budget}), want)

    def test_all_lists_every_notice_uncut_own_included_in_the_same_order(self):
        self.claim("me", "p/001")
        for n in range(60):
            self.post("a", f"r/{n:03}", T0)
        self.post("me", "all", T0)
        out = self.render(T0, full=True)
        self.assertGreater(len(out), 2000)
        self.assertNotIn("more:", out)
        self.assertEqual([line.split(",")[0] for line in self.notice_lines(out)], [
            "- p/001 · claim · me", "- all · post · me", *(f"- r/{n:03} · post · a" for n in range(59, -1, -1))])
        self.assertEqual(out.splitlines()[-1], "/rename p-001 <context>")
        cut = self.notice_lines(self.render())
        self.assertEqual(cut, [line for line in self.notice_lines(out) if " · me, " not in line][:len(cut)])

    def test_others_is_unchanged_by_notices(self):
        self.post("a", "all", T0)
        self.assertEqual(self.render(others=True), "")
        self.claim("me", "p/001")
        self.assertEqual(self.render(others=True), "")
        self.claim("fresh", "p/002")
        self.post("fresh", "p/001", T0)
        self.assertEqual(self.render(others=True), "Other sessions:\n- fresh, seen 0m ago\n  - p/002")

    def test_a_notice_without_its_session_name_and_event_is_skipped(self):
        for attrs in ({"session": "a"}, {"session": "a", "name": 3, "event": "post"}):
            records.append(self.ws, scope="p/001", kind="notice", text="bad", attrs=attrs, now=T0)
        self.post("a", "p/001", T0)
        self.assertEqual([r["text"] for r in sessions.notices(self.ws, "me", T0)], ["note"])
        self.assertEqual(self.render(), "Notices:\n- p/001 · post · a, 0m ago: note")

    def test_a_notice_text_or_name_with_newlines_stays_on_one_line(self):
        records.append(self.ws, scope="p/001", kind="notice", text="one\nSessions:\n- fake", now=T0,
                       attrs={"session": "a", "name": "a\nb", "event": "post"})
        self.assertEqual(self.render(), "Notices:\n- p/001 · post · a b, 0m ago: one Sessions: - fake")

    def test_a_notice_scope_or_event_with_newlines_stays_on_one_line(self):
        records.append(self.ws, scope="p/001\nSessions:", kind="notice", text="t", now=T0,
                       attrs={"session": "a", "name": "a", "event": "post\n- fake"})
        self.assertEqual(self.render(), "Notices:\n- p/001 Sessions: · post - fake · a, 0m ago: t")

    def test_a_restart_notice_shows_as_other_notices_do(self):
        sessions.restart("a", "abc1234", ["CLAUDE.md", ".claude/settings.json"], now=T0, workspace=self.ws,
                         limits=LIMITS)
        self.assertEqual(self.render(),
                         "Notices:\n- all · restart · a, 0m ago: restart needed: abc1234 changed CLAUDE.md, "
                         ".claude/settings.json")

    def test_listing_keeps_the_most_lines_that_fit_with_their_more_line(self):
        def slow(heading, lines, room, command):
            for k in range(len(lines), -1, -1):
                more = [f"+{len(lines) - k} more: python3 -I scripts/sessions.py {command}"] if k < len(lines) else []
                out = "\n".join(([heading, *lines[:k]] if k else []) + more)
                if len(out) <= room:
                    return out
            return ""

        lines = [f"- line {'x' * (n % 7)} {n}" for n in range(12)]
        for n in (0, 1, 12):
            for room in range(-1, 340):
                with self.subTest(n=n, room=room):
                    self.assertEqual(sessions._listing("Notices:", lines[:n], room, "view --all"),
                                     slow("Notices:", lines[:n], room, "view --all"))


class PromptNotices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.dir = self.ws / "sessions"

    def hook(self, command):
        out = io.StringIO()
        stdin = io.StringIO(json.dumps({"session_id": "me", "cwd": "/w"}))
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stdin", stdin):
            self.assertEqual(sessions.main([command, "--workspace", str(self.ws)]), 0)
        if not out.getvalue():
            return ""
        got = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(got["hookEventName"], {"start": "SessionStart", "prompt": "UserPromptSubmit"}[command])
        return got["additionalContext"]

    def post(self, sid, scope="p/001", text="note", at=None):
        return sessions.post(sid, scope, text, now=at, workspace=self.ws)[0]

    def looked(self):
        return (self.dir / "me.looked").read_text()

    def test_a_restart_notice_prints_at_the_next_prompt_as_other_notices_do(self):
        self.hook("start")
        sessions.restart("a", "abc1234", ["CLAUDE.md"], workspace=self.ws)
        self.assertEqual(self.hook("prompt"),
                         "Notices:\n- all · restart · a, 0m ago: restart needed: abc1234 changed CLAUDE.md")

    def test_a_prompt_prints_only_other_sessions_notices_after_the_last_look_and_the_next_prints_nothing(self):
        first = self.post("a", text="before start")
        self.assertTrue(self.hook("start").endswith("\nNotices:\n- p/001 · post · a, 0m ago: before start"))
        self.assertEqual(self.looked(), first)
        self.assertEqual(self.hook("prompt"), "")
        self.post("a", "q", "one")
        last = self.post("b", "all", "two")
        self.assertEqual(self.hook("prompt"), "Notices:\n- all · post · b, 0m ago: two\n- q · post · a, 0m ago: one")
        self.assertEqual(self.looked(), last)
        self.assertEqual(self.hook("prompt"), "")

    def test_own_notices_are_not_printed_but_move_the_last_look(self):
        own = self.post("me", text="before start")
        self.hook("start")
        self.assertEqual(self.looked(), own)
        self.post("a")
        self.assertEqual(self.hook("prompt"), "Notices:\n- p/001 · post · a, 0m ago: note")
        own = self.post("me", text="mine")
        self.assertEqual(self.hook("prompt"), "")
        self.assertEqual(self.looked(), own)

    def test_a_cut_prompt_keeps_the_view_order_within_the_budget_and_ends_with_the_more_line(self):
        sessions.claim("me", "p/001", workspace=self.ws)
        self.hook("start")
        for n in range(80):
            self.post("a", f"r/{n:03}", f"note {n}")
        self.post("a", "p/001", "on my item")
        out = self.hook("prompt")
        lines = out.splitlines()
        shown = len(lines) - 2
        self.assertLessEqual(len(out), 2000)
        self.assertGreater(len(out), 2000 - 60)
        self.assertEqual(lines[:2], ["Notices:", "- p/001 · post · a, 0m ago: on my item"])
        self.assertEqual(lines[2:-1], [f"- r/{n:03} · post · a, 0m ago: note {n}" for n in range(79, 80 - shown, -1)])
        self.assertEqual(lines[-1], f"+{81 - shown} more: python3 -I scripts/sessions.py view --all")
        self.assertEqual(self.hook("prompt"), "")

    def test_with_no_notice_read_the_last_look_stays_unset_and_a_prompt_shows_every_unexpired_notice(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        self.post("a", text="expired", at=now - 8 * DAY)
        self.hook("start")
        self.assertFalse((self.dir / "me.looked").exists())
        self.post("a", "q", "one", at=now - 6 * DAY)
        self.post("b", "all", "two")
        self.assertEqual(self.hook("prompt"), "Notices:\n- all · post · b, 0m ago: two\n- q · post · a, 144h ago: one")

    def test_a_notice_dated_before_starts_clock_but_written_after_its_read_shows(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        read = self.post("a", text="read", at=now - 10 * MIN)
        self.hook("start")
        self.assertEqual(self.looked(), read)
        self.post("b", text="late", at=now - 5 * MIN)
        self.assertEqual(self.hook("prompt"), "Notices:\n- p/001 · post · b, 5m ago: late")

    def test_with_the_lock_held_a_prompt_still_prints_new_notices_and_moves_the_last_look(self):
        self.hook("start")
        last = self.post("a")
        before = (self.dir / "me.json").read_text()
        with reserve_id.workspace_lock(self.ws):
            self.assertEqual(self.hook("prompt"), "Notices:\n- p/001 · post · a, 0m ago: note")
        self.assertEqual(self.looked(), last)
        self.assertEqual((self.dir / "me.json").read_text(), before)

    def test_an_unchanged_last_look_is_not_rewritten(self):
        self.post("a")
        self.hook("start")
        with mock.patch.object(sessions, "_put", wraps=sessions._put) as put:
            self.assertEqual(self.hook("prompt"), "")
        self.assertNotIn(self.dir / "me.looked", [c.args[0] for c in put.call_args_list])

    def test_a_corrupt_or_timezone_less_last_look_counts_as_unset(self):
        for case, data in (("corrupt", b"not a time"), ("empty", b""), ("not utf-8", b"\xff\xfe"),
                           ("timezone-less", T0.replace(tzinfo=None).isoformat().encode())):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                self.ws, self.dir = pathlib.Path(tmp), pathlib.Path(tmp) / "sessions"
                now = datetime.datetime.now(datetime.timezone.utc)
                self.post("a", text="old", at=now - 6 * DAY)
                self.hook("start")
                last = self.post("b", "all", "new")
                (self.dir / "me.looked").write_bytes(data)
                self.assertEqual(self.hook("prompt"),
                                 "Notices:\n- all · post · b, 0m ago: new\n- p/001 · post · a, 144h ago: old")
                self.assertEqual(self.looked(), last)

    def test_a_corrupt_record_line_is_skipped_and_the_valid_new_notices_print(self):
        self.hook("start")
        self.post("a", text="one")
        with open(self.ws / records.RECORDS, "a") as f:
            f.write("{not json\n")
        last = self.post("a", "q", "two")
        self.assertEqual(self.hook("prompt"), "Notices:\n- q · post · a, 0m ago: two\n- p/001 · post · a, 0m ago: one")
        self.assertEqual(self.looked(), last)

    def test_a_missing_or_unreadable_presence_or_records_file_prints_nothing(self):
        unreadable = mock.patch.object(records, "read", side_effect=PermissionError("denied"))
        shown = "Notices:\n- p/001 · post · a, 0m ago: note"
        for case, breaks, patch, want in (
                ("nothing broken", lambda: None, contextlib.nullcontext(), shown),
                ("presence missing", (self.dir / "me.json").unlink, contextlib.nullcontext(), ""),
                ("presence unreadable", lambda: (self.dir / "me.json").write_text("{"), contextlib.nullcontext(), ""),
                ("records missing", (self.ws / records.RECORDS).unlink, contextlib.nullcontext(), ""),
                ("records unreadable", lambda: None, unreadable, "")):
            with self.subTest(case=case):
                sessions.start("me", "/w", workspace=self.ws)
                (self.dir / "me.looked").unlink(missing_ok=True)
                self.post("a")
                breaks()
                with patch:
                    self.assertEqual(self.hook("prompt"), want)


GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
BASE = ("CLAUDE.md", ".claude/settings.json", ".claude/skills/a/SKILL.md", ".claude/skills/a/ref.md",
        ".claude/skills/a/deep/SKILL.md", ".claude/settings.local.json", ".claude/agents/x.md", "sub/CLAUDE.md",
        "README.md", "notes.md")


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sessions.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Restart(unittest.TestCase):
    def setUp(self):
        # Without the caller's GIT_* variables (a pre-commit hook sets GIT_INDEX_FILE).
        patch = mock.patch.dict(os.environ, clear=True, values={
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "CLAUDE_CODE_SESSION_ID"},
            **GIT})
        patch.start()
        self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws, self.repo = pathlib.Path(tmp.name) / "ws", pathlib.Path(tmp.name) / "repo"
        self.ws.mkdir()
        self.git("init", "-q", str(self.repo))
        self.base = self.commit({f: f"{f}\n" for f in BASE})

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo.parent if args[0] == "init" else self.repo), *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files=(), moves=()):
        for f, text in dict(files).items():
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / f).write_text(text)
        for old, new in moves:
            (self.repo / new).parent.mkdir(parents=True, exist_ok=True)
            self.git("mv", old, new)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        return self.git("rev-parse", "HEAD")

    def restart(self, frm, to, *args):
        return run_main("restart", f"--from={frm}", f"--to={to}", "--repo", str(self.repo), "--workspace", str(self.ws),
                        *args or ("--session", "me"))

    def hold(self, sid, at, name=None):
        (self.ws / "sessions").mkdir(exist_ok=True)
        data = {"id": sid, "started": at.isoformat(), "seen": at.isoformat(), "projects": [], "items": []}
        (self.ws / "sessions" / f"{sid}.json").write_text(json.dumps({**data, **({"name": name} if name else {})}))

    def test_a_range_changing_each_restart_file_posts_a_restart_notice_for_all_naming_it(self):
        for f in ("CLAUDE.md", ".claude/settings.json", ".claude/skills/a/SKILL.md"):
            with self.subTest(file=f):
                self.git("checkout", "-q", self.base)
                to = self.commit({f: "changed\n", "README.md": "changed\n"})
                before = len(records.read(self.ws))
                code, out, err = self.restart(self.base, to)
                got = records.read(self.ws)[before:]
                self.assertEqual((code, out, err), (0, f"posted {got[0]['at']}\n", ""))
                self.assertEqual([(r["scope"], r["text"], r["attrs"]) for r in got], [
                    ("all", f"restart needed: {self.git('rev-parse', '--short', to)} changed {f}",
                     {"session": "me", "name": "me", "event": "restart"})])

    def test_a_range_changing_only_other_files_posts_and_prints_nothing(self):
        to = self.commit({f: "changed\n" for f in BASE[3:]})
        self.assertEqual(self.restart(self.base, to), (0, "", ""))
        self.assertEqual(list(self.ws.iterdir()), [])

    def test_a_rename_into_or_out_of_skills_counts_its_skill_md_side(self):
        for case, move, want in (("into", ("notes.md", ".claude/skills/b/SKILL.md"), ".claude/skills/b/SKILL.md"),
                                 ("out of", (".claude/skills/a/SKILL.md", "docs/a.md"), ".claude/skills/a/SKILL.md")):
            with self.subTest(case=case):
                self.git("checkout", "-q", self.base)
                to = self.commit(moves=[move])
                self.assertIn(want, sessions.restart_files(self.repo, self.base, to)[1])
                self.assertEqual(self.restart(self.base, to)[0], 0)
                self.assertTrue(records.read(self.ws)[-1]["text"].endswith(f"changed {want}"))

    def test_pushes_every_other_fresh_named_session_after_the_posted_line(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        self.hold("a", now, "alice")
        self.hold("b", now - 31 * MIN, "bob")
        self.hold("c", now)
        self.hold("me", now, "mine")
        sessions.beat("d", name="dana", now=now, workspace=self.ws)
        self.hold("d", now - DAY / 2)
        code, out, _ = self.restart(self.base, self.commit({"CLAUDE.md": "changed\n"}))
        self.assertEqual((code, out), (0, f"posted {records.read(self.ws)[0]['at']}\npush: dana\npush: alice\n"))

    def test_a_bad_sha_repo_or_session_id_exits_2_writing_nothing(self):
        to = self.commit({"CLAUDE.md": "changed\n"})
        tree = self.git("rev-parse", f"{to}^{{tree}}")
        (self.ws.parent / "plain").mkdir()
        for case, frm, args in (
                ("unknown sha", "0" * 40, ()), ("garbage", "nope", ()), ("option", "--output=x", ()),
                ("tree", tree, ()), ("not a repo", self.base, ("--repo", str(self.ws.parent / "plain"))),
                ("missing repo", self.base, ("--repo", str(self.ws.parent / "missing"))),
                ("missing session", self.base, ("--repo", str(self.repo))),
                ("bad session", self.base, ("--session", "../x"))):
            with self.subTest(case=case):
                extra = args if "session" in case else (*args, "--session", "me")
                code, out, err = self.restart(frm, to, *extra)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err)
        self.assertEqual(list(self.ws.iterdir()), [])
        self.assertFalse((self.repo / "x").exists())

    def test_failed_append_exits_1_with_the_reason_on_stderr(self):
        to = self.commit({"CLAUDE.md": "changed\n"})

        @contextlib.contextmanager
        def unwritable():
            (self.ws / records.RECORDS).mkdir()
            yield

        for case, patch, reason in (
                ("lock wait", lambda: mock.patch.object(reserve_id, "workspace_lock",
                                                        side_effect=TimeoutError("lock busy")), "lock busy"),
                ("file error", unwritable, "records.jsonl")):
            with self.subTest(case=case), patch():
                code, out, err = self.restart(self.base, to)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(reason, err)
        self.assertFalse((self.ws / records.RECORDS).is_file())


class RestartDue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)

    def presence(self, sid, started):
        (self.ws / "sessions").mkdir(exist_ok=True)
        (self.ws / "sessions" / f"{sid}.json").write_text(json.dumps(
            {"id": sid, "started": started.isoformat(), "seen": started.isoformat(), "projects": [], "items": []}))

    def restart(self, sid, at, short="abc1234"):
        return sessions.restart(sid, short, ["CLAUDE.md"], now=at, workspace=self.ws, limits=LIMITS)[0]

    def due(self, listing=None, at=T0 + DAY):
        got = sessions.restart_due("me", self.ws, at, listing)
        return got and got["text"]

    def test_only_a_notice_posted_after_the_start_is_due(self):
        self.presence("me", T0)
        self.restart("a", T0 - MIN, "before")
        self.assertIsNone(self.due())
        self.restart("a", T0 + MIN, "after")
        self.assertEqual(self.due(), "restart needed: after changed CLAUDE.md")

    def test_the_newest_of_several_is_due_own_included_and_other_events_never(self):
        self.presence("me", T0)
        self.restart("a", T0 + MIN, "one")
        self.restart("b", T0 + 2 * MIN, "two")
        self.restart("me", T0 + 3 * MIN, "three")
        sessions.post("a", "all", "later post", now=T0 + 4 * MIN, workspace=self.ws, limits=LIMITS)
        self.assertEqual(self.due(), "restart needed: three changed CLAUDE.md")

    def test_none_is_due_without_a_restart_notice(self):
        self.presence("me", T0)
        sessions.post("a", "all", "note", now=T0 + MIN, workspace=self.ws, limits=LIMITS)
        self.assertIsNone(self.due())

    def test_started_at_counts_over_a_presence_re_created_after_it(self):
        self.presence("me", T0 + 10 * MIN)
        self.restart("a", T0 + 5 * MIN)
        listing = [{"sessionId": "other", "startedAt": 0}, {"sessionId": "me", "startedAt": T0.timestamp() * 1000}]
        self.assertIsNone(self.due())
        self.assertEqual(self.due(listing), "restart needed: abc1234 changed CLAUDE.md")
        self.assertIsNone(self.due([{"sessionId": "me", "startedAt": (T0 + 6 * MIN).timestamp() * 1000}]))

    def test_without_a_listing_entry_the_presence_start_counts(self):
        self.presence("me", T0)
        self.restart("a", T0 + MIN)
        for listing in (None, [], [{"sessionId": "other", "startedAt": 0}], [{"sessionId": "me"}],
                        [{"sessionId": "me", "startedAt": "soon"}], [{"sessionId": "me", "startedAt": 10 ** 30}], [3]):
            with self.subTest(listing=listing):
                self.assertEqual(self.due(listing), "restart needed: abc1234 changed CLAUDE.md")

    def test_no_presence_and_no_listing_entry_is_none_due(self):
        self.restart("a", T0 + MIN)
        self.assertIsNone(self.due())
        self.assertIsNone(self.due([{"sessionId": "other", "startedAt": 0}]))

    def test_agents_is_none_on_any_failure_of_claude(self):
        ok = subprocess.CompletedProcess([], 0, '[{"sessionId": "me", "startedAt": 1}]', "")
        for case, effect in (
                ("missing binary", FileNotFoundError("claude")),
                ("timeout", subprocess.TimeoutExpired("claude", 10)),
                ("nonzero exit", subprocess.CalledProcessError(1, "claude")),
                ("bad json", subprocess.CompletedProcess([], 0, "not json", "")),
                ("not a list", subprocess.CompletedProcess([], 0, "{}", ""))):
            with self.subTest(case=case), mock.patch.object(sessions.subprocess, "run", side_effect=[effect]):
                self.assertIsNone(sessions.agents())
        with mock.patch.object(sessions.subprocess, "run", return_value=ok) as run:
            self.assertEqual(sessions.agents(), [{"sessionId": "me", "startedAt": 1}])
        self.assertEqual(run.call_args.args[0], ["claude", "agents", "--json"])
        self.assertIn("timeout", run.call_args.kwargs)

    def test_cli_prints_the_due_notice_and_exits_0_else_prints_nothing_and_exits_1(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        args = ("restart-due", "--session", "me", "--workspace", str(self.ws))
        with mock.patch.object(sessions, "agents", return_value=[{"sessionId": "me", "startedAt": 0}]):
            self.assertEqual(run_main(*args), (1, "", ""))
            self.restart("a", now - MIN)
            self.assertEqual(run_main(*args),
                             (0, "- all · restart · a, 1m ago: restart needed: abc1234 changed CLAUDE.md\n", ""))
        with mock.patch.object(sessions, "agents", return_value=None):
            self.assertEqual(run_main(*args), (1, "", ""))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "../x"}):
            self.assertEqual(run_main("restart-due", "--workspace", str(self.ws))[0], 2)


class Registered(unittest.TestCase):
    def test_hooks_and_status_line_refresh(self):
        settings = json.loads((ROOT / ".claude/settings.json").read_text())

        def commands(event, matcher=None):
            return [h["command"] for e in settings["hooks"][event] if e.get("matcher") == matcher for h in e["hooks"]]

        run = 'python3 -I "$CLAUDE_PROJECT_DIR"/scripts/sessions.py '
        self.assertEqual(commands("SessionStart", "startup|resume|clear|compact"), [run + "start"])
        self.assertEqual(commands("UserPromptSubmit"), [run + "prompt"])
        self.assertEqual(commands("SessionEnd"), [run + "end"])
        self.assertEqual(commands("PostToolUse"), [run + "tool"])
        self.assertEqual(commands("PostToolUseFailure"), [run + "tool"])
        self.assertEqual(settings["statusLine"]["refreshInterval"], 60)


class Thresholds(unittest.TestCase):
    def test_reads_criteria(self):
        self.assertEqual(sessions.thresholds(), LIMITS)

    def test_reads_other_values_and_defaults_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            path.write_text("- **Sessions:** stale after **45** minutes (claim TTL); views fit in **3,500** "
                            "characters (view budget); end waits **0.5** seconds (end lock wait).\n")
            self.assertEqual(sessions.thresholds(path), {**LIMITS, "ttl": 45 * MIN, "budget": 3500, "end_wait": 0.5})
            self.assertEqual(sessions.thresholds(pathlib.Path(tmp) / "missing.md"), LIMITS)


if __name__ == "__main__":
    unittest.main()
