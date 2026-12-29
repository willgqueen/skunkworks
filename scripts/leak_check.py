"""Fail when a term from the private deny list reaches the repo.

Scans staged content and tracked paths (the index), what each commit ahead of
the default branch (`origin/HEAD`'s, else `origin/main`) adds (lines, paths,
message), and the branch name. Reports locations only, never the term (nor a path
containing it: `tracked path #N`, N = 1-based position in `git ls-files`).

Usage:
    python3 -I scripts/leak_check.py [--repo PATH]   scan the repo
    python3 -I scripts/leak_check.py --text FILE     scan one file (PR title/body)
The list is ~/.claude/skunkworks/deny.txt, or $LEAK_DENY: one term per line,
`#` comments and blank lines ignored, matched case-insensitively.
Hooked amends can't drop a term from HEAD: check the index is clean, then --no-verify or reset --soft HEAD~1.
"""
import argparse
import os
import pathlib
import secrets
import subprocess
import sys

DENY = pathlib.Path(os.environ.get("LEAK_DENY") or "~/.claude/skunkworks/deny.txt").expanduser()


def load_terms(path):
    lines = (l.strip() for l in path.read_text(encoding="utf-8-sig").splitlines())
    return [l.lower() for l in lines if l and not l.startswith("#")]


def hit(text, terms):
    low = text.lower()
    return any(t in low for t in terms)


def hit_lines(text, terms):
    return [n for n, l in enumerate(text.splitlines(), 1) if hit(l, terms)]


def git(repo, *args, input=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=input,
                          capture_output=True, check=True).stdout


def blobs(repo, shas):
    out = git(repo, "cat-file", "--batch", input="".join(f"{s}\n" for s in shas).encode())
    pos = 0
    for _ in shas:
        nl = out.index(b"\n", pos)
        head = out[pos:nl].split()
        if head[-1] == b"missing":
            pos = nl + 1
            yield b""
            continue
        end = nl + 1 + int(head[2])
        yield out[nl + 1:end]
        pos = end + 1


def scan_index(repo, terms):
    found = []
    entries = [e for e in git(repo, "ls-files", "-s", "-z").decode("utf-8", "ignore").split("\0") if e]
    meta = [e.partition("\t") for e in entries]
    blob_shas = [m.split()[1] for m, _, _ in meta if not m.startswith("160000")]
    data = iter(blobs(repo, blob_shas))
    for i, (m, _, name) in enumerate(meta, 1):
        label = name
        if hit(name, terms):
            label = f"tracked path #{i}"
            found.append(label)
        if m.startswith("160000"):
            continue
        blob = next(data)
        if b"\0" not in blob:
            found += [f"{label}:{n}" for n in hit_lines(blob.decode("utf-8", "ignore"), terms)]
    return found


def default_ref(repo):
    def run(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True)

    head = os.fsdecode(run("symbolic-ref", "-q", "refs/remotes/origin/HEAD").stdout).rstrip("\n")
    # A local branch as the base would hide its unpushed commits.
    refs = [head] if head.startswith("refs/remotes/origin/") else []
    for ref in [*refs, "refs/remotes/origin/main"]:
        if not run("rev-parse", "--verify", "-q", f"{ref}^{{commit}}").returncode:
            return ref
    return None


def scan_commits(repo, terms, base):
    mark = secrets.token_hex(16)
    log = git(repo, "-c", "core.quotePath=false", "log", "-p", "-U0", "--no-color", "--no-ext-diff",
              "--no-textconv", "--text", "--diff-merges=first-parent", f"--format={mark}%h%x00%B%x00",
              f"{base}..HEAD").decode("utf-8", "ignore")
    found = []
    for entry in log.split(mark)[1:]:
        sha, body, patch = entry.split("\0", 2)
        added, header = [], ""
        for l in patch.split("\n"):
            if l.startswith("diff --git "):
                header = l
            elif l.startswith("new file mode"):
                added.append(header)
            elif l.startswith(("+", "rename to ", "copy to ")):
                added.append(l)
        if hit(body, terms) or any(hit(l, terms) for l in added):
            found.append(f"commit {sha}")
    return found


def scan_repo(repo, terms):
    found = scan_index(repo, terms)
    base = default_ref(repo)
    if base:
        found += scan_commits(repo, terms, base)
    else:
        print("leak check: no origin/main, commit scan skipped")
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
    try:
        terms = load_terms(DENY)
    except UnicodeDecodeError:
        print("leak check: deny list is not valid UTF-8")
        return 1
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
