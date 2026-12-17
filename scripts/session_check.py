"""SessionStart hook: says when skunkworks' main checkout lacks commits from origin's default branch,
and when the installed Claude Code differs from the version on docs/agents.md's `Deny tested interactively:` line.

Measures the main checkout (from --git-common-dir), never a worktree. Fetches origin at most once
an hour (FETCH_HEAD age), within a time limit; its only writes are the fetch's refs.
Each notice is skipped on any failure (no git repo, no origin, fetch error, timeout, no `claude`, no tested line);
prints nothing when neither fires, and always exits 0.

Usage: python3 -I scripts/session_check.py
"""
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
TIMEOUT = 5
MAX_AGE = 3600
TESTED = re.compile(r"Deny tested interactively: \S+, Claude Code ([^,\s]+),")


def git(common, *args, timeout=TIMEOUT):
    return subprocess.run(["git", "--git-dir", str(common), *args], capture_output=True, text=True,
                          timeout=timeout, check=True).stdout.strip()


def fetch(common, timeout):
    subprocess.run(["git", "--git-dir", str(common), "fetch", "--prune", "--quiet", "--no-auto-maintenance",
                    "--no-recurse-submodules", "origin"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, start_new_session=True,
                   timeout=timeout, check=True)


def message(path=ROOT, now=time.time, timeout=TIMEOUT):
    """The message for the user, or None when even or anything fails."""
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--git-common-dir"],
                             capture_output=True, text=True, timeout=timeout, check=True).stdout.strip()
        common = (pathlib.Path(path) / out).resolve()
        git(common, "remote", "get-url", "origin")
        stamp = common / "FETCH_HEAD"
        if not stamp.exists() or now() - stamp.stat().st_mtime >= MAX_AGE:
            fetch(common, timeout)
        try:
            default = git(common, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
        except subprocess.CalledProcessError:
            default = "main"
        count = int(git(common, "rev-list", "--count", f"HEAD..refs/remotes/origin/{default}"))
        try:
            branch = git(common, "symbolic-ref", "--short", "HEAD")
        except subprocess.CalledProcessError:
            branch = None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not count:
        return None
    commits = f"{count} commit{'s' if count != 1 else ''}"
    if branch == default:
        return (f"skunkworks' {branch} is {commits} behind origin/{default}. "
                f"Update: git -C {shlex.quote(str(common.parent))} pull --ff-only")
    return f"skunkworks' {f'{branch} branch' if branch else 'detached HEAD'} lacks {commits} from origin/{default}."


def version_notice(doc=ROOT / "docs" / "agents.md", run=subprocess.run, timeout=TIMEOUT):
    """A notice when installed Claude Code differs from the version the deny was tested on, else None."""
    try:
        tested = next((m[1] for line in pathlib.Path(doc).read_text().splitlines() if (m := TESTED.match(line))), None)
        if not tested:
            return None
        out = run(["claude", "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)
        installed = out.stdout.split()[0] if not out.returncode else None
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    if not installed or installed == tested:
        return None
    return (f"Claude Code {installed} differs from {tested}, the version the agent-launch deny was tested on; "
            "re-test it (docs/agents.md).")


def main():
    msg = "\n".join(m for m in (message(), version_notice()) if m)
    if msg:
        print(json.dumps({"systemMessage": msg,
                          "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
