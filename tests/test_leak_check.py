import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/leak_check.py"
GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def env(**extra):
    # Without the caller's GIT_* variables (a pre-commit hook sets GIT_INDEX_FILE).
    return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **GIT, **extra}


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
        return subprocess.run(["git", "-C", str(self.repo), *args], env=env(),
                              check=True, capture_output=True, text=True).stdout

    def commit(self, msg, name, content):
        (self.repo / name).write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def run_check(self, *args, deny=True, cwd=None):
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), *args],
                           env=env(LEAK_DENY=str(self.deny if deny else self.tmp / "missing.txt")),
                           capture_output=True, text=True, cwd=cwd or self.repo)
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

    def test_binary_file_skipped_in_index(self):
        (self.repo / "bin").write_bytes(b"\0acmecorp")
        self.git("add", "bin")
        self.git("commit", "-q", "-m", "binary")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(self.run_check()[0], 0)

    def test_binary_file_in_commit(self):
        (self.repo / "bin").write_bytes(b"\0acmecorp")
        self.git("add", "bin")
        self.git("commit", "-q", "-m", "binary")
        self.assertEqual(self.run_check()[0], 1)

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

    def origin_head(self, target):
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", target)

    def commit_and_clean(self):
        self.commit("add b", "b.txt", "acmecorp\n")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.commit("clean b", "b.txt", "fine\n")
        return sha

    def assert_only_hit(self, sha):
        code, out = self.run_check()
        self.assertEqual((code, out.strip()), (1, f"leak check: denied term at commit {sha}"))

    def test_commits_ahead_of_default_branch_scanned_without_origin_main(self):
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.origin_head("refs/remotes/origin/trunk")
        self.assert_only_hit(self.commit_and_clean())

    def test_default_branch_wins_over_origin_main(self):
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.origin_head("refs/remotes/origin/trunk")
        sha = self.commit_and_clean()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assert_only_hit(sha)

    def test_origin_head_naming_missing_ref_falls_back_to_origin_main(self):
        self.origin_head("refs/remotes/origin/gone")
        self.assert_only_hit(self.commit_and_clean())

    def test_origin_head_at_local_branch_falls_back_to_origin_main(self):
        self.origin_head("refs/heads/feature")
        self.assert_only_hit(self.commit_and_clean())

    def test_origin_head_reaching_local_branch_through_origin_ref_falls_back(self):
        self.git("symbolic-ref", "refs/remotes/origin/x", "refs/heads/feature")
        self.origin_head("refs/remotes/origin/x")
        self.assert_only_hit(self.commit_and_clean())

    def test_origin_head_at_plain_commit_falls_back_to_origin_main(self):
        sha = self.commit_and_clean()
        self.git("update-ref", "refs/remotes/origin/HEAD", "HEAD")
        self.assert_only_hit(sha)

    def test_local_branch_named_like_origin_main_is_not_the_base(self):
        sha = self.commit_and_clean()
        self.git("update-ref", "refs/heads/origin/main", "HEAD")
        self.git("update-ref", "refs/tags/origin/main", "HEAD")
        self.assert_only_hit(sha)

    def test_origin_head_at_local_branch_without_origin_main_skips_commit_scan(self):
        self.origin_head("refs/heads/feature")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.commit_and_clean()
        code, out = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("leak check: no origin/main, commit scan skipped\n", out)

    def test_repo_option(self):
        self.commit("add b", "b.txt", "acmecorp\n")
        code, out = self.run_check("--repo", str(self.repo), cwd=self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("b.txt:1", out)

    def test_staged_content_hit(self):
        (self.repo / "a.txt").write_text("acmecorp\n")
        self.git("add", "a.txt")
        (self.repo / "a.txt").write_text("nothing here\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("a.txt:1", out)

    def test_term_in_intermediate_commit(self):
        self.commit("add b", "b.txt", "acmecorp\n")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.commit("clean b", "b.txt", "fine\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)
        self.assertNotIn("b.txt", out)

    def test_renamed_path_in_commit(self):
        self.commit("add b", "b.txt", "fine\n")
        self.git("mv", "b.txt", "secretproj.txt")
        self.git("commit", "-q", "-m", "rename")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.git("mv", "secretproj.txt", "c.txt")
        self.git("commit", "-q", "-m", "rename back")
        back = self.git("rev-parse", "--short", "HEAD").strip()
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)
        self.assertNotIn(f"commit {back}", out)

    def test_deleting_denied_path_is_clean(self):
        self.git("checkout", "-q", "main")
        self.commit("add", "secretproj.txt", "acmecorp\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "later")
        self.git("rm", "-q", "secretproj.txt")
        self.git("commit", "-q", "-m", "remove")
        self.assertEqual(self.run_check()[0], 0)

    def test_empty_file_with_denied_path_in_commit(self):
        self.commit("add", "secretproj.txt", "")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.git("rm", "-q", "secretproj.txt")
        self.git("commit", "-q", "-m", "remove")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)

    def test_merge_resolution_scanned(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("side", "s.txt", "fine\n")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "a.txt").write_text("acmecorp\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "merge")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.commit("clean a", "a.txt", "nothing here\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(out.strip(), f"leak check: denied term at commit {sha}")

    def test_binary_attributed_file_in_commit(self):
        self.commit("attrs", ".gitattributes", "*.dat -diff\n")
        self.commit("add", "x.dat", "acmecorp\n")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.commit("clean", "x.dat", "fine\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)

    def test_control_char_in_commit(self):
        self.commit("note\x01 here", "b.txt", "x\x01y\nacmecorp\n")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        self.commit("clean", "b.txt", "fine\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn(f"commit {sha}", out)

    def test_submodule_skipped_without_misalignment(self):
        sha = self.git("rev-parse", "HEAD").strip()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{sha},sub2")
        (self.repo / "z.txt").write_text("ok\nacmecorp\n")
        self.git("add", "z.txt")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("z.txt:2", out)
        self.assertNotIn("sub", out)

    def test_missing_object_does_not_crash(self):
        (self.repo / "n.txt").write_text("fine\n")
        self.git("add", "-N", "n.txt")
        (self.repo / "z.txt").write_text("acmecorp\n")
        self.git("add", "z.txt")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("z.txt:1", out)

    def test_deleted_but_tracked_file_scanned(self):
        self.git("checkout", "-q", "main")
        self.commit("add b", "b.txt", "acmecorp\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "later")
        (self.repo / "b.txt").unlink()
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("b.txt:1", out)

    def test_symlink_text_hit(self):
        os.symlink("acmecorp-target", self.repo / "link")
        self.git("add", "link")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("link:1", out)

    def test_ignores_callers_git_variables(self):
        index = self.tmp / "hook-index"
        with mock.patch.dict(os.environ, GIT_INDEX_FILE=str(index), GIT_DIR=str(self.tmp / "none")):
            self.commit("add b", "b.txt", "acmecorp\n")
            code, out = self.run_check()
        self.assertFalse(index.exists())
        self.assertEqual(code, 1)
        self.assertIn("b.txt:1", out)

    def test_deny_list_with_bom(self):
        self.deny.write_text("acmecorp\n", encoding="utf-8-sig")
        self.commit("add b", "b.txt", "acmecorp\n")
        self.assertEqual(self.run_check()[0], 1)

    def test_undecodable_deny_list_fails(self):
        self.deny.write_bytes("acmecorp\n".encode("utf-16"))
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("not valid UTF-8", out)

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
