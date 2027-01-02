import concurrent.futures
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.helpers import GIT, git  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/commands"
ME = "session-me"
UNITS = {"d": "days", "h": "hours", "m": "minutes"}
WARNING = "warning: first run log line 2 not counted: - {{time-1h}}: demo/002 paused\n"


class Repo:
    """A temporary checkout: all of scripts/, the fixture's README and docs, and its workspace with each overlay copied over it.
    `{{date-20d}}`, `{{time-2h}}`, `{{utc-90m}}` and `{{target}}` are filled in, in the fixture and in expected output."""

    def __init__(self, test, *overlays):
        tmp = tempfile.TemporaryDirectory()
        test.addClassCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name).resolve()
        self.root, self.target, config = self.tmp / "repo", self.tmp / "target", self.tmp / "config"
        self.utc = datetime.datetime.now(datetime.timezone.utc)
        # So no run crosses midnight.
        offset = self.utc.hour - 12
        self.now = self.utc.replace(tzinfo=None) - datetime.timedelta(hours=offset)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "CLAUDE_CONFIG_DIR": str(config),
                    "TZ": f"TST{offset:+d}", **GIT}
        shutil.copytree(ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(FIXTURE / "README.md", self.root)
        memory = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.root)) / "memory"
        workspace = self.root / "workspace"
        for source, dest in (("docs", self.root / "docs"), ("memory", memory), ("workspace", workspace),
                             *((o, workspace) for o in overlays)):
            for path in (p for p in (FIXTURE / source).rglob("*") if p.is_file()):
                out = dest / path.relative_to(FIXTURE / source)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(self.fill(path.read_text()))
        (self.root / ".gitignore").write_text("/workspace/\n")
        git(self.root, "init", "-q", env=self.env)
        for branch in ("old", "search"):
            tree = workspace / "worktrees/target/feat" / branch
            tree.mkdir(parents=True)
            (tree / ".git").touch()
        self.target.mkdir()
        for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "x"),
                     ("remote", "add", "origin", "."), ("update-ref", "refs/remotes/origin/main", "HEAD"),
                     ("branch", "chore/merged"), ("branch", "feat/search")):
            git(self.target, *args, env=self.env)

    def fill(self, text):
        def value(m):
            ago = datetime.timedelta(**{UNITS[m[3]]: int(m[2])})
            return {"date": lambda: str((self.now - ago).date()), "time": lambda: (self.now - ago).strftime("%Y-%m-%d %H:%M"),
                    "utc": lambda: (self.utc - ago).isoformat()}[m[1]]()
        return re.sub(r"\{\{(date|time|utc)-(\d+)([dhm])\}\}", value, text.replace("{{target}}", str(self.target)))

    def run(self, script, *args, cwd=None, stdin="", **env):
        out = subprocess.run([sys.executable, "-I", script, *args], cwd=cwd or self.root, env={**self.env, **env},
                             input=stdin, capture_output=True, text=True, encoding="utf-8")
        return out.returncode, out.stdout, out.stderr


class Board(unittest.TestCase):
    """Expected output recorded from board.py before its split, dates as placeholders; never regenerate it to pass."""

    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.active, cls.stopped, cls.lapsed = Repo(cls), Repo(cls, "stopped"), Repo(cls, "lapsed")

    def expect(self, repo, args, out="", err="", code=0, **env):
        with self.subTest(args=args, env=env):
            self.assertEqual(repo.run("scripts/board.py", *args, **env), (code, repo.fill(out), repo.fill(err)))

    def expect_file(self, repo, args, name, err=""):
        self.expect(repo, args, (FIXTURE / "expected" / name).read_text(encoding="utf-8"), err)

    def test_board(self):
        self.expect_file(self.active, [], "active-board.txt", WARNING)

    def test_board_with_two_grants_and_calibration_due(self):
        self.expect_file(self.stopped, [], "stopped-board.txt", WARNING)

    def test_json(self):
        self.expect_file(self.active, ["--json"], "active-board.json", WARNING)

    def test_waiting(self):
        self.expect_file(self.active, ["--waiting"], "active-waiting.txt", WARNING)

    def test_waiting_with_a_lapsed_grant(self):
        self.expect_file(self.lapsed, ["--waiting"], "lapsed-waiting.txt")

    def test_policy(self):
        demo = "mode: autonomous · gate: auto · merge: auto · standing: yes · autonomy allowed: yes"
        self.expect(self.active, ["--policy", "demo"], demo + " · grant: first · waives gates: yes\n")
        self.expect(self.lapsed, ["--policy", "demo"], demo + "\n")
        self.expect(self.active, ["--policy", "skunkworks"],
                    "mode: supervised · gate: manual · merge: manual · standing: no · autonomy allowed: no\n")

    def test_policy_of_unknown_project(self):
        self.expect(self.active, ["--policy", "nope"], err="board.py: no project nope\n", code=1)

    def test_run_stop(self):
        self.expect(self.active, ["--run-stop"], err=WARNING)
        self.expect(self.stopped, ["--run-stop"], err="board.py: several active runs: second (demo), first (demo); "
                                                      "name a project or run id with --run\n", code=2)
        self.expect(self.stopped, ["--run-stop", "--run", "demo"], "2 blocked or failed in a row\n")
        self.expect(self.lapsed, ["--run-stop"], "6 h since the grant started\n")

    def test_run_stop_leaves_out_another_sessions_claim_unless_the_grants_slot_holds_it(self):
        self.expect(self.stopped, ["--run-stop", "--run", "demo", "--session", ME],
                    "no active item waiting on Claude\n")
        self.expect(self.lapsed, ["--run-stop", "--session", ME], "6 h since the grant started\n")

    def test_next_start_leaves_out_another_sessions_claim(self):
        self.expect(self.active, ["--next-start"], err=WARNING)
        self.expect(self.active, ["--next-start", "--session", ME], "demo/005\n", WARNING)
        self.expect(self.active, ["--next-start"], "demo/005\n", WARNING, CLAUDE_CODE_SESSION_ID=ME)

    def test_next_start_past_the_starts_cap_or_a_lapsed_grant(self):
        self.expect(self.stopped, ["--next-start", "--run", "demo", "--session", ME])
        self.expect(self.lapsed, ["--next-start", "--session", ME])

    def test_item_by_id_or_slug(self):
        for ref in ("demo/2", "demo/search"):
            self.expect_file(self.active, ["--item", ref], "active-item.json")

    def test_unknown_or_archived_item(self):
        for ref in ("demo/020", "nope/002"):
            self.expect(self.active, ["--item", ref], f'{{"error": "no open item {ref}"}}\n', code=1)

    def test_pr_of_an_archived_or_unknown_item(self):
        for number, out in ((20, "demo/020\n"), (99, "")):
            self.expect(self.active, ["--pr", f"https://github.com/example/target/pull/{number}"], out)


class RunsAnywhere(unittest.TestCase):
    """Each script that shares code with others runs under `python3 -I`, which leaves its own folder off the path."""

    maxDiff = None

    def check(self, repo, script, cwd):
        """Run each script's harmless command; expected output comes from the fixture's content."""
        record = {"at": repo.fill("{{utc-90m}}"), "scope": "demo/002", "kind": "brief", "text": "Look", "affects": [],
                  "until": None, "attrs": {"run": "researcher-1", "agent": "researcher", "phase": "define", "round": "wave-1"}}
        line = json.dumps(record) + "\n"
        (repo.root / "workspace/records.jsonl").write_text(line)
        ledger = (FIXTURE / "expected/ledger.txt").read_text(encoding="utf-8")
        runs = (
            ("board", ["--policy", "skunkworks"],
             "mode: supervised · gate: manual · merge: manual · standing: no · autonomy allowed: no\n"),
            ("agent_log", ["open", "--scope", "demo/002", "--phase", "define"], "researcher-1 stalled\n"),
            ("check_docs", [], "9 markdown files checked, 0 problems\n"),
            ("grant", ["owner"], "other builder\n"),
            ("ledger", [], ledger),
            ("lint_skills", [], "lint: 0 problems\n"),
            ("records", ["read"], line),
            ("reserve_id", ["demo", "new-idea"], f"021 {repo.root}/workspace/projects/demo/items/021-new-idea\n"),
            ("review_plan", ["demo", "002", "--range", "HEAD..HEAD", "--repo", str(repo.target)],
             "review plan: size M · 2 finders (correctness; tests) · default\n"),
            ("review_status", ["--help"], "usage: review_status.py"),
            ("sandbox", ["--help"], "usage: sandbox.py"),
            ("sessions", ["view"], "Sessions:\n- builder, seen 1h ago\n  - demo/002 (deliver)\n"),
            ("slots", ["plan", "demo", "1"], "demo/002 active demo-1 · 002 deliver\n"),
            ("statusline", [], "context 12% · supervised\n"),
            ("viewer", ["--help"], "usage: viewer.py"))
        data = json.dumps({"session_id": ME, "context_window": {"used_percentage": 12}})
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            results = pool.map(lambda r: repo.run(
                script(r[0]), *r[1], cwd=cwd, stdin=data,
                CLAUDE_CODE_SESSION_ID="session-other" if r[0] == "slots" else ME), runs)
        for (name, args, expected), (code, out, err) in zip(runs, results):
            with self.subTest(script=name):
                out = out.split(" [")[0] if args == ["--help"] else out
                self.assertEqual((code, out, err), (0, repo.fill(expected), ""))
        # The status line hides import errors: without board it shows no mode, without sessions it writes no beat.
        self.assertTrue((repo.root / f"workspace/sessions/{ME}.beat").is_file())

    def test_from_the_repo_root(self):
        repo = Repo(type(self))
        self.check(repo, lambda name: f"scripts/{name}.py", repo.root)

    def test_from_another_folder(self):
        repo = Repo(type(self))
        self.check(repo, lambda name: str(repo.root / f"scripts/{name}.py"), repo.tmp)


if __name__ == "__main__":
    unittest.main()
