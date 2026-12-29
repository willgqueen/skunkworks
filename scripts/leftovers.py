"""What closed items left behind, the deliver.md Plan and review verdicts, and log lines outside the vocabulary
(docs/workspace.md#log-vocabulary)."""
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common  # noqa: E402
from common import PHASE_EVENT, item_paths, item_ref, local_config, pad, parse_item  # noqa: E402

TASK_LINE = re.compile(rf"task \d+ committed {common.SHA} · \d+ files, \+\d+/-\d+")
APPLIED_LINE = re.compile(rf"task \d+ applied (?:{common.SHA} · \d+ files, \+\d+/-\d+|none · 0 files, \+0/-0)")
VERDICT = re.compile(rf"review: (passed|failed|incomplete)[^@]*@({common.SHA})\b")


def review_rounds(log):
    """Review rounds counted by docs/criteria.md's review round cap: `passed` and `failed` verdicts."""
    return sum(bool((m := VERDICT.match(e)) and m.group(1) != "incomplete") for _, e in log)


def plan_section(folder):
    path = folder / "deliver.md"
    return common.section(path.read_text() if path.exists() else "", "Plan") or ""


def deliver_plan(folder):
    """(base sha, worktree) from the folder's deliver.md Plan, each None if absent. The worktree counts only as a
    workspace/worktrees/<repo>/<branch> path."""
    body = plan_section(folder)
    base = re.search(rf"^- \*\*Branch:\*\*.*?\bfrom \S+ @ ({common.SHA})\b", body, re.M)
    tree = re.search(r"^- \*\*Worktree:\*\* `?(workspace/worktrees/[^`\s/]+/[^`\s]+)", body, re.M)
    return base and base.group(1), tree and tree.group(1)


def plan_branch(folder):
    m = re.search(r"^- \*\*Branch:\*\* `?([^`\s,]+)`?,", plan_section(folder), re.M)
    return m and m.group(1)


def worktree_dirs(folder):
    if (folder / ".git").exists():
        yield folder
    elif folder.is_dir() and not folder.is_symlink():
        for child in sorted(folder.iterdir()):
            yield from worktree_dirs(child)


def merged_branches(repo):
    """Local branches merged into origin's default branch, other than it and those checked out in any worktree.
    None if the repo has no origin or can't be read. Local refs only, never fetches."""
    git = lambda *args: subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    try:
        remotes = git("remote")
    except OSError:
        return None
    if remotes.returncode or "origin" not in remotes.stdout.split():
        return None
    default = git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD").stdout.strip().removeprefix("origin/")
    default = default or "main"
    merged = git("for-each-ref", "--merged", f"refs/remotes/origin/{default}", "--format=%(refname:short)", "refs/heads")
    trees = git("worktree", "list", "--porcelain")
    if merged.returncode or trees.returncode:
        return None
    checked = re.findall(r"^branch refs/heads/(.+)$", trees.stdout, re.M)
    return [b for b in merged.stdout.split() if b != default and b not in checked]


def leftovers(workspace):
    """(kind, name) for what closed items left behind: review folders and Tidy evidence of no open item, worktrees
    and merged local branches no open item's deliver.md names. Repos come from project.md Repos lines; unreadable
    ones are skipped."""
    open_ids, titles, branches = set(), set(), set()
    for path in item_paths(workspace, archived=False):
        try:
            meta, _ = parse_item(path)
        except ValueError:
            open_ids.add(item_ref(path))
            continue
        if meta["status"] not in ("done", "dropped"):
            open_ids.add((item_ref(path)[0], pad(meta["id"])))
            titles.add(meta["title"])
            branches.add(plan_branch(path.parent))
    found = []
    for folder in sorted(p for p in (workspace / "reviews").glob("*") if p.is_dir()):
        tidy = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-tidy(?:-\d+)?", folder.name)
        if tidy and f"Tidy {tidy.group(1)}" not in titles:
            found.append(("review folder", f"reviews/{folder.name}"))
        elif not re.match(r"\d{4}-\d{2}-\d{2}-", folder.name):
            found += [("review folder", f"reviews/{folder.name}/{d.name}") for d in sorted(folder.iterdir())
                      if d.is_dir() and (folder.name, pad(d.name)) not in open_ids]
    root = workspace / "worktrees"
    for tree in worktree_dirs(root):
        parts = tree.relative_to(root).parts
        if len(parts) > 1 and "/".join(parts[1:]) not in branches:
            found.append(("worktree", f"worktrees/{'/'.join(parts)}"))
    repos = {}
    for folder in common.project_dirs(workspace):
        try:
            body = common.section((folder / "project.md").read_text(), "Repos") or ""
        except (UnicodeDecodeError, OSError):
            continue
        for name, repo in re.findall(r"^- `?([^`:\s]+)`?: (/[^,\s]+)", body, re.M):
            repos.setdefault(repo, name)
    for repo, name in repos.items():
        found += [("branch", f"{name}:{b}") for b in merged_branches(repo) or [] if b not in branches]
    return found


def log_checks(workspace):
    """(<project>/<id>, issue) for open items whose log breaks the vocabulary (docs/workspace.md#log-vocabulary)."""
    logs = {}
    for path in item_paths(workspace):
        project, _ = item_ref(path)
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        logs.setdefault((project, pad(meta["id"])), (meta, log, path))
    found = []
    for (project, item_id), (meta, log, path) in sorted(logs.items()):
        if common.archived(path) or meta["status"] in ("done", "dropped"):
            continue
        ref, approved = f"{project}/{item_id}", {}
        task_line = APPLIED_LINE if local_config(meta) else TASK_LINE
        for date, e in log:
            m = PHASE_EVENT.match(e)
            if m:
                phase, event = m.groups()
                if event in ("approved", "auto-approved", "waived"):
                    approved[phase] = event
                elif event == "reopened":
                    approved.pop(phase, None)
                elif event == "revised" and phase in approved:
                    found.append((ref, f'{date}: "{phase} revised" after "{phase} {approved[phase]}" with no "{phase} reopened"'))
            if e.startswith("task ") and not task_line.fullmatch(e):
                found.append((ref, f'{date}: task line not in the vocabulary: "{e}"'))
            m = re.match(r"check deferred to (\d+)\b(?! \(from)", e)
            if m:
                target = pad(m.group(1))
                if target == item_id:
                    found.append((ref, f'{date}: deferral to itself, not in the "check deferred to {target} (from <origin id>)" form'))
                elif (project, target) not in logs:
                    found.append((ref, f"{date}: deferred to {target}, which doesn't exist"))
                elif not any((r := re.match(r"check deferred to (\d+) \(from (\d+)\b", t))
                             and (pad(r.group(1)), pad(r.group(2))) == (target, item_id)
                             for _, t in logs[(project, target)][1]):
                    found.append((ref, f'{date}: deferred to {target}, whose log has no '
                                       f'"check deferred to {target} (from {item_id})" line'))
        if "risk" in meta:
            verdicts = sum(bool(VERDICT.match(e)) for _, e in log)
            deliver = path.parent / "deliver.md"
            plans = len(re.findall(r"^\W*review plan:", deliver.read_text(), re.M)) if deliver.exists() else 0
            if plans < verdicts:
                found.append((ref, f"{verdicts} review verdicts but {plans} review plan lines in deliver.md"))
    return found
