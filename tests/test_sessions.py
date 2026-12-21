import datetime
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import reserve_id  # noqa: E402
import sessions  # noqa: E402

SCRIPT = ROOT / "scripts/sessions.py"
T0 = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
MIN = datetime.timedelta(minutes=1)
DAY = datetime.timedelta(days=1)
LIMITS = {"ttl": 30 * MIN, "budget": 2000, "wait": 1, "prune": DAY}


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
