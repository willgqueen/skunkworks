import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.helpers import GIT, clean_env, git, patch_git_env  # noqa: E402


class Helpers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.index, self.git_dir = self.tmp / "hook-index", self.tmp / "hook-dir"
        patch = mock.patch.dict(os.environ, GIT_INDEX_FILE=str(self.index), GIT_DIR=str(self.git_dir),
                                CLAUDE_CODE_SESSION_ID="caller")
        patch.start()
        self.addCleanup(patch.stop)
        self.before = dict(os.environ)

    def commit(self, env=None):
        git(self.repo, "init", "-q", env=env)
        (self.repo / "a.txt").write_text("a\n")
        git(self.repo, "add", "a.txt", env=env)
        git(self.repo, "commit", "-q", "-m", "x", env=env)

    def assertCommittedInRepo(self, env=None):
        self.assertEqual(git(self.repo, "log", "-1", "--format=%an <%ae> %cn <%ce>", env=env),
                         "t <t@example.com> t <t@example.com>")
        self.assertEqual(git(self.repo, "ls-files", env=env), "a.txt")
        self.assertTrue((self.repo / ".git/index").exists())
        self.assertFalse(self.index.exists())
        self.assertFalse(self.git_dir.exists())

    def test_patched_environment_ignores_callers_git_variables_until_cleanup(self):
        case = unittest.TestCase()
        patch_git_env(case, **GIT)
        self.commit()
        self.assertCommittedInRepo()
        case.doCleanups()
        self.assertEqual(dict(os.environ), self.before)

    def test_clean_environment_ignores_callers_git_variables_and_leaves_them_set(self):
        env = clean_env(**GIT)
        self.commit(env)
        self.assertCommittedInRepo(env)
        self.assertEqual(dict(os.environ), self.before)

    def test_patched_environment_drops_and_sets_the_named_variables_until_cleanup(self):
        case = unittest.TestCase()
        patch_git_env(case, drop=("CLAUDE_CODE_SESSION_ID",), GIT_CEILING_DIRECTORIES=str(self.tmp))
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", os.environ)
        self.assertEqual(os.environ["GIT_CEILING_DIRECTORIES"], str(self.tmp))
        case.doCleanups()
        self.assertEqual(dict(os.environ), self.before)

    def test_a_failing_git_command_raises(self):
        with self.assertRaises(subprocess.CalledProcessError):
            git(self.repo, "not-a-command", env=clean_env())


if __name__ == "__main__":
    unittest.main()
