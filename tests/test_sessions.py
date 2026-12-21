import datetime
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
import reserve_id  # noqa: E402
import sessions  # noqa: E402

SCRIPT = ROOT / "scripts/sessions.py"
T0 = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
MIN = datetime.timedelta(minutes=1)
DAY = datetime.timedelta(days=1)
LIMITS = {"ttl": 30 * MIN, "budget": 2000, "wait": 1, "prune": DAY}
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
        self.start("a", T0, name="n")
        self.start("b", T0)
        sessions.end("a", workspace=self.ws, wait=1)
        self.assertEqual(self.files(), ["b.json"])

    def test_end_past_the_wait_removes_without_the_lock(self):
        self.start("a", T0, name="n")
        with reserve_id.workspace_lock(self.ws):
            sessions.end("a", workspace=self.ws, wait=0.05)
        self.assertEqual(self.files(), [])

    def test_end_waits_for_the_lock(self):
        self.start("a", T0)
        with reserve_id.workspace_lock(self.ws):
            ender = threading.Thread(target=sessions.end, args=("a",), kwargs={"workspace": self.ws, "wait": 5})
            ender.start()
            time.sleep(0.2)
            self.assertEqual(self.files(), ["a.json"])
        ender.join()
        self.assertEqual(self.files(), [])

    def test_start_prunes_presence_older_than_a_day(self):
        self.start("old", T0, name="n")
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
        sessions.beat("a", name="second", now=T0 + MIN, workspace=self.ws)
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
                                  capture_output=True, text=True, env=env)

        out = run("start", "--session", "a")
        self.assertEqual((out.returncode, out.stdout, self.files()), (0, "", ["a.json"]))
        self.assertEqual(run("end", "--session", "a").returncode, 0)
        self.assertEqual(self.files(), [])
        self.assertEqual(run("start").returncode, 2)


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
        for args in (("claim",), ("claim", "p/1"), ("claim", "../p"), ("release",), ("start", "p")):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args, "--session", "c")[0], 2)

    def test_rename_suggested_only_for_an_unnamed_item_claim(self):
        sessions.beat("named", name="skunkworks-073 board", workspace=self.ws)
        self.assertEqual(self.cli("claim", "p/001", "--session", "named"), (0, "claimed p/001\n"))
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

class Thresholds(unittest.TestCase):
    def test_reads_criteria(self):
        self.assertEqual(sessions.thresholds(), {"ttl": 30 * MIN, "budget": 2000, "wait": 1, "prune": DAY})

    def test_reads_other_values_and_defaults_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            path.write_text("- **Sessions:** stale after **45** minutes (claim TTL); views fit in **3,500** "
                            "characters (view budget).\n")
            self.assertEqual(sessions.thresholds(path), {"ttl": 45 * MIN, "budget": 3500, "wait": 1, "prune": DAY})
            self.assertEqual(sessions.thresholds(pathlib.Path(tmp) / "missing.md"),
                             {"ttl": 30 * MIN, "budget": 2000, "wait": 1, "prune": DAY})


if __name__ == "__main__":
    unittest.main()
