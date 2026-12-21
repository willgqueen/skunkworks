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


class VersionNotice(unittest.TestCase):
    TESTED = "Deny tested interactively: 2026-12-01, Claude Code 2.1.341, foreground and background denied\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.doc = pathlib.Path(tmp.name) / "agents.md"
        self.doc.write_text("# Agents\n\n" + self.TESTED)

    def notice(self, stdout="2.1.341 (Claude Code)\n", code=0, error=None):
        def run(cmd, **kw):
            self.assertEqual(cmd, ["claude", "--version"])
            self.assertEqual(kw["timeout"], session_check.TIMEOUT)
            if error:
                raise error
            return subprocess.CompletedProcess(cmd, code, stdout=stdout)
        return session_check.version_notice(self.doc, run)

    def test_differs(self):
        self.assertEqual(self.notice("2.1.400 (Claude Code)\n"),
                         "Claude Code 2.1.400 differs from 2.1.341, the version the agent-launch deny was tested on; "
                         "re-test it (docs/agents.md).")

    def test_matches(self):
        self.assertIsNone(self.notice())

    def test_claude_unreadable(self):
        for kw in ({"error": FileNotFoundError()}, {"error": subprocess.TimeoutExpired("claude", 5)},
                   {"stdout": "", "code": 1}, {"stdout": ""}):
            with self.subTest(**kw):
                self.assertIsNone(self.notice(**kw))

    def test_tested_line_missing(self):
        self.doc.write_text("# Agents\n")
        self.assertIsNone(self.notice("2.1.400 (Claude Code)\n"))
        self.doc.unlink()
        self.assertIsNone(self.notice("2.1.400 (Claude Code)\n"))

    def test_real_doc_has_tested_line(self):
        lines = (ROOT / "docs/agents.md").read_text().splitlines()
        self.assertTrue(any(session_check.TESTED.match(line) for line in lines))


class Main(unittest.TestCase):
    def run_main(self, msg, notice=None):
        out = io.StringIO()
        with mock.patch.object(session_check, "message", return_value=msg), \
                mock.patch.object(session_check, "version_notice", return_value=notice), contextlib.redirect_stdout(out):
            session_check.main()
        return out.getvalue()

    def test_prints_hook_json(self):
        self.assertEqual(json.loads(self.run_main("m")), {
            "systemMessage": "m", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "m"}})

    def test_silent_when_none(self):
        self.assertEqual(self.run_main(None), "")

    def test_combines_both(self):
        self.assertEqual(json.loads(self.run_main("m", "v")), {
            "systemMessage": "m\nv", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "m\nv"}})

    def test_notice_alone(self):
        self.assertEqual(json.loads(self.run_main(None, "v"))["systemMessage"], "v")


class Registered(unittest.TestCase):
    def test_session_start_hooks(self):
        hooks = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]["SessionStart"]
        commands = {h["matcher"]: [c["command"] for c in h["hooks"]] for h in hooks}
        self.assertEqual(commands, {
            "compact": ['python3 -I "$CLAUDE_PROJECT_DIR"/scripts/board.py --waiting'],
            "startup|resume|clear": ['python3 -I "$CLAUDE_PROJECT_DIR"/scripts/session_check.py'],
            "startup|resume|clear|compact": ['python3 -I "$CLAUDE_PROJECT_DIR"/scripts/sessions.py start']})


if __name__ == "__main__":
    unittest.main()
