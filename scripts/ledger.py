"""The change ledger: every change made through the toolkit, distilled.

One entry per committed task or merge (from item logs and deliver.md tasks),
grouped under its item. Items without such lines get one entry from their
Outcome; a closed local-config item gets a fixed one, since its records can name
local paths or a client. Grants are listed by their start, never in the changelog. See
docs/how-to.md#see-what-changed.

Usage:
    python3 -I scripts/ledger.py [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--project P]
    python3 -I scripts/ledger.py --changelog [--item ID]
        write CHANGELOG.md for skunkworks: done or merged items, plus item ID if given. With ID, run it in
        the item's worktree: it first checks every commit since deliver.md's base sha, except generated-only
        ones, has a `task <n> committed` line, and writes nothing if not.
"""
import argparse
import datetime
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import common  # noqa: E402

ROOT = board.ROOT


def entries(workspace):
    items = []
    for path in board.item_paths(workspace):
        project, _ = common.item_ref(path)
        try:
            meta, log = board.parse_item(path)
        except ValueError:
            continue
        folder = path.parent
        deliver = (folder / "deliver.md").read_text() if (folder / "deliver.md").exists() else ""
        develop = (folder / "develop.md").read_text() if (folder / "develop.md").exists() else ""
        sha = rf"`?{common.SHA}`?"
        tasks = {n: re.sub(rf"(?:\s+\({sha}(?:,\s*{sha})*\)|\s*\(story: [^)]*\))+$", "", t)
                 for n, t in re.findall(r"^- \[x\] (\d+)\. (.+)$", (common.section(deliver, "Tasks") or "").strip(), re.M)}
        changes, notes, committed = [], [], {}
        for date, line in log:
            if m := re.match(r"task (\d+) committed (\S+)", line):
                n, ref = m.groups()
                if n not in committed:
                    committed[n] = (tasks.get(n, f"Task {n}"), [])
                    changes.append(committed[n])
                if ref not in [r for _, r in committed[n][1]]:
                    committed[n][1].append((date, ref))
            elif m := re.match(r"merged (\S+)( \(autonomous\))?", line):
                changes.append(("Merged" + (m.group(2) or ""), [(date, m.group(1))]))
            elif line.startswith("ledger: "):
                notes.append(line[len("ledger: "):])
        done = [d for d, l in log if board.is_done_line(l)]
        decisions = re.findall(r"^### D\d+: (.+)\n- \*\*Kind:\*\* significant", develop, re.M)
        if board.local_config(meta) and (not changes or any(re.match(r"task \d+ applied\b", l) for _, l in log)):
            changes, notes, decisions = [], [], []
            if meta["status"] == "done":
                changes.append(("Local config changed", [(done[-1] if done else log[-1][0], "")]))
        elif not changes and meta["status"] == "done":
            # Bootstrap items closed without per-task commit lines.
            outcome = [l for l in (common.section(deliver, "Outcome") or "").strip().splitlines()
                       if l.strip() and not l.startswith(("<!--", "#", "|"))]
            changes.append((outcome[0] if outcome else "Done", [(done[-1] if done else log[-1][0], "")]))
        if not changes:
            continue
        items.append({"project": project, "id": meta["id"], "title": meta["title"], "kind": meta["kind"],
                      "size": meta["size"], "status": meta["status"],
                      "merged": any(s.startswith("Merged") for s, _ in changes), "repos": meta.get("repos", ""), "changes": changes,
                      "notes": notes, "decisions": decisions, "date": max(d for _, cs in changes for d, _ in cs)})
    return sorted(items, key=lambda i: (i["date"], i["project"], i["id"]), reverse=True)


SECRETS = re.compile("|".join([
    r"\b(?:sk|pk|rk)[-_][\w-]{16,}|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{20,}|\b(?:hf|npm)_\w{20,}",
    r"\bxox[abprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}",
    r"\beyJ[\w-]{10,}\.[\w-]{10,}\.|-----BEGIN [A-Z ]*PRIVATE KEY|\bBearer\s+\S{12,}",
    r"(?i:(?:password|passwd|secret|token|(?:api|access|private|secret)[_-]?key)[\\\"']*\s*[=:]\s*\S+)",
    r"\b\w+://[^/\s:@]+:[^/\s@]+@",
]))
SENSITIVE = re.compile("|".join([
    SECRETS.pattern,
    r"/Users/|/home/|/var/folders/|(?<![\w.])~/",
    r"[\w.+-]+@[A-Za-z][\w-]*\.[A-Za-z]{2,}",
    r"(?<![.\w])[\w-]+(?:\.[\w-]+)*\.(?:local|internal|corp|lan|intranet)\b(?!\.)",
]))


def render(items, since=None, until=None, project=None, grants=()):
    """grants: board.grants(..., include_ended=True); their words are never shown."""
    blocks = []
    for i in items:
        changes = []
        for summary, commits in i["changes"]:
            hit = [(d, r) for d, r in commits if (not since or d >= since) and (not until or d <= until)]
            if hit:
                changes.append((max(d for d, _ in hit), summary, ", ".join(r for _, r in hit if r)))
        if not changes or (project and i["project"] != project):
            continue
        repos = ", ".join(re.findall(r"[\w.-]+", i["repos"] or "")) or "no repo"
        out = [f"## {max(c[0] for c in changes)} · {i['project']} · {repos} · {i['id']} {i['title']} ({i['kind']}, {i['size']})"]
        out += [f"- {d} {summary}" + (f" ({ref})" if ref else "") for d, summary, ref in changes]
        out += [f"- Decision: {d}" for d in i["decisions"]]
        out += [f"- Note: {n}" for n in i["notes"]]
        blocks.append((i["date"], out))
    for g in grants:
        day = g["start"][:10]
        if (since and day < since) or (until and day > until) or (project and project not in g["projects"]):
            continue
        end = f"ended {g['ended']}" + (f": {g['reason']}" if g["reason"] else "") if g["ended"] else "active"
        blocks.append((day, [f"## {day} · {', '.join(g['projects']) or 'no project'} · Grant", f"- {g['start']}, {end}"]))
    blocks.sort(key=lambda b: b[0], reverse=True)
    return "\n".join(line for _, out in blocks for line in out + [""]) or "No changes in range."


def write_changelog(items, path, item=None):
    """Write skunkworks' done or merged entries, plus item, to path, refusing if any line looks sensitive (docs/criteria.md#building-blocks)."""
    item = item and common.pad(item)
    items = [i for i in items if i["project"] == "skunkworks"
             and (i["status"] == "done" or i["merged"] or common.pad(i["id"]) == item)]
    if not items:
        return ["no skunkworks entries found: wrong workspace?"]
    body = render(items, project="skunkworks")
    problems = [line for line in body.splitlines() if SENSITIVE.search(line)]
    if not problems:
        path.write_text("# Changelog\n\nskunkworks' own changes, generated by `scripts/ledger.py --changelog`.\n\n" + body + "\n")
    return problems


class CheckError(Exception):
    pass


def git(*args):
    try:
        out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    except OSError as err:
        raise CheckError(f"git unavailable: {err.strerror}")
    if out.returncode:
        raise CheckError(f"git {args[0]} failed: {out.stderr.strip()}")
    return out.stdout


def unlogged(workspace, item):
    """(sha, subject) of each commit since the item's base sha that touches more than generated files and has no
    `task <n> committed` line. Raises CheckError when that can't be read or ROOT isn't the item's worktree."""
    paths = sorted(common.project_dir(workspace, "skunkworks").glob(f"items/{item}-*/item.md")) + \
        sorted(workspace.glob(f"archive/skunkworks/{item}-*/item.md"))
    if not paths:
        raise CheckError(f"no item folder for {item}")
    _, log = board.parse_item(paths[0])
    base, tree = board.deliver_plan(paths[0].parent)
    if not base:
        raise CheckError("no base sha in deliver.md's Plan")
    if not tree:
        raise CheckError("no worktree in deliver.md's Plan")
    if (workspace.parent / tree).resolve() != ROOT.resolve():
        raise CheckError(f"not run from the item's worktree ({tree})")
    generated = board.generated_files(ROOT / "docs/criteria.md")
    if generated is None:
        raise CheckError("can't read the generated files in docs/criteria.md")
    logged = [m.group(1) for _, line in log if (m := re.match(rf"task \d+ committed `?({common.SHA})", line))]
    missing = []
    for commit in git("log", "--format=%x00%H %s", "--name-only", f"{base}..HEAD").split("\0")[1:]:
        head, *files = [f for f in commit.splitlines() if f]
        sha, _, subject = head.partition(" ")
        if any(f not in generated for f in files) and not any(sha.startswith(s) for s in logged):
            missing.append((sha, subject))
    return missing


def iso_date(value):
    try:
        return str(datetime.date.fromisoformat(value))
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value}")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--workspace", type=pathlib.Path, default=board.find_workspace())
    p.add_argument("--since", type=iso_date)
    p.add_argument("--until", type=iso_date)
    p.add_argument("--project")
    p.add_argument("--changelog", action="store_true")
    p.add_argument("--item", help="with --changelog: also include this skunkworks item, however far along")
    a = p.parse_args()
    if a.item and not a.changelog:
        p.error("--item requires --changelog")
    workspace = a.workspace.resolve()
    item = None
    if a.item:
        item = common.pad(a.item.strip())
        if ("skunkworks", item) not in board.all_statuses(workspace):
            print(f"no skunkworks item {a.item} in {workspace}; nothing written", file=sys.stderr)
            return 1
        try:
            missing = unlogged(workspace, item)
        except CheckError as err:
            print(f"can't check: {err}; nothing written", file=sys.stderr)
            return 1
        if missing:
            print("commits without a `task <n> committed` line; nothing written:", file=sys.stderr)
            for sha, subject in missing:
                print(f"- {sha[:7]} {subject}", file=sys.stderr)
            return 1
    items = entries(workspace)
    if a.changelog:
        problems = write_changelog(items, ROOT / "CHANGELOG.md", item)
        for p_ in problems:
            print(f"possible sensitive content, not written: {p_}")
        if problems:
            return 1
        print("CHANGELOG.md written")
    else:
        print(render(items, a.since, a.until, a.project, board.grants(workspace, include_ended=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
