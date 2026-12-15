import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import session_check  # noqa: E402

GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class SessionCheck(unittest.TestCase):
    def setUp(self):
        # Without the caller's GIT_* variables (a pre-commit hook sets GIT_INDEX_FILE).
        patch = mock.patch.dict(os.environ, clear=True, values={
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **GIT})
        patch.start()
        self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name).resolve()
        os.environ["GIT_CEILING_DIRECTORIES"] = str(self.tmp)
        self.origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.other))
        self.push(1)
        self.repo = self.tmp / "repo"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.repo))

    def push(self, n):
        for _ in range(n):
            git(self.other, "commit", "-q", "--allow-empty", "-m", "c")
        git(self.other, "push", "-q", "origin", "HEAD:main")

    def check(self, path=None, **kw):
        return session_check.message(path or self.repo, **kw)

    def test_behind_on_default_branch(self):
        self.push(2)
        head, files = git(self.repo, "rev-parse", "HEAD"), sorted(p.name for p in self.repo.iterdir())
        self.assertEqual(self.check(), f"skunkworks' main is 2 commits behind origin/main. "
                                       f"Update: git -C {self.repo} pull --ff-only")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(sorted(p.name for p in self.repo.iterdir()), files)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_behind_on_other_branch(self):
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.push(1)
        self.assertEqual(self.check(), "skunkworks' feature branch lacks 1 commit from origin/main.")

    def test_behind_on_detached_head(self):
        git(self.repo, "checkout", "-q", "--detach")
        self.push(2)
        self.assertEqual(self.check(), "skunkworks' detached HEAD lacks 2 commits from origin/main.")

    def test_update_hint_quotes_path(self):
        spaced = self.tmp / "my repo"
        git(self.tmp, "clone", "-q", str(self.origin), str(spaced))
        self.push(1)
        self.assertTrue(self.check(spaced).endswith(f"Update: git -C '{spaced}' pull --ff-only"))

    def test_even(self):
        self.assertIsNone(self.check())

    def test_no_origin(self):
        git(self.repo, "remote", "remove", "origin")
        self.assertIsNone(self.check())

    def test_fetch_failure(self):
        self.push(1)
        git(self.repo, "fetch", "-q")
        git(self.repo, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        stale = (self.repo / ".git/FETCH_HEAD").stat().st_mtime + session_check.MAX_AGE
        self.assertIsNone(self.check(now=lambda: stale))

    def test_timeout(self):
        self.assertEqual(session_check.TIMEOUT, 5)
        git(self.repo, "remote", "set-url", "origin", "ssh://example.invalid/r.git")
        git(self.repo, "config", "core.sshCommand", "sleep 3;")
        start = time.monotonic()
        self.assertIsNone(self.check(timeout=0.5))
        self.assertLess(time.monotonic() - start, 2)

    def test_fetch_has_no_controlling_terminal(self):
        with mock.patch.object(session_check.subprocess, "run") as run:
            session_check.fetch(self.repo / ".git", 1)
        self.assertTrue(run.call_args.kwargs["start_new_session"])
        self.assertNotIn("GIT_SSH_COMMAND", run.call_args.kwargs["env"])

    def test_not_a_git_repo(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertIsNone(self.check(plain))

    def test_recent_fetch_head_skips_fetch(self):
        git(self.repo, "fetch", "-q")
        self.push(1)
        fetched = (self.repo / ".git/FETCH_HEAD").stat().st_mtime
        with mock.patch.object(session_check, "fetch") as fetch:
            self.assertIsNone(self.check(now=lambda: fetched + session_check.MAX_AGE - 1))
        fetch.assert_not_called()
        self.assertIn("1 commit ", self.check(now=lambda: fetched + session_check.MAX_AGE))

    def test_from_worktree_measures_main_checkout(self):
        tree = self.tmp / "tree"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/x", str(tree))
        self.push(1)
        self.assertEqual(self.check(tree), f"skunkworks' main is 1 commit behind origin/main. "
                                           f"Update: git -C {self.repo} pull --ff-only")

    def test_default_branch_falls_back_to_main(self):
        git(self.repo, "remote", "set-head", "origin", "-d")
        self.push(1)
        self.assertIn("behind origin/main", self.check())


class Main(unittest.TestCase):
    def run_main(self, msg):
        out = io.StringIO()
        with mock.patch.object(session_check, "message", return_value=msg), contextlib.redirect_stdout(out):
            session_check.main()
        return out.getvalue()

    def test_prints_hook_json(self):
        self.assertEqual(json.loads(self.run_main("m")), {
            "systemMessage": "m", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "m"}})

    def test_silent_when_none(self):
        self.assertEqual(self.run_main(None), "")


class Registered(unittest.TestCase):
    def test_session_start_hooks(self):
        hooks = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]["SessionStart"]
        commands = {h["matcher"]: [c["command"] for c in h["hooks"]] for h in hooks}
        self.assertEqual(commands, {
            "compact": ['python3 -I "$CLAUDE_PROJECT_DIR"/scripts/board.py --waiting'],
            "startup|resume|clear": ['python3 -I "$CLAUDE_PROJECT_DIR"/scripts/session_check.py']})


if __name__ == "__main__":
    unittest.main()
