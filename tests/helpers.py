import os
import subprocess
from unittest import mock

GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def clean_env(**extra):
    # A pre-commit hook's GIT_INDEX_FILE would aim the tests' git at the caller's index.
    return {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, **extra}


def git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo), *args], env=env,
                          check=True, capture_output=True, text=True).stdout.strip()


def patch_git_env(case, drop=(), **extra):
    env = {k: v for k, v in clean_env().items() if k not in drop}
    patch = mock.patch.dict(os.environ, {**env, **extra}, clear=True)
    patch.start()
    case.addCleanup(patch.stop)
