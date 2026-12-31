"""The slot record: hq's background sessions ("slots") in <workspace>/slots.json (docs/process.md#parallel-sessions).

Rows are keyed by session id: project, number, name, item (<project>/<id>, or null), owner {id, name}, grant (the
grant file's stem), listed, replaced and ending. `runs` holds each run's entry by grant stem: `relaunches`, each
replacement attempt's UTC time by <project>/<number>, and `renames`, `on` or `off`; a run without one reads as no
attempts and `on`. An attempt prunes its run's times outside the restart window. A write drops an entry no row names
once its run has ended and a run started later lists one of its projects, or once its grant file is gone. A record
with one run's `relaunches` and `renames` at the top, for its `run`, is read as that run's entry. A slot's name is
`<prefix>-<k> · <id> <phase>`, the prefix `sk` for skunkworks, else the project name; `k` is the lowest number free
among the project's rows not replaced.

Usage:
    python3 -I scripts/slots.py add <name> <project>/<id> [--replaces SID | --renames SID]
        waits up to the launch wait for the name to list in `claude agents --json` under a session id not in the
        record, then records its row and prints the id; else prints `not listed`, recording no row, exit 4.
        --replaces records an attempt for the slot's number either way, and marks SID's row replaced once the new
        slot lists; --renames records the copy without counting
    python3 -I scripts/slots.py plan <project> <n>
        prints up to n of the project's items for new slots, each `<project>/<id> <status> <name>`, by
        docs/criteria.md's Carry-on start rule (board.py --next-start's), less items another fresh session claims or
        the record assigns, the plan's own proposed picks counted against the starts cap; none under a lapsed grant,
        and no proposed one while another of the grant's projects has a free active item waiting on Claude; with
        fewer than n, then `only <k> of <n>: <reason>`
    python3 -I scripts/slots.py next <sid>
        assigns the slot the pick plan would print first, printing its line, else prints `none` and clears its item
    python3 -I scripts/slots.py drop <sid>
        removes the row
    python3 -I scripts/slots.py end <sid|all>
        marks the row, or every row this session may write, ending
    python3 -I scripts/slots.py adopt
        sets every row's owner to this session, once grant.py owner set made it the active grant's owner
    python3 -I scripts/slots.py owner
        prints this session's row's owner, `<id> <name or id>`; exit 1 without a row
    python3 -I scripts/slots.py check
        per dead slot of those table shows (listed `failed` or `stopped`, or unlisted once listed), by its record
        row: `remove <sid>`; then, for an ending or itemless row, or any row under a lapsed grant, `release <sid>
        <scope>` per scope its session files hold and `drop <sid>`; for an item another fresh session holds, `drop
        <sid>`; for an item no longer waiting on Claude (board items), the releases and `drop <sid>`; else `replace
        <sid> <item>`, or `escalate <sid> <item> <last state>` once the number's attempts in the restart window
        reach the restart budget. Exit 2 when the listing fails. Needs no session id
    python3 -I scripts/slots.py rename <sid> <project>/<id>
        for a listed slot not `failed` or `stopped`, the item its row's: `claude --resume <sid> --bg --name <new>
        --permission-mode auto "/hq slot <item>"`, <new> the slot's name for the item's phase, then waits up to the
        rename wait for <new> to list, even when that call can't run or times out. Under a new session id: records
        it and marks the old row ending, its item cleared, in one write; then runs `claude rm` on the old session,
        drops its row and prints the new id. An old session not removed (as for stop) keeps that row and is named on
        stderr; `stop` retries it. Under the same id (a stopped session doesn't resume in place, so renames are
        unreliable): renames the row, sets renames off and prints `renamed in place; renames off`. Not listed:
        `claude rm <new>`, unless the last listing was unreadable, sets renames off and prints `rename failed`, exit
        4; stderr says when a copy may still be running (a failed call or an unreadable listing). With renames off:
        prints `renames off`, exit 4. A dead or unlisted slot is a bad argument
    python3 -I scripts/slots.py stop <sid|all>
        marks the slot's row, or every row this session may write, ending; then, one slot at a time, runs `claude
        stop` and `claude rm`, releases its claims (sessions.py release --holder) and drops its row. A slot whose
        `claude` call can't run or times out, or that a readable listing then shows neither `failed` nor `stopped`,
        keeps its row, its item cleared, and its claims; the rest still go, and it exits 2 naming each such session
        id. Another run retries them
    python3 -I scripts/slots.py table
        prints the active grant's (else the newest ended grant's) slots not replaced, each with its item's phase and
        waiting on (board items), its `claude agents --json` state and status, and its session files' freshness;
        `missing` where either has none, then `renames off: slot rename doesn't take effect` once renames are off.
        Exit 2 when the listing fails. Needs no session id
This session is CLAUDE_CODE_SESSION_ID. Every command but plan, owner, check and table writes, and is owner-only: it
passes only when this session owns the active grant, or, with none, owns a row of the newest ended grant, and then
only for that grant's rows; else exit 1. add, plan, next, rename and adopt need the active grant: exit 3 without
one. Exit 2 when --session is passed, the variable is unset or invalid, the record is unreadable, or an argument is
bad (a sid not in the record, a name without its project's `<prefix>-<k> · `). Every command takes [--workspace PATH].
Each write re-reads the record under the workspace lock and replaces the file atomically. The launch and rename
waits, restart budget and restart window come from docs/criteria.md's Slots bullet.
"""
import argparse
import datetime
import itertools
import json
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
from common import pad  # noqa: E402
import grant  # noqa: E402
import reserve_id  # noqa: E402
import sessions  # noqa: E402

CRITERIA = pathlib.Path(__file__).resolve().parent.parent / "docs/criteria.md"
DEFAULTS = {"launch wait": 30, "rename wait": 30, "restart budget": 3, "restart window": 60}
DEAD = ("failed", "stopped")
PREFIXES = {"skunkworks": "sk"}
ITEM = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)/(\d{3,})")
POLL = 1


class Refused(Exception):
    pass


def numbers(criteria=CRITERIA):
    """The Slots bullet's numbers by label; each unreadable value takes its default."""
    try:
        text = pathlib.Path(criteria).read_text()
    except (OSError, UnicodeDecodeError):
        text = ""
    got = {}
    for label, default in DEFAULTS.items():
        m = re.search(rf"Slots:\*\*.*?\*\*(\d[\d,]*(?:\.\d+)?)\*\*[^*\n]*\({label}\)", text)
        value = m and m[1].replace(",", "")
        got[label] = default if not m else float(value) if "." in value else int(value)
    return got


def prefix(project):
    return PREFIXES.get(project, project)


def slot_name(project, number, item_id, phase):
    return f"{prefix(project)}-{number} · {item_id} {phase}"


def number(project, name):
    """k from a name `<prefix>-<k> · ...` for the project, else None."""
    m = re.match(rf"{re.escape(prefix(project))}-([1-9]\d*) · \S", name)
    return int(m[1]) if m else None


def free_number(record, project):
    used = {r["number"] for r in record["rows"].values() if r["project"] == project and not r["replaced"]}
    return next(k for k in itertools.count(1) if k not in used)


def path(workspace):
    return pathlib.Path(workspace) / "slots.json"


def current(workspace):
    """The active grant's stem, else the newest ended grant's, else None."""
    found = board.grants(workspace, include_ended=True)
    return next((g["id"] for g in found if not g["ended"]), found[0]["id"] if found else None)


def valid(data):
    """Whether data holds a run's `relaunches` and `renames`."""
    return isinstance(data, dict) and isinstance(data.get("relaunches"), dict) and data.get("renames") in ("on", "off")


def load(workspace):
    p = path(workspace)
    if not p.exists():
        return {"rows": {}, "runs": {}}
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError) as err:
        raise ValueError(f"unreadable slot record: {err}") from None
    if valid(data) and "runs" not in data:
        run, only = data.pop("run", None), {key: data.pop(key) for key in ("relaunches", "renames")}
        data["runs"] = {run: only} if isinstance(run, str) else {}
    if not (isinstance(data, dict) and isinstance(data.get("rows"), dict) and isinstance(data.get("runs"), dict)
            and all(map(valid, data["runs"].values()))):
        raise ValueError("the slot record isn't {rows, runs}")
    return data


def entry(record, run):
    """The run's entry, added to the record when missing."""
    return record["runs"].setdefault(run, {"relaunches": {}, "renames": "on"})


def prune(workspace, record):
    """Drops the entries of runs that are over (the module docstring's rule)."""
    found = {g["id"]: g for g in board.grants(workspace, include_ended=True)}
    named = {r["grant"] for r in record["rows"].values()}

    def over(run):
        g = found.get(run)
        if g is None:
            return not (pathlib.Path(workspace) / f"grants/{run}.md").exists()
        return g["ended"] and any(later["start"] > g["start"] and set(later["projects"]) & set(g["projects"])
                                  for later in found.values())
    record["runs"] = {run: kept for run, kept in record["runs"].items() if run in named or not over(run)}


def authorize(workspace, record, sid, need_active=False):
    """The grant whose rows this session may write (every row for the active grant), else Refused or NoGrant."""
    found = board.grants(workspace, include_ended=True)
    live = next((g for g in found if not g["ended"]), None)
    if live:
        if grant.status(workspace, live, sid) != "mine":
            raise Refused(f"this session doesn't own grant {live['id']}")
        return live
    if need_active:
        raise grant.NoGrant("no active grant")
    if not found or not any(r["grant"] == found[0]["id"] and r["owner"]["id"] == sid for r in record["rows"].values()):
        raise Refused("no active grant, and this session owns no row of the newest ended grant")
    return found[0]


def row(record, owned, sid):
    found = record["rows"].get(sid)
    if found is None:
        raise ValueError(f"{sid} isn't in the slot record")
    if owned["ended"] and found["grant"] != owned["id"]:
        raise Refused(f"{sid} isn't a row of grant {owned['id']}")
    return found


def write(workspace, sid, edit, need_active=False):
    """edit(record, grant) under the workspace lock, after the owner check; returns its result."""
    with reserve_id.workspace_lock(workspace):
        record = load(workspace)
        out = edit(record, authorize(workspace, record, sid, need_active))
        prune(workspace, record)
        sessions._write(path(workspace), record)
    return out


def listed(listing, name, known):
    """The sessionId listed under name and not in known; None for none, or a listing of another shape."""
    for entry in listing if isinstance(listing, list) else ():
        if isinstance(entry, dict) and entry.get("name") == name and sessions.valid_id(entry.get("sessionId")) \
                and entry["sessionId"] not in known:
            return entry["sessionId"]
    return None


def add(workspace, sid, name, item, replaces=None, renames=None, listing=None, wait=None, sleep=time.sleep,
        clock=time.monotonic):
    """The new slot's session id once listed, else None."""
    m = ITEM.fullmatch(item)
    if not m:
        raise ValueError(f"item '{item}' isn't <project>/<NNN>")
    project, k = m[1], number(m[1], name)
    if k is None:
        raise ValueError(f"name '{name}' doesn't start '{prefix(project)}-<k> · '")
    old = replaces or renames

    def check(record, owned):
        if old:
            row(record, owned, old)

    record = load(workspace)
    check(record, authorize(workspace, record, sid, True))
    if replaces:
        def attempt(record, owned):
            check(record, owned)
            now = datetime.datetime.now(datetime.timezone.utc)
            since = now - datetime.timedelta(minutes=numbers()["restart window"])
            mine = entry(record, record["rows"][replaces]["grant"])
            mine["relaunches"] = {key: kept for key, times in mine["relaunches"].items()
                                  if (kept := [at for at in times if counts(at, since)])}
            mine["relaunches"].setdefault(f"{project}/{k}", []).append(now.isoformat())
        write(workspace, sid, attempt, True)
    listing = listing or sessions.agents
    deadline = clock() + (numbers()["launch wait"] if wait is None else wait)
    while not (new := listed(listing(), name, load(workspace)["rows"])) and clock() < deadline:
        sleep(max(0, min(POLL, deadline - clock())))
    if not new:
        return None

    def put(record, owned):
        if new in record["rows"]:
            return None
        if replaces in record["rows"]:
            record["rows"][replaces]["replaced"] = True
        record["rows"][new] = {"project": project, "number": k, "name": name, "item": item,
                               "owner": dict(owned["owner"]), "grant": owned["id"], "listed": True,
                               "replaced": False, "ending": False}
        return new
    return write(workspace, sid, put, True)


def ref(item):
    return f"{item['project']}/{pad(item['id'])}"


def line(item, k):
    return f"{ref(item)} {item['status']} {slot_name(item['project'], k, pad(item['id']), item['phase'])}"


def picks(workspace, live, project, record, me, n, now=None, criteria_path=CRITERIA):
    """Up to n of the project's items by Carry-on's start rule, less those the record assigns, and why fewer."""
    if project not in live["projects"]:
        return [], f"{project} isn't in grant {live['id']}"
    if lapsed := board.lapse(live, now, criteria_path):
        return [], f"the grant has lapsed ({lapsed})"
    taken = {r["item"] for r in record["rows"].values()}
    free = [i for i in board.unclaimed(workspace, board.collect(workspace, criteria_path=criteria_path)[0], me, now)
            if i["project"] in live["projects"] and ref(i) not in taken]
    left = [i for i in free if i["project"] == project]
    ready = [i for i in free if i["status"] == "active" and i["waiting_on"] == "claude"]
    others = [i for i in ready if i["project"] != project]
    out = [i for i in ready if i["project"] == project][:n]
    while len(out) < n:
        starts = [("", ref(i), "started") for i in out if i["status"] == "proposed"]
        found = board.backlog_next(workspace, {**live, "log": live["log"] + starts},
                                   others + [i for i in left if i not in out], criteria_path)
        if not found:
            break
        out.append(found)
    if len(out) == n:
        return out, None
    cap = board.run_caps(criteria_path)[1]
    started = [e for *_, e in live["log"]].count("started") + sum(i["status"] == "proposed" for i in out)
    if started >= cap:
        return out, f"the starts cap ({cap}) is reached"
    if others:
        return out, f"an active item in {others[0]['project']} comes first"
    return out, f"no other item in {project} waits on Claude or can start"


def plan(workspace, sid, project, n, now=None, criteria_path=CRITERIA):
    if n < 1:
        raise ValueError(f"n is {n}; it must be at least 1")
    live = (board.grants(workspace) or [None])[0]
    if not live:
        raise grant.NoGrant("no active grant")
    record = load(workspace)
    found, why = picks(workspace, live, project, record, sid, n, now, criteria_path)
    rows, lines = dict(record["rows"]), []
    for item in found:
        k = free_number({"rows": rows}, project)
        rows[ref(item)] = {"project": project, "number": k, "replaced": False}
        lines.append(line(item, k))
    return lines + ([f"only {len(found)} of {n}: {why}"] if why else [])


def assign(workspace, sid, target, now=None, criteria_path=CRITERIA):
    """The target slot's new line, its item set; None, its item cleared, with no item left."""
    def edit(record, owned):
        r = row(record, owned, target)
        found = picks(workspace, owned, r["project"], record, sid, 1, now, criteria_path)[0]
        r["item"] = ref(found[0]) if found else None
        return line(found[0], r["number"]) if found else None
    return write(workspace, sid, edit, True)


def drop(workspace, sid, target):
    def edit(record, owned):
        row(record, owned, target)
        del record["rows"][target]
    write(workspace, sid, edit)


def targets(record, owned, target):
    """The sids `target` names: one row's, or for `all` every row the owned grant lets this session write."""
    if target != "all":
        row(record, owned, target)
        return [target]
    return [k for k, r in record["rows"].items() if not owned["ended"] or r["grant"] == owned["id"]]


def end(workspace, sid, target):
    """The sids marked ending."""
    def edit(record, owned):
        found = targets(record, owned, target)
        for k in found:
            record["rows"][k]["ending"] = True
        return found
    return write(workspace, sid, edit)


def claude(*args):
    """Runs `claude <args>`; a nonzero exit (already stopped or removed) is ignored."""
    try:
        subprocess.run(["claude", *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        raise ValueError(f"claude {args[0]}: {err}") from None


def remove(sid, commands, run, listing):
    """Runs each `claude <command> <sid>`; why the session may still be there, else None. An unreadable listing
    counts as gone."""
    try:
        for command in commands:
            run(command, sid)
    except ValueError as err:
        return str(err)
    alive = any(isinstance(e, dict) and e.get("sessionId") == sid and e.get("state") not in DEAD
                for e in listing() or ())
    return "still listed" if alive else None


def stop(workspace, sid, target, run=None, listing=None):
    run, listing, failed = run or claude, listing or sessions.agents, []
    for k in end(workspace, sid, target):
        why = remove(k, ("stop", "rm"), run, listing)
        if why:
            failed.append(f"{k} ({why})")
        else:
            for scope in next((sessions._scopes(s) for s in sessions.read(workspace) if s["id"] == k), []):
                sessions.release_holder(sid, k, scope, workspace=workspace)

        def edit(record, owned):
            if not why:
                record["rows"].pop(k, None)
            elif k in record["rows"]:
                record["rows"][k]["item"] = None
        write(workspace, sid, edit)
    if failed:
        raise ValueError(f"not stopped: {', '.join(failed)}")


def rename(workspace, sid, target, item, listing=None, run=None, wait=None, sleep=time.sleep,
           clock=time.monotonic, criteria_path=CRITERIA):
    """What hq reports: the copy's new session id, `renamed in place; renames off`, `rename failed` or `renames off`."""
    run, listing, record = run or claude, listing or sessions.agents, load(workspace)
    r = row(record, authorize(workspace, record, sid, True), target)
    m = ITEM.fullmatch(item)
    if not m or r["item"] != item:
        raise ValueError(f"item '{item}' isn't {target}'s assigned item")
    if entry(record, r["grant"])["renames"] == "off":
        return "renames off"
    agent = shown(record, r["grant"], listing())[1].get(target)
    if not agent or agent.get("state") in DEAD:
        raise ValueError(f"{target} isn't alive")
    phase = next((i["phase"] for i in board.collect(workspace, criteria_path=criteria_path)[0] if ref(i) == item),
                 None)
    if not phase:
        raise ValueError(f"{item} isn't an open item")
    new = slot_name(m[1], r["number"], m[2], phase)
    failed = None
    try:
        run("--resume", target, "--bg", "--name", new, "--permission-mode", "auto", f"/hq slot {item}")
    except ValueError as err:
        failed = str(err)
    deadline = clock() + (numbers(criteria_path)["rename wait"] if wait is None else wait)
    rows = set(load(workspace)["rows"]) - {target}
    while not (copy := listed(found := listing(), new, rows)) and clock() < deadline:
        sleep(max(0, min(POLL, deadline - clock())))
    if copy and copy != target:
        def swap(record, owned):
            old = row(record, owned, target)
            record["rows"][copy] = {**old, "name": new, "item": item, "owner": dict(owned["owner"]),
                                    "grant": owned["id"], "listed": True, "replaced": False, "ending": False}
            old.update(item=None, ending=True)
        write(workspace, sid, swap, True)
        why = remove(target, ("rm",), run, listing)
        if why:
            sys.stderr.write(f"slots: not removed: {target} ({why})\n")
        else:
            drop(workspace, sid, target)
        return copy
    if not copy:
        why = "unreadable listing" if found is None else remove(new, ("rm",), run, lambda: found)
        if failed or why:
            sys.stderr.write(f"slots: a copy named '{new}' may still be running ({failed or why})\n")

    def off(record, owned):
        entry(record, row(record, owned, target)["grant"])["renames"] = "off"
        if copy:
            record["rows"][target]["name"] = new
    write(workspace, sid, off, True)
    return "renamed in place; renames off" if copy else "rename failed"


def adopt(workspace, sid):
    def edit(record, owned):
        for r in record["rows"].values():
            r["owner"] = dict(owned["owner"])
    write(workspace, sid, edit, True)


def owner(workspace, sid):
    found = load(workspace)["rows"].get(sid)
    return found and found["owner"]


def shown(record, run, listing):
    """The run's rows not replaced, and the listing by sessionId."""
    if not isinstance(listing, list):
        raise ValueError("claude agents --json gave no listing")
    rows = {sid: r for sid, r in record["rows"].items() if r["grant"] == run and not r["replaced"]}
    return dict(sorted(rows.items(), key=lambda kv: (kv[1]["project"], kv[1]["number"]))), {
        e["sessionId"]: e for e in listing if isinstance(e, dict) and isinstance(e.get("sessionId"), str)}


def dead(sid, r, agents):
    """The slot's last state when dead (`failed`, `stopped`, or `unlisted` once listed), else None."""
    agent = agents.get(sid)
    if agent is None:
        return "unlisted" if r["listed"] else None
    return agent.get("state") if agent.get("state") in DEAD else None


def counts(at, since):
    """Whether an attempt at `at` is after since; an unreadable time counts."""
    try:
        return datetime.datetime.fromisoformat(at) > since
    except (TypeError, ValueError):
        return True


def attempts(record, r, now, window):
    """The number's replacement attempts in the last window minutes."""
    since = now - datetime.timedelta(minutes=window)
    times = entry(record, r["grant"])["relaunches"].get(f"{r['project']}/{r['number']}", [])
    return sum(counts(at, since) for at in times)


def check(workspace, listing, now=None, criteria_path=CRITERIA):
    """What hq does with each dead slot, one action per line."""
    record = load(workspace)
    rows, agents = shown(record, current(workspace), listing)
    lapsed = any(board.lapsed(g, now, criteria_path) for g in board.grants(workspace)[:1])
    now, limits = sessions._utc(now), numbers(criteria_path)
    everyone = sessions.read(workspace, now)
    items = {ref(i): i for i in board.collect(workspace, criteria_path=criteria_path)[0]}
    out = []
    for sid, r in rows.items():
        state = dead(sid, r, agents)
        if not state:
            continue
        item = items.get(r["item"])
        held = next((sessions._scopes(s) for s in everyone if s["id"] == sid), [])
        release = [f"release {sid} {scope}" for scope in held] + [f"drop {sid}"]
        out.append(f"remove {sid}")
        if lapsed or r["ending"] or not r["item"]:
            out += release
        elif any(s["id"] != sid and not s["stale"] and sessions._holds(s, r["item"]) for s in everyone):
            out.append(f"drop {sid}")
        elif not (item and item["waiting_on"] == "claude"):
            out += release
        elif attempts(record, r, now, limits["restart window"]) >= limits["restart budget"]:
            out.append(f"escalate {sid} {r['item']} {state}")
        else:
            out.append(f"replace {sid} {r['item']}")
    return out


def table(workspace, listing, now=None, criteria_path=CRITERIA):
    """The grant's slots, as a markdown table, joined to the listing, the session files and board items."""
    record, run = load(workspace), current(workspace)
    rows, agents = shown(record, run, listing)
    off = ["renames off: slot rename doesn't take effect"] if entry(record, run)["renames"] == "off" else []
    if not rows:
        return "\n".join(["No slots.", *off])
    now = sessions._utc(now)
    seen = {s["id"]: s for s in sessions.read(workspace, now)}
    items = {ref(i): i for i in board.collect(workspace, criteria_path=criteria_path)[0]}
    out = ["| Slot | Item | Phase | State | Status | Seen | Waiting on |", "|---|---|---|---|---|---|---|"]
    for sid, r in rows.items():
        agent, s, item = agents.get(sid), seen.get(sid), items.get(r["item"])
        state, status = (agent.get("state", "-"), agent.get("status", "-")) if agent else ("missing", "missing")
        fresh = "missing" if not s else "never" if not s["seen"] else \
            f"{sessions._ago(now, datetime.datetime.fromisoformat(s['seen']))} ago"
        out.append(f"| {r['name']}{' (ending)' * r['ending']} | {r['item'] or '-'} | "
                   f"{item['phase'] if item else 'not open' if r['item'] else '-'} | {state} | {status} | "
                   f"{fresh}{' (stale)' * bool(s and s['stale'])} | {item['waiting_on'] if item else '-'} |")
    return "\n".join(out + off)


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    common.add_argument("--session")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("add", parents=[common])
    a.add_argument("name")
    a.add_argument("item")
    old = a.add_mutually_exclusive_group()
    old.add_argument("--replaces")
    old.add_argument("--renames")
    pl = sub.add_parser("plan", parents=[common])
    pl.add_argument("project")
    pl.add_argument("n", type=int)
    for command in ("next", "drop", "end", "stop"):
        sub.add_parser(command, parents=[common]).add_argument("sid")
    rn = sub.add_parser("rename", parents=[common])
    rn.add_argument("sid")
    rn.add_argument("item")
    sub.add_parser("adopt", parents=[common])
    sub.add_parser("owner", parents=[common])
    sub.add_parser("table", parents=[common])
    sub.add_parser("check", parents=[common])
    args = p.parse_args(argv)
    if args.session is not None:
        sys.stderr.write("slots: --session isn't accepted; this session is CLAUDE_CODE_SESSION_ID\n")
        return 2
    workspace = args.workspace or board.find_workspace()
    try:
        if args.command == "table":
            print(table(workspace, sessions.agents()))
            return 0
        if args.command == "check":
            for out in check(workspace, sessions.agents()):
                print(out)
            return 0
        sid = grant.me()
        if args.command == "add":
            new = add(workspace, sid, args.name, args.item, args.replaces, args.renames)
            print(new or "not listed")
            return 0 if new else 4
        if args.command == "plan":
            print("\n".join(plan(workspace, sid, args.project, args.n)))
        elif args.command == "next":
            print(assign(workspace, sid, args.sid) or "none")
        elif args.command == "rename":
            out = rename(workspace, sid, args.sid, args.item)
            print(out)
            return 4 if out in ("rename failed", "renames off") else 0
        elif args.command == "owner":
            found = owner(workspace, sid)
            if not found:
                sys.stderr.write("slots: this session has no row\n")
                return 1
            print(f"{found['id']} {found['name'] or found['id']}")
        elif args.command == "adopt":
            adopt(workspace, sid)
        else:
            {"drop": drop, "end": end, "stop": stop}[args.command](workspace, sid, args.sid)
    except Refused as err:
        sys.stderr.write(f"slots: {err}\n")
        return 1
    except grant.NoGrant as err:
        sys.stderr.write(f"slots: {err}\n")
        return 3
    except ValueError as err:
        sys.stderr.write(f"slots: {err}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
