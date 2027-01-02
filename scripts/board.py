"""Show the board: every open workspace item, its next action and who it waits on.

Implements the Next action table in docs/process.md#next-action, using only
item.md frontmatter and the log vocabulary (docs/workspace.md#log-vocabulary).
Change both together.

Usage:
    python3 -I scripts/board.py                      markdown board
    python3 -I scripts/board.py --json               the same, as JSON
    python3 -I scripts/board.py --item <project>/<id or slug>  one item, as JSON
    python3 -I scripts/board.py --waiting            the rows waiting on you, each active run with its id, projects,
                                                     start and owner (this session, in charge or not), and the problems
    python3 -I scripts/board.py --policy <project>   the project's effective mode, gate and merge policy
    python3 -I scripts/board.py --covered <project>  the tickets of its open items that are active or waiting on you,
                                                     one per line, in board order
    python3 -I scripts/board.py --run-stop           the stop condition that fired for the grant run, if any
    python3 -I scripts/board.py --next-start         the backlog item (<project>/<id>) the grant run starts next, if any,
                                                     less those a slot or a reserved place has (scripts/slots.py)
    python3 -I scripts/board.py --run <project or run id>  with --run-stop or --next-start: that run, a run id tried
                                                     first; else this session's (runs.find_run). No active run: exit 3;
                                                     several, listed: exit 2
    python3 -I scripts/board.py --session <id>       with --waiting, --run-stop or --next-start: this session's id,
                                                     else $CLAUDE_CODE_SESSION_ID; with the last two, items another
                                                     fresh session claims don't wait on Claude, but for --run-stop
                                                     those the grant's slots (workspace/slots.json) hold or are assigned
    python3 -I scripts/board.py --pr <url>           the item (<project>/<id>) whose log opened that PR, if any
    python3 -I scripts/board.py --workspace <path>   use another workspace (tests)

Every mode but --item, --policy, --covered and --pr warns on stderr for each run log line it can't parse, of
that run with --run-stop or --next-start, else of every active grant.
Memory is read from $CLAUDE_CONFIG_DIR, else ~/.claude.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
# Names unused here are re-exports: other scripts, hooks and tests read them as board.<name>.
import common  # noqa: E402
from common import (PHASE_EVENT, ids, is_done_line, item_paths, item_ref, local_config, pad, parse_item,  # noqa: E402
                    threshold)
from leftovers import VERDICT, deliver_plan, leftovers, log_checks, review_rounds  # noqa: E402
from runs import (RUN_CAPS, RUN_EVENTS, RUN_LIMITS, NoRun, SeveralRuns, backlog_next, effective, find_run,  # noqa: E402
                  grant_age, grants, holding, in_charge, lapse, lapsed, policies, project_policy, render_policy,
                  run_caps, run_limits, run_stop, slot_rows, startable, unclaimed, unreserved, unstated_limits,
                  warn_unparsed)
from staleness import (STALE_DAYS, aged_deferral_days, aged_deferrals, calibration_due, consolidation_due,  # noqa: E402
                       inbox_flags, memory_dir, memory_meta, stale_days, stale_memory, stale_projects)

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORDER = {"blocked": 0, "you": 1, "active": 2, "proposed": 3}


def phases_for(kind, size):
    """Phase path by size and kind (docs/process.md#sizing)."""
    if kind in ("investigation", "initiative"):
        return ["discover", "define", "deliver"]
    return {"S": ["deliver"], "M": ["define", "deliver"]}.get(size, ["discover", "define", "develop", "deliver"])


def next_action(meta, log):
    """Return (next action, waiting on) per docs/process.md#next-action."""
    status, phase = meta["status"], meta["phase"]
    if status == "blocked":
        cause = next((e[len("blocked: "):] for _, e in reversed(log) if e.startswith("blocked:")), "see log")
        if declined := re.match(r"(discover|define|develop|deliver) approval declined\b", cause):
            p = declined.group(1)
            return ("Re-approve (/deliver)" if p == "deliver" else f"Re-approve or revise (/{p})"), "you"
        return f"Resolve the block ({cause}), then resume", "you"
    if phase != "deliver":
        rest = [e for _, e in log if not e.startswith(("handoff:", "go:"))]
        if rest and rest[-1].startswith("waiting on you:"):
            return rest[-1][len("waiting on you: "):].strip() or "See the log", "you"
        if rest and rest[-1].startswith("answered:"):
            return f"Apply the answers (/{phase})", "claude"
    events = [m.group(2) for _, e in log if (m := PHASE_EVENT.match(e)) and m.group(1) == phase]
    # docs/criteria.md#phase-state: deliver's authorization can never be waived.
    approvals = ("approved",) if phase == "deliver" else ("approved", "auto-approved", "waived")
    last_approval = max((i for i, e in enumerate(events) if e in approvals), default=-1)
    last_reopen = max((i for i, e in enumerate(events) if e == "reopened"), default=-1)
    if last_approval > last_reopen:
        latest = "approved"
    else:
        drafting = [e for e in events if e in ("drafted", "revised", "reopened")]
        latest = drafting[-1] if drafting else None
    if phase == "deliver":
        deliver_lines = [e for _, e in log if e.startswith(("deliver authorized", "review:", "merged", "task ",
                                                            "PR opened", "waiting on ", "unblocked", "answered"))]
        last = deliver_lines[-1] if deliver_lines else ""
        # What passed without the user is reviewed at the PR, or at the merge report when local only.
        auto = not local_config(meta) and any(
            re.match(r"\w+ auto-(?:approved|decided)\b|\w+ waived: grant:|deliver authorized: standing\b", e) for _, e in log)
        where = "PR" if any(e.startswith("PR opened") for _, e in log) else "merge report"
        flag = f" · review auto-decisions in the {where}" if auto else ""
        if last.startswith("waiting on you:"):
            what = last[len("waiting on you: "):].strip() or "See the log"
            return what + (flag if "merge" in what.lower() else ""), "you"
        if last.startswith("waiting on items:"):
            return f"Wait for items {last[len('waiting on items: '):].strip()}", "items"
        if not any(e.startswith("deliver authorized") for e in deliver_lines):
            return "Run /deliver: plan, then one approval", "claude"
        if last.startswith("review: incomplete"):
            return "Finish the review (/review)", "claude"
        if last.startswith("review: failed"):
            return "Fix the findings (/deliver), or accept them", "you"
        if last.startswith("review:") and local_config(meta):
            return "Resume /deliver (close)", "claude"
        if last.startswith("review:"):
            return "Merge, or resume /deliver" + flag, "you"
        return "Resume /deliver", "claude"
    if latest is None:
        return f"Run /{phase}", "claude"
    if latest == "reopened":
        return f"Revise {phase}.md (/{phase})", "claude"
    if latest in ("drafted", "revised"):
        return f"Answer and approve the {phase} gate", "you"
    path = phases_for(meta["kind"], meta["size"])
    later = path[path.index(phase) + 1:] if phase in path else ["deliver"]
    return f"Run /{later[0]}", "claude"


def find_workspace(start=ROOT):
    """The live workspace: the nearest folder at or above start that holds workspace/projects,
    so scripts run from a deliver worktree still read the real one."""
    for folder in [start, *start.parents]:
        if (folder / "workspace/projects").is_dir():
            return folder / "workspace"
    return start / "workspace"


def tickets(value):
    """(ticket ids, problem or None) from item.md's `tickets:` inline list."""
    if not value or re.fullmatch(r"\[\s*\]", value):
        return [], None
    listed = re.fullmatch(r"\[(.*)\]", value)
    if not listed:
        return [], f"tickets {value!r} isn't an inline list like [ABC-1]"
    found, bad = [], []
    for entry in listed.group(1).split(","):
        entry = entry.strip()
        if len(entry) > 1 and entry[0] == entry[-1] and entry[0] in "\"'":
            entry = entry[1:-1]
        if not re.fullmatch(r"[A-Za-z0-9._-]+", entry):
            bad.append(entry)
        elif entry not in found:
            found.append(entry)
    return found, f"bad tickets {', '.join(map(repr, bad))} (allowed: letters, digits, . _ -)" if bad else None


def all_statuses(workspace):
    """(project, id) -> (status, parent) for every readable item, open or archived."""
    found = {}
    for path in item_paths(workspace):
        project, _ = item_ref(path)
        try:
            meta, _ = parse_item(path)
        except ValueError:
            continue
        found[(project, pad(meta["id"]))] = (meta["status"], (ids(meta.get("parent")) or [None])[0])
    return found


def item_risk(meta):
    """Risk areas from item.md's `risk:` (docs/criteria.md#building-blocks). "unknown" stands for a missing value
    on M or L, or a bad value, and counts as a risk area."""
    value = meta.get("risk", "")
    if not value:
        return [] if meta.get("size") == "S" else ["unknown"]
    if value.lower() == "none" or value == "[]":
        return []
    listed = re.fullmatch(r"\[(.*)\]", value)
    areas = [a.strip().strip("\"'") for a in listed.group(1).split(",")] if listed else [value]
    if any(not a or a.lower() == "none" or re.search(r"[\[\]\"']", a) for a in areas):
        return ["unknown"]
    return areas


def generated_files(criteria_path):
    """docs/criteria.md#building-blocks: the files only scripts write, or None if unreadable."""
    text = criteria_path.read_text() if criteria_path.exists() else ""
    m = re.search(r"^- \*\*Generated files\*\*.*?:(.*)$", text, re.M)
    return (re.findall(r"`([^`]+)`", m.group(1)) or None) if m else None


def collect(workspace, today=None, criteria_path=ROOT / "docs/criteria.md", now=None):
    items, problems = [], []
    today = today or datetime.date.today()
    days = stale_days(criteria_path)
    statuses = all_statuses(workspace)
    closed = ("done", "dropped")
    for path in sorted(item_paths(workspace, archived=False)):
        project, _ = item_ref(path)
        try:
            meta, log = parse_item(path)
        except ValueError as err:
            problems.append(f"{path.relative_to(workspace)}: {err}")
            continue
        if meta["status"] in closed:
            continue
        action, waiting = next_action(meta, log)
        pending = [d for d in ids(meta.get("depends_on")) if statuses.get((project, d), ("",))[0] not in closed]
        if pending and meta["status"] != "blocked":
            if meta["phase"] == "deliver" or action == "Run /deliver":
                action, waiting = f"Wait for items {', '.join(pending)}", "items"
            else:
                action += f" · after {', '.join(pending)}"
        own = pad(meta["id"])
        kids = [s for (proj, kid), (s, parent) in statuses.items() if proj == project and parent == own and kid != own]
        if kids:
            action += f" · children: {sum(s in closed for s in kids)}/{len(kids)}"
        last = max([d for d, text in log if not text.startswith("handoff:")] or [meta.get("created", "")])
        try:
            stale = bool(days) and meta["status"] in ("proposed", "active") and (today - datetime.date.fromisoformat(last)).days > days
        except ValueError:
            stale = False
            problems.append(f"{path.relative_to(workspace)}: bad date {last!r}")
        linked, bad = tickets(meta.get("tickets"))
        if bad:
            problems.append(f"{path.relative_to(workspace)}: {bad}")
        group = "blocked" if meta["status"] == "blocked" else "you" if waiting == "you" else \
            "active" if meta["status"] == "active" else "proposed"
        items.append({"project": project, "id": meta["id"], "title": meta["title"], "kind": meta["kind"],
                      "size": meta["size"], "phase": meta["phase"], "status": meta["status"],
                      "next": action, "waiting_on": waiting, "group": group,
                      "parent": (ids(meta.get("parent")) or [None])[0], "depends_on": ids(meta.get("depends_on")),
                      "tickets": linked, "stale": stale, "review_rounds": review_rounds(log),
                      "risk": item_risk(meta), "deps_met": not pending,
                      "path": str(path.parent.relative_to(workspace.parent))})
    items.sort(key=lambda i: (i["project"], ORDER[i["group"]], i["id"]))
    active = grants(workspace)
    policies(workspace, problems, active, now, criteria_path)
    if active:
        problems += [f"run limit {name} not stated in docs/criteria.md#operating-modes; using {default}"
                     for name, default in unstated_limits(criteria_path)]
    for project in sorted({p for g in active for p in g["projects"]}):
        held = [g["id"] for g in active if project in g["projects"]]
        if len(held) > 1:
            run = holding(active, project, now, criteria_path)
            applies = "" if lapsed(run, now, criteria_path) else f"; {run['id']} applies there"
            problems.append(f"grants: {project} is held by {len(held)} active runs ({', '.join(held)}){applies}")
    problems += [f"grants: {g['id']} has lapsed ({why}); end it"
                 for g in active if (why := lapse(g, now, criteria_path))]
    return nest(items, problems), problems


def covered(items, project):
    """Ticket ids of the project's items that are active or waiting on you (docs/process.md#board-check)."""
    return list(dict.fromkeys(t for i in items if i["project"] == project and
                              (i["status"] == "active" or i["waiting_on"] == "you") for t in i["tickets"]))


def pr_item(workspace, url):
    """<project>/<id> of the open or archived item whose log has `PR opened <url>`, else None."""
    for path in sorted(item_paths(workspace)):
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        if any(e == f"PR opened {url}" for _, e in log):
            return f"{item_ref(path)[0]}/{meta['id']}"
    return None


def nest(items, problems=None):
    """Children follow their open parent, in board order. Items in a parent cycle (or their own parent) sit at top
    level once, with a `parent cycle` problem."""
    parents = {(i["project"], i["id"]): (i["project"], i["parent"]) for i in items}
    def cyclic(key):
        seen, at = set(), parents[key]
        while at in parents and at not in seen:
            if at == key:
                return True
            seen.add(at)
            at = parents[at]
        return False
    loop = {key for key in parents if cyclic(key)}
    if problems is not None:
        problems += [f"parent cycle: {project}/{i}" for project, i in sorted(loop)]
    top = [i for i in items if (i["project"], i["parent"]) not in parents or (i["project"], i["id"]) in loop]
    out, placed = [], set()
    def place(item, depth):
        key = (item["project"], item["id"])
        if key in placed:
            return
        placed.add(key)
        item["depth"] = depth
        out.append(item)
        for child in (c for c in items if c["parent"] == item["id"] and c["project"] == item["project"]
                      and (c["project"], c["id"]) not in loop):
            place(child, depth + 1)
    for item in top:
        place(item, 0)
    return out


def inbox_entries(workspace):
    inbox = workspace / "inbox.md"
    return [line for line in inbox.read_text().splitlines() if line.startswith("- ")] if inbox.exists() else []


def tables(items):
    out = []
    for project in sorted({i["project"] for i in items}):
        out += [f"## {project}", "", "| ID | Title | Kind | Size | Phase | Status | Next action | Waiting on |",
                "|---|---|---|---|---|---|---|---|"]
        for i in (i for i in items if i["project"] == project):
            title = f"{i['title']} ({', '.join(i['tickets'])})" if i["tickets"] else i["title"]
            out.append(f"| {'↳ ' * i['depth']}{i['id']} | {title} | {i['kind']} | {i['size']} | {i['phase']} | {i['status']} "
                       f"| {i['next']} | {i['waiting_on']} |")
        out.append("")
    return out


def waiting(items):
    return [i for i in items if i["waiting_on"] == "you"]


def render_waiting(items, problems=(), active=(), workspace=None, me=None, now=None,
                   criteria_path=ROOT / "docs/criteria.md"):
    """Only the rows waiting on you, then the active grants, each with its owner as session me sees it, and the problems
    (kept after compaction by a SessionStart hook)."""
    waiting_rows = [{**i, "depth": 0} for i in waiting(items)]
    out = ["\n".join(tables(waiting_rows)).rstrip() if waiting_rows else "Nothing is waiting on you."]
    for grant in active:
        why = lapse(grant, now, criteria_path)
        label = f"Grant (lapsed: {why})" if why else "Grant"
        who, owner = "no owner", grant["owner"]
        if owner:
            who = f"owner {owner['name'] or owner['id']}"
            if owner["id"] == me:
                who += " (this session)"
            elif not in_charge(workspace, grant, now):
                who += " (not in charge)"
        out.append(f"{label}: {grant['words']} (run {grant['id']}: {', '.join(grant['projects'])}, "
                   f"since {grant['start']}, {who})")
    return "\n".join(out + [f"Problem: {p}" for p in problems])


def render(items, problems, inbox, calibration, projects=(), inbox_flag=(), consolidation=None, checks=(), memory=(),
           deferrals=(), leftovers=()):
    out = tables(items)
    if not items:
        out += ["No open items.", ""]
    out.append(f"Inbox: {inbox} {'entry' if inbox == 1 else 'entries'}")
    if inbox_flag:
        out.append("Inbox needs triage (run /hq inbox): " + "; ".join(inbox_flag))
    if consolidation:
        out.append("Consolidation due (run /hq tidy backlog): " + "; ".join(
            f"{name}: {', '.join(reasons)}" for name, reasons in consolidation.items()))
    stale = [f"{i['project']}/{i['id']}" for i in items if i["stale"]]
    if stale:
        out.append("Stale: " + ", ".join(stale))
    if projects:
        out.append("Stale project.md (refresh with /repo-context): " + ", ".join(
            f"{name} ({'no refresh date' if value is None else value})" for name, value in projects))
    if memory:
        out.append("Stale memory: " + ", ".join(name + " (missing)" * missing for name, missing in memory))
    if deferrals:
        out.append("Deferred checks waiting: " + ", ".join(f"{ref} ({n}, oldest {date})" for ref, n, date in deferrals))
    if leftovers:
        out.append("Leftovers: " + ", ".join(f"{kind} {name}" for kind, name in leftovers))
    if calibration:
        out.append("Calibration due (run /hq tidy): " + "; ".join(calibration))
    for p in problems:
        out.append(f"Problem: {p}")
    out += [f"Log check: {ref}: {issue}" for ref, issue in checks]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", type=pathlib.Path, default=find_workspace())
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--item", help="<project>/<id>")
    parser.add_argument("--waiting", action="store_true", help="print the rows waiting on you, the runs and the problems")
    parser.add_argument("--policy", metavar="PROJECT", help="print the project's effective policy")
    parser.add_argument("--covered", metavar="PROJECT", help="print the tickets its active or waiting-on-you items cover")
    parser.add_argument("--run-stop", action="store_true", help="print the grant run's stop condition")
    parser.add_argument("--next-start", action="store_true", help="print the backlog item the grant run starts next")
    parser.add_argument("--run", metavar="PROJECT|RUN", help="the run for --run-stop and --next-start")
    parser.add_argument("--pr", metavar="URL", help="print the item whose log opened this PR")
    parser.add_argument("--session", metavar="ID", help="this session's id, for --waiting, --run-stop and --next-start")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    me = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if args.pr is not None:
        if not args.pr.strip():
            parser.error("--pr needs a url")
        if found := pr_item(workspace, args.pr):
            print(found)
        return 0
    if project := args.policy or args.covered:
        if not common.project_dir(workspace, project).is_dir():
            print(f"board.py: no project {project}", file=sys.stderr)
            return 1
    if args.policy:
        print(render_policy(project_policy(workspace, args.policy)))
        return 0
    items, problems = collect(workspace)
    if args.covered:
        for ticket in covered(items, args.covered):
            print(ticket)
        return 0
    if args.run_stop or args.next_start:
        try:
            run = find_run(workspace, me, args.run)
        except (NoRun, SeveralRuns) as err:
            print(f"board.py: {err}", file=sys.stderr)
            return 3 if isinstance(err, NoRun) else 2
        warn_unparsed(run)
        if args.run_stop:
            if fired := run_stop(workspace, run, items, datetime.datetime.now(), me=me):
                print(fired)
        elif not lapsed(run) and (found := backlog_next(workspace, run, unreserved(workspace, items), me=me)):
            print(f"{found['project']}/{found['id']}")
        return 0
    active = grants(workspace)
    if not args.item:
        for grant in active:
            warn_unparsed(grant)
    if args.item:
        project, _, item_id = args.item.partition("/")
        match = [i for i in items if i["project"] == project and
                 (i["id"] == pad(item_id) or i["path"].endswith(f"-{item_id}"))]
        if not match:
            print(json.dumps({"error": f"no open item {args.item}"}))
            return 1
        print(json.dumps(match[0], indent=2))
        return 0
    if args.waiting:
        print(render_waiting(items, problems, active, workspace, me))
        return 0
    calibration = calibration_due(workspace, ROOT / "docs/criteria.md", problems=problems)
    common.read_thresholds(ROOT / "docs/criteria.md", [("stale-item", STALE_DAYS)], "context", problems)
    projects = stale_projects(workspace, criteria_path=ROOT / "docs/criteria.md", problems=problems)
    memory = stale_memory(memory_dir(ROOT), criteria_path=ROOT / "docs/criteria.md", problems=problems)
    deferrals = aged_deferrals(workspace, criteria_path=ROOT / "docs/criteria.md", problems=problems)
    entries = inbox_entries(workspace)
    flags = inbox_flags(entries, ROOT / "docs/criteria.md", problems=problems)
    consolidation = consolidation_due(workspace, ROOT / "docs/criteria.md", problems=problems, calibration=calibration)
    checks = log_checks(workspace)
    left = leftovers(workspace)
    if args.json:
        print(json.dumps({"items": items, "inbox": len(entries), "inbox_flags": flags, "calibration_due": calibration,
                          "consolidation_due": consolidation,
                          "stale_projects": [{"project": n, "refreshed": v} for n, v in projects],
                          "stale_memory": [{"file": f, "missing": m} for f, m in memory],
                          "aged_deferrals": [{"item": r, "count": n, "oldest": d} for r, n, d in deferrals],
                          "leftovers": [{"kind": k, "name": n} for k, n in left],
                          "policy": policies(workspace),
                          "problems": problems, "log_checks": [{"item": r, "issue": i} for r, i in checks]}, indent=2))
    else:
        print(render(items, problems, len(entries), calibration, projects, flags, consolidation, checks, memory,
                     deferrals, left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
