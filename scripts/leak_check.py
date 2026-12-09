"""Fail if a term from the private deny list appears in tracked files, commit
messages ahead of origin/main, or the branch name. Reports locations only,
never the term (nor a path containing it: `tracked path #N`, N = 1-based
position in `git ls-files`).

Usage:
    python3 -I scripts/leak_check.py [--repo PATH]   scan the repo
    python3 -I scripts/leak_check.py --text FILE     scan one file (PR title/body)
The list is ~/.claude/skunkworks/deny.txt, or $LEAK_DENY: one term per line,
`#` comments and blank lines ignored, matched case-insensitively.
"""
import argparse
import os
import pathlib
import subprocess
import sys

DENY = pathlib.Path(os.environ.get("LEAK_DENY") or "~/.claude/skunkworks/deny.txt").expanduser()


def load_terms(path):
    lines = (l.strip() for l in path.read_text(encoding="utf-8", errors="ignore").splitlines())
    return [l.lower() for l in lines if l and not l.startswith("#")]


def hit(text, terms):
    low = text.lower()
    return any(t in low for t in terms)


def hit_lines(text, terms):
    return [n for n, l in enumerate(text.splitlines(), 1) if hit(l, terms)]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def scan_repo(repo, terms):
    found = []
    names = [n for n in git(repo, "ls-files", "-z").decode("utf-8", "ignore").split("\0") if n]
    for i, name in enumerate(names, 1):
        label = name
        if hit(name, terms):
            label = f"tracked path #{i}"
            found.append(label)
        try:
            data = (repo / name).read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue
        found += [f"{label}:{n}" for n in hit_lines(data.decode("utf-8", "ignore"), terms)]
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", "origin/main"],
                      capture_output=True).returncode:
        print("leak check: no origin/main, commit scan skipped")
    else:
        log = git(repo, "log", "--format=%h%x00%B%x01", "origin/main..HEAD").decode("utf-8", "ignore")
        for entry in log.split("\x01"):
            sha, _, body = entry.strip().partition("\0")
            if sha and hit(body, terms):
                found.append(f"commit {sha}")
    if hit(git(repo, "branch", "--show-current").decode("utf-8", "ignore"), terms):
        found.append("branch name")
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", type=pathlib.Path)
    ap.add_argument("--text", type=pathlib.Path)
    args = ap.parse_args(argv)
    if not DENY.is_file():
        print("leak check: no deny list, skipped")
        return 0
    terms = load_terms(DENY)
    if args.text:
        text = args.text.read_text(encoding="utf-8", errors="ignore")
        found = [f"text:{n}" for n in hit_lines(text, terms)]
    else:
        repo = args.repo or pathlib.Path(git(".", "rev-parse", "--show-toplevel").decode().strip())
        found = scan_repo(repo.resolve(), terms)
    for f in found:
        print(f"leak check: denied term at {f}")
    if found:
        return 1
    print("leak check: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
