import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/leak_check.py"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


class LeakCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.deny = self.tmp / "deny.txt"
        self.deny.write_text("# private names\n\nAcmeCorp\n  secretproj  \n")
        self.git("init", "-q", "-b", "main")
        self.commit("clean base", "a.txt", "nothing here\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], env=GIT_ENV,
                              check=True, capture_output=True, text=True).stdout

    def commit(self, msg, name, content):
        (self.repo / name).write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def run_check(self, *args, deny=True):
        env = {**os.environ, "LEAK_DENY": str(self.deny if deny else self.tmp / "missing.txt")}
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], env=env,
                           capture_output=True, text=True, cwd=self.repo)
        out = p.stdout + p.stderr
        for term in ("acmecorp", "secretproj"):
            self.assertNotIn(term, out.lower())
        return p.returncode, out

    def test_clean_pass(self):
        self.commit("add b", "b.txt", "fine\n")
        code, _ = self.run_check()
        self.assertEqual(code, 0)

    def test_tracked_file_hit(self):
        self.commit("add b", "b.txt", "ok\nsee AcmeCorp here\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("b.txt:2", out)

    def test_tracked_path_hit_not_printed(self):
        self.commit("add files", "AcmeCorp-notes.txt", "fine\n")
        names = self.git("ls-files").splitlines()
        n = names.index("AcmeCorp-notes.txt") + 1
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"tracked path #{n}", out)

    def test_content_hit_in_denied_path(self):
        self.commit("add files", "secretproj.txt", "ok\nacmecorp\n")
        n = self.git("ls-files").splitlines().index("secretproj.txt") + 1
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"tracked path #{n}:2", out)

    def test_binary_file_skipped(self):
        (self.repo / "bin").write_bytes(b"\0acmecorp")
        self.git("add", "bin")
        self.git("commit", "-q", "-m", "binary")
        self.assertEqual(self.run_check()[0], 0)

    def test_commit_message_hit(self):
        self.commit("work for SecretProj\n\nbody", "b.txt", "fine\n")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)

    def test_commit_message_body_hit(self):
        self.commit("subject\n\nfor acmecorp", "b.txt", "fine\n")
        self.assertEqual(self.run_check()[0], 1)

    def test_commit_before_origin_main_not_scanned(self):
        self.git("checkout", "-q", "main")
        self.commit("old acmecorp message", "b.txt", "fine\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "later")
        self.commit("add c", "c.txt", "fine\n")
        self.assertEqual(self.run_check()[0], 0)

    def test_branch_name_hit(self):
        self.git("checkout", "-q", "-b", "feat/acmecorp-thing")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("branch name", out)

    def test_no_origin_main_skips_commit_scan(self):
        self.commit("acmecorp message", "b.txt", "fine\n")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, out = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("commit scan skipped", out)

    def test_repo_option(self):
        self.commit("add b", "b.txt", "acmecorp\n")
        env = {**os.environ, "LEAK_DENY": str(self.deny)}
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--repo", str(self.repo)],
                           env=env, capture_output=True, text=True, cwd=self.tmp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("b.txt:1", p.stdout)

    def test_missing_deny_file(self):
        self.commit("acmecorp", "b.txt", "acmecorp\n")
        code, out = self.run_check(deny=False)
        self.assertEqual(code, 0)
        self.assertIn("no deny list", out)

    def test_comments_and_blanks_ignored(self):
        self.deny.write_text("# acmecorp\n\n   \n")
        self.commit("acmecorp", "b.txt", "acmecorp\n")
        self.assertEqual(self.run_check()[0], 0)

    def test_comment_line_is_not_a_term(self):
        self.deny.write_text("# note\n")
        self.commit("a note", "b.txt", "# note\n")
        self.assertEqual(self.run_check()[0], 0)

    def test_text_mode(self):
        f = self.tmp / "pr.md"
        f.write_text("title\n\nmentions SECRETPROJ\n")
        code, out = self.run_check("--text", str(f))
        self.assertEqual(code, 1)
        self.assertIn("text:3", out)
        f.write_text("all fine\n")
        self.assertEqual(self.run_check("--text", str(f))[0], 0)

    def test_text_mode_skips_git_scan(self):
        self.commit("add b", "b.txt", "acmecorp\n")
        f = self.tmp / "pr.md"
        f.write_text("fine\n")
        self.assertEqual(self.run_check("--text", str(f))[0], 0)


if __name__ == "__main__":
    unittest.main()
