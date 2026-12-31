"""The slot record: hq's background sessions ("slots") in <workspace>/slots.json (docs/process.md#parallel-sessions).

Rows are keyed by session id: project, number, name, item (<project>/<id>, or null), owner {id, name}, grant (the
grant file's stem), listed, replaced and ending. `runs` holds each run's entry by grant stem: `relaunches`, each
replacement attempt's UTC time by <project>/<number>, and `renames`, `on` or `off`; a run without one reads as no
attempts and `on`. An attempt prunes its run's times outside the restart window. A write drops an entry no row names
once its run has ended and a run started later lists one of its projects, or once its grant file is gone. A record
with one run's `relaunches` and `renames` at the top, for its `run`, is read as that run's entry. A slot's name is
`<prefix>-<k> · <id> <phase>`, the prefix `sk` for skunkworks, else the project name; `k` is the lowest number free
among the project's rows not replaced and open places.
`places`, by item, holds the slots reserved but not yet recorded: project, number, name, run, at (UTC) and total, null
for a start the user asked for. A place is open until the place limit; then it no longer counts or blocks its item, but
stays until its item gets another place or row, or its run ends. The items taken, over all runs, are those of the rows
not replaced and of the open places. An item is free when neither has it, nor a fresh session's claim.

Usage:
    python3 -I scripts/slots.py add <name> <project>/<id> [--replaces SID | --renames SID]
        waits up to the launch wait for the name to list in `claude agents --json` under a session id not in the
        record, then records its row and prints the id; else prints `not listed`, recording no row and freeing the
        item's place, exit 4. The run is this session's active one that has the item's place, else the one that
        applies to the project; with an option, SID's. Without an open place of the run, no other row or open place
        may have the item; past its place's limit or with --renames, nor may a fresh session claim it, and that place
        must still fit its total. Else it records no row, drops that place, prints `no place: <reason>`, names the
        session to stop on stderr, exit 5. --replaces records an attempt for the slot's number either way, and marks
        SID's row replaced once the new slot lists; --renames moves SID's item to the new slot and marks SID's row
        ending, in one write, without counting
    python3 -I scripts/slots.py plan <project> <n> [--total [T]]
        reserves and prints up to n of the project's items for new slots, each `<project>/<id> <status> <name>`.
        First, oldest first, the run's own places there: as they are while open, else reserved again if they still
        fit; one already launched (another fresh session claims its item, or its name lists) always, with ` launched`
        at the end, its status `closed` once the item is. The others go once their item is neither active and waiting
        on Claude nor a proposed one the run may start. Exit 2 when the listing fails and no other fresh session
        claims a place's item. Then new picks, by docs/criteria.md's Carry-on start rule (board.py --next-start's),
        free ones only, the run's proposed places and picks counted against the starts cap; none under a lapsed run,
        and no proposed one while another project the run applies to has a free active item waiting on Claude.
        --total, for starts the user didn't ask for (no caller yet), reserves only while fewer than T (default the
        slot total) items are taken. With fewer than n, then `only <k> of <n>: <reason>`
    python3 -I scripts/slots.py next <sid>
        assigns the slot plan's first new pick, whatever the total, printing its line, else prints `none` and clears
        its item
    python3 -I scripts/slots.py drop <sid>
        removes the row
    python3 -I scripts/slots.py end <sid | all [--run RUN]>
        marks the row, or with all every row of the run this session may write, ending; a row that named another
        owner is then this session's
    python3 -I scripts/slots.py adopt [--run RUN]
        makes this session the owner of its active run's rows, as grant.py owner set does unless it couldn't read the
        record
    python3 -I scripts/slots.py owner
        prints this session's row's owner, `<id> <name or id>`; exit 1 without a row
    python3 -I scripts/slots.py check [--run RUN]
        per dead slot of the run's not replaced (listed `failed` or `stopped`, or unlisted once listed), by its record
        row: `remove <sid>`; then, for an ending or itemless row, or any row under a lapsed run, `release <sid>
        <scope>` per scope its session files hold and `drop <sid>`; for an item another fresh session holds, `drop
        <sid>`; for an item no longer waiting on Claude (board items), the releases and `drop <sid>`; else `replace
        <sid> <item>`, or `escalate <sid> <item> <last state>` once the number's attempts in the restart window
        reach the restart budget. Exit 2 when the listing fails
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
    python3 -I scripts/slots.py stop <sid | all [--run RUN]>
        marks the rows ending as end does; then, one slot at a time, runs `claude stop` and `claude rm`, releases its
        claims (sessions.py release --holder) and drops its row. A slot whose `claude` call can't run or times out,
        or that a readable listing then shows neither `failed` nor `stopped`, keeps its row, its item cleared, and
        its claims; the rest still go, and it exits 2 naming each such session id. Another run retries them
    python3 -I scripts/slots.py table [--run RUN]
        prints the run's slots not replaced, each with its item's phase and waiting on (board items), its `claude
        agents --json` state and status, and its session files' freshness; `missing` where either has none, then
        `renames off: slot rename doesn't take effect` once the run's renames are off. With no session id and no
        --run, every active run's slots, with their project, and the runs whose renames are off. Exit 2 when the
        listing fails
RUN is a run's id, tried first, or a project an active run holds; without it, all, adopt, check and table act on this
session's active run, else the ended one of its own that ended last, else the only active one (runs.find_run).
This session is CLAUDE_CODE_SESSION_ID. plan, next, rename, adopt, add and its two options need an active run this
session owns. end, stop, drop and sessions.py's release --holder follow may_write: an active run's rows are its
owner's; an ended run's are those of the owner of the run that applies to their project now, else of the session they
name, or, once that one is gone or stale, of any active run's owner; but a slot not dead that still holds its item is
left to finish unless its row names this session. A refused command writes nothing: exit 1 when this session may not do
it; 2 when --session is passed, the variable is unset (but for check and table) or invalid, the record is unreadable,
several runs fit (listed) or an argument is bad (a sid not in the record, a name without its project's
`<prefix>-<k> · `); 3 with no active run to act on. Every command takes [--workspace PATH].
Each write re-reads the record under the workspace lock and replaces the file atomically. The launch and rename
waits, restart budget and window, slot total and place limit come from docs/criteria.md's Slots bullet.
"""
import argparse
import collections
import datetime
import itertools
import json
import os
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
DEFAULTS = {"launch wait": 30, "rename wait": 30, "restart budget": 3, "restart window": 60,
            "slot total": 3, "place limit": 10}
DEAD = ("failed", "stopped")
PREFIXES = {"skunkworks": "sk"}
ITEM = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)/(\d{3,})")
POLL = 1


Refused = grant.Refused


class Working(Refused):
    pass


class NoPlace(Exception):
    def __init__(self, sid, why):
        super().__init__(why)
        self.sid = sid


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


def free_number(record, project, places=(), first=()):
    """The first of `first`, then the lowest, that no row not replaced and none of places has in the project."""
    used = {x["number"] for x in [*(r for r in record["rows"].values() if not r["replaced"]), *places]
            if x["project"] == project}
    return next(k for k in itertools.chain(first, itertools.count(1)) if k not in used)


def path(workspace):
    return pathlib.Path(workspace) / "slots.json"


def valid(data):
    """Whether data holds a run's `relaunches` and `renames`."""
    return isinstance(data, dict) and isinstance(data.get("relaunches"), dict) and data.get("renames") in ("on", "off")


def load(workspace):
    p = path(workspace)
    if not p.exists():
        return {"rows": {}, "runs": {}, "places": {}}
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError) as err:
        raise ValueError(f"unreadable slot record: {err}") from None
    if valid(data) and "runs" not in data:
        run, only = data.pop("run", None), {key: data.pop(key) for key in ("relaunches", "renames")}
        data["runs"] = {run: only} if isinstance(run, str) else {}
    if not (isinstance(data, dict) and isinstance(data.get("rows"), dict) and isinstance(data.get("runs"), dict)
            and all(map(valid, data["runs"].values())) and isinstance(data.setdefault("places", {}), dict)):
        raise ValueError("the slot record isn't {rows, runs, places}")
    return data


def save(workspace, record):
    sessions._write(path(workspace), {k: v for k, v in record.items() if v or k != "places"})


def entry(record, run):
    """The run's entry, added to the record when missing."""
    return record["runs"].setdefault(run, {"relaunches": {}, "renames": "on"})


def prune(workspace, record):
    """Drops the entries of runs that are over, and the places used up or of ended runs (the module docstring's
    rules)."""
    found = {g["id"]: g for g in board.grants(workspace, include_ended=True)}
    named, rowed = {r["grant"] for r in record["rows"].values()}, assigned(record)

    def ended(run):
        return found[run]["ended"] if run in found else not (pathlib.Path(workspace) / f"grants/{run}.md").exists()

    def over(run):
        g = found.get(run)
        return ended(run) and (g is None or any(
            later["start"] > g["start"] and set(later["projects"]) & set(g["projects"]) for later in found.values()))
    record["runs"] = {run: kept for run, kept in record["runs"].items() if run in named or not over(run)}
    record["places"] = {item: p for item, p in record["places"].items()
                        if item not in rowed and not ended(p["run"])}


def assigned(record):
    """The items of the rows not replaced."""
    return {r["item"] for r in record["rows"].values() if r["item"] and not r["replaced"]}


def reserved(record, now=None, criteria_path=CRITERIA):
    """The open places by item."""
    since = sessions._utc(now) - datetime.timedelta(minutes=numbers(criteria_path)["place limit"])
    return {item: p for item, p in record["places"].items() if counts(p["at"], since)}


def taken(record, now=None, criteria_path=CRITERIA):
    return assigned(record) | set(reserved(record, now, criteria_path))


def full(record, total, now=None, criteria_path=CRITERIA):
    """How many items are taken, per project, once that's the total or more; else, or with no total, None."""
    items = taken(record, now, criteria_path)
    if total is None or len(items) < total:
        return None
    per = collections.Counter(item.split("/")[0] for item in items)
    return f"{len(items)} of {total} taken ({', '.join(f'{p} {n}' for p, n in sorted(per.items()))})"


def owned(workspace, run, sid):
    """The active run of that id, which session sid must own."""
    live = next((g for g in board.grants(workspace) if g["id"] == run), None)
    if not live:
        raise grant.NoGrant(f"no active run: {run} has ended")
    if (held := grant.status(workspace, live, sid)) != "mine":
        raise grant.refused(live, held)
    return live


def row(record, sid):
    if sid not in record["rows"]:
        raise ValueError(f"{sid} isn't in the slot record")
    return record["rows"][sid]


def may_write(workspace, record, sid, target, agents=None):
    """The owner target's row has once session sid writes it, by the module docstring's rule; else raises Refused,
    or Working for a slot that still holds its item and isn't dead by agents, the listing by session id."""
    r, active = row(record, target), board.grants(workspace)
    run = next((g for g in active if g["id"] == r["grant"]), None)
    if applies := run or board.holding(active, r["project"]):
        if (held := grant.status(workspace, applies, sid)) != "mine":
            raise grant.refused(applies, held)
        if run:
            return dict(run["owner"])
    if r["owner"]["id"] == sid:
        return r["owner"]
    seen = {s["id"]: s for s in sessions.read(workspace)}
    if not applies:
        left = f"{target} is a slot of {r['grant']}, which has ended"
        if (theirs := seen.get(r["owner"]["id"])) and not theirs["stale"]:
            raise Refused(f"{left}; it's {theirs['name']}'s to clear")
        applies = next((g for g in active if g["owner"] and g["owner"]["id"] == sid), None)
        if not applies:
            raise Refused(f"{left}; only a session that owns an active run may clear it")
    if r["item"] and target in seen and sessions._holds(seen[target], r["item"]) \
            and not (agents is not None and dead(target, r, agents)):
        raise Working(f"{target} still works on {r['item']}")
    return dict(applies["owner"])


def look(workspace, sid, targets, listing=None):
    """The listing by session id when may_write needs it for one of the targets, else None. It can take 10 seconds, so
    callers read it before they take the workspace lock."""
    record = load(workspace)
    for target in targets:
        try:
            may_write(workspace, record, sid, target)
        except Working:
            found = (listing or sessions.agents)()
            return by_id(found) if isinstance(found, list) else None
        except (Refused, ValueError):
            pass
    return None


def write(workspace, edit):
    """edit(record) under the workspace lock; returns its result."""
    with reserve_id.workspace_lock(workspace):
        record = load(workspace)
        prune(workspace, record)  # before edit too, so an ended run's places don't count
        out = edit(record)
        prune(workspace, record)
        save(workspace, record)
    return out


def listed(listing, name, known):
    """The sessionId listed under name and not in known; None for none, or a listing of another shape."""
    for entry in listing if isinstance(listing, list) else ():
        if isinstance(entry, dict) and entry.get("name") == name and sessions.valid_id(entry.get("sessionId")) \
                and entry["sessionId"] not in known:
            return entry["sessionId"]
    return None


def holder(workspace, record, item, run, out, now=None, claims=True):
    """The name of what else has the item: a row, another run's open place or, with claims, a fresh session, those
    sids in out left aside; else None."""
    place = reserved(record, now).get(item)
    return next(itertools.chain(
        (r["name"] for k, r in record["rows"].items() if r["item"] == item and not r["replaced"] and k not in out),
        [place["name"]] if place and place["run"] != run else [],
        (s["name"] for s in sessions.read(workspace, now)
         if claims and s["id"] not in out and not s["stale"] and sessions._holds(s, item))), None)


def add(workspace, sid, name, item, replaces=None, renames=None, listing=None, wait=None, sleep=time.sleep,
        clock=time.monotonic, now=None):
    """The new slot's session id once listed, else None. Raises NoPlace when no place or item is left for it."""
    m = ITEM.fullmatch(item)
    if not m:
        raise ValueError(f"item '{item}' isn't <project>/<NNN>")
    project, k = m[1], number(m[1], name)
    if k is None:
        raise ValueError(f"name '{name}' doesn't start '{prefix(project)}-<k> · '")
    old, record = replaces or renames, load(workspace)
    if old and row(record, old)["project"] != project:
        raise ValueError(f"{old} isn't a slot of {project}")
    if renames and row(record, old)["item"] != item:
        raise ValueError(f"item '{item}' isn't {old}'s assigned item")
    active, kept = board.grants(workspace), record["places"].get(item, {}).get("run")
    run = row(record, old)["grant"] if old else (
        next((g for g in active if g["id"] == kept and g["owner"] and g["owner"]["id"] == sid), None)
        or board.holding(active, project) or {}).get("id")
    if not run:
        raise grant.NoGrant(f"no active run for {project!r}")
    owned(workspace, run, sid)
    if replaces:
        def attempt(record):
            owned(workspace, run, sid)
            row(record, replaces)
            at = sessions._utc(now)
            since = at - datetime.timedelta(minutes=numbers()["restart window"])
            mine = entry(record, run)
            mine["relaunches"] = {key: kept for key, times in mine["relaunches"].items()
                                  if (kept := [t for t in times if counts(t, since)])}
            mine["relaunches"].setdefault(f"{project}/{k}", []).append(at.isoformat())
        write(workspace, attempt)
    listing = listing or sessions.agents
    deadline = clock() + (numbers()["launch wait"] if wait is None else wait)
    while not (new := listed(listing(), name, load(workspace)["rows"])) and clock() < deadline:
        sleep(max(0, min(POLL, deadline - clock())))

    def place(record):
        found = record["places"].get(item)
        return found if found and found["run"] == run else None
    if not new:
        def free(record):
            owned(workspace, run, sid)
            if place(record):
                del record["places"][item]
        if not renames and place(load(workspace)):
            write(workspace, free)
        return None

    def put(record):
        live, mine = owned(workspace, run, sid), place(record)
        if new in record["rows"]:
            return None, None
        if not (mine and item in reserved(record, now)):
            other = holder(workspace, record, item, run, (new, old), now, bool(mine or renames))
            why = f"{item} is taken by {other}" if other else mine and full(record, mine["total"], now)
            if why:
                if mine:
                    del record["places"][item]
                return None, why
        if replaces in record["rows"]:
            record["rows"][replaces]["replaced"] = True
        if renames in record["rows"]:
            record["rows"][renames].update(item=None, ending=True)
        record["rows"][new] = {"project": project, "number": k, "name": name, "item": item,
                               "owner": dict(live["owner"]), "grant": run, "listed": True,
                               "replaced": False, "ending": False}
        return new, None
    added, why = write(workspace, put)
    if why:
        raise NoPlace(new, why)
    return added


def ref(item):
    return f"{item['project']}/{pad(item['id'])}"


def line(item, k):
    return f"{ref(item)} {item['status']} {slot_name(item['project'], k, pad(item['id']), item['phase'])}"


def starts(live, record, items, now=None, criteria_path=CRITERIA):
    """The run's starts: those logged, and its open places on items still proposed."""
    held = {item for item, p in reserved(record, now, criteria_path).items() if p["run"] == live["id"]}
    return [e for *_, e in live["log"]].count("started") + sum(
        i["status"] == "proposed" and ref(i) in held for i in items)


def picks(workspace, live, project, record, items, me, n, now=None, criteria_path=CRITERIA):
    """Up to n of the project's items by Carry-on's start rule, less those the record assigns or reserves, and why
    fewer; items are the board's."""
    projects = board.effective(workspace, live, now, criteria_path)
    if project not in projects:
        return [], f"another run applies to {project}"
    if lapsed := board.lapse(live, now, criteria_path):
        return [], f"the grant has lapsed ({lapsed})"
    held = {r["item"] for r in record["rows"].values()} | set(reserved(record, now, criteria_path))
    free = [i for i in board.unclaimed(workspace, items, me, now) if i["project"] in projects and ref(i) not in held]
    left = [i for i in free if i["project"] == project]
    ready = [i for i in free if i["status"] == "active" and i["waiting_on"] == "claude"]
    others = [i for i in ready if i["project"] != project]
    out = [i for i in ready if i["project"] == project][:n]
    before = starts(live, record, items, now, criteria_path)

    def started():
        return before + sum(i["status"] == "proposed" for i in out)
    while len(out) < n:
        found = board.backlog_next(workspace, {**live, "log": [("", "", "started")] * started()},
                                   others + [i for i in left if i not in out], criteria_path)
        if not found:
            break
        out.append(found)
    if len(out) == n:
        return out, None
    cap = board.run_caps(criteria_path)[1]
    if started() >= cap:
        return out, f"the starts cap ({cap}) is reached"
    if others:
        return out, f"an active item in {others[0]['project']} comes first"
    return out, f"no other item in {project} waits on Claude or can start"


def pickable(workspace, item):
    return item["status"] == "active" and item["waiting_on"] == "claude" or board.startable(workspace, item)


def plan(workspace, sid, project, n, now=None, criteria_path=CRITERIA, total=None, listing=None):
    """The lines plan prints, their places reserved; total is None for a start the user asked for."""
    for label, value in (("n", n), ("the total", total)):
        if value is not None and value < 1:
            raise ValueError(f"{label} is {value}; it must be at least 1")
    live = board.holding(board.grants(workspace), project, now, criteria_path)
    if not live:
        raise grant.NoGrant(f"no active run for {project!r}")

    def places(record):
        return sorted(((item, p) for item, p in record["places"].items()
                       if (p["run"], p["project"]) == (live["id"], project)), key=lambda kv: kv[1]["at"])
    agents = (listing or sessions.agents)() if places(load(workspace)) else None
    items = board.collect(workspace, criteria_path=criteria_path)[0]

    def edit(record):
        run = owned(workspace, live["id"], sid)
        on_board, claimed = {ref(i): i for i in items}, sessions.claimed_elsewhere(workspace, sid, now)
        lapsed, cap = board.lapsed(run, now, criteria_path), board.run_caps(criteria_path)[1]
        lines, waiting = [], 0

        def reserve(item, limit, *first):
            k = free_number(record, project, reserved(record, now, criteria_path).values(), first)
            record["places"][ref(item)] = {
                "project": project, "number": k, "name": slot_name(project, k, pad(item["id"]), item["phase"]),
                "run": run["id"], "at": sessions._utc(now).isoformat(), "total": limit}
            lines.append(line(item, k))
        mine = places(record)
        if agents is None and any(key not in claimed for key, _ in mine):
            raise ValueError("claude agents --json gave no listing")
        running = {key for key, p in mine if key in claimed or listed(agents, p["name"], record["rows"])}
        for key, _ in mine:
            if key not in running and not (key in on_board and pickable(workspace, on_board[key])):
                del record["places"][key]
        for key, place in places(record):
            item, launched = on_board.get(key), key in running
            limit = None if total is None else place["total"]
            if launched or waiting < n and not lapsed and key in reserved(record, now, criteria_path):
                place["total"] = limit
                lines.append(f"{key} {item['status'] if item else 'closed'} {place['name']}"
                             + " launched" * launched)
                waiting += not launched
            elif waiting < n and not lapsed and not full(record, limit, now, criteria_path) and (
                    item["status"] != "proposed" or starts(run, record, items, now, criteria_path) < cap):
                reserve(item, limit, place["number"])
                waiting += 1
        left = n - len(lines)
        if left <= 0:
            return lines
        room = left if total is None else max(0, total - len(taken(record, now, criteria_path)))
        found, why = picks(workspace, run, project, record, items, sid, min(left, room), now, criteria_path)
        for item in found:
            reserve(item, total)
        if not why and len(found) < left:
            why = f"no place free: {full(record, total, now, criteria_path)}"
        return lines + ([f"only {len(lines)} of {n}: {why}"] if why else [])
    return write(workspace, edit)


def assign(workspace, sid, target, now=None, criteria_path=CRITERIA):
    """The target slot's new line, its item set; None, its item cleared, with no item left."""
    items = board.collect(workspace, criteria_path=criteria_path)[0]

    def edit(record):
        r = row(record, target)
        found = picks(workspace, owned(workspace, r["grant"], sid), r["project"], record, items, sid, 1, now,
                      criteria_path)[0]
        r["item"] = ref(found[0]) if found else None
        return line(found[0], r["number"]) if found else None
    return write(workspace, edit)


def drop(workspace, sid, target, listing=None):
    agents = look(workspace, sid, [target], listing)

    def edit(record):
        may_write(workspace, record, sid, target, agents)
        del record["rows"][target]
    write(workspace, edit)


def targets(workspace, record, sid, target, named=None):
    """The sids `target` names: one, or for `all` the rows of the run, which session sid must own while it's active."""
    if target != "all":
        if named is not None:
            raise ValueError("--run goes with all")
        return [target]
    run = board.find_run(workspace, sid, named, rows=True)
    if not run["ended"]:
        owned(workspace, run["id"], sid)
    return [k for k, r in record["rows"].items() if r["grant"] == run["id"]]


def end(workspace, sid, target, named=None, listing=None):
    """The sids marked ending: the targets may_write allows; Refused when it allows none."""
    agents = look(workspace, sid, targets(workspace, load(workspace), sid, target, named), listing)

    def edit(record):
        found, why = [], None
        for k in targets(workspace, record, sid, target, named):
            try:
                owner = may_write(workspace, record, sid, k, agents)
            except Refused as err:
                why = why or err
                continue
            record["rows"][k].update(owner=owner, ending=True)
            found.append(k)
        if why and not found:
            raise why
        return found
    return write(workspace, edit)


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


def stop(workspace, sid, target, named=None, run=None, listing=None):
    run, listing, failed = run or claude, listing or sessions.agents, []
    for k in end(workspace, sid, target, named, listing):
        why = remove(k, ("stop", "rm"), run, listing)
        if why:
            failed.append(f"{k} ({why})")
        else:
            for scope in next((sessions._scopes(s) for s in sessions.read(workspace) if s["id"] == k), []):
                sessions.release_holder(sid, k, scope, workspace=workspace)

        def edit(record):
            if k not in record["rows"]:
                return
            may_write(workspace, record, sid, k)
            if why:
                record["rows"][k]["item"] = None
            else:
                del record["rows"][k]
        write(workspace, edit)
    if failed:
        raise ValueError(f"not stopped: {', '.join(failed)}")


def rename(workspace, sid, target, item, listing=None, run=None, wait=None, sleep=time.sleep,
           clock=time.monotonic, criteria_path=CRITERIA):
    """What hq reports: the copy's new session id, `renamed in place; renames off`, `rename failed` or `renames off`."""
    run, listing, record = run or claude, listing or sessions.agents, load(workspace)
    r = row(record, target)
    owned(workspace, r["grant"], sid)
    m = ITEM.fullmatch(item)
    if not m or r["item"] != item:
        raise ValueError(f"item '{item}' isn't {target}'s assigned item")
    if entry(record, r["grant"])["renames"] == "off":
        return "renames off"
    agent = shown(record, [r["grant"]], listing())[1].get(target)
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
        def swap(record):
            old = row(record, target)
            live = owned(workspace, old["grant"], sid)
            record["rows"][copy] = {**old, "name": new, "item": item, "owner": dict(live["owner"]), "listed": True,
                                    "replaced": False, "ending": False}
            old.update(item=None, ending=True)
        write(workspace, swap)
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

    def off(record):
        run = row(record, target)["grant"]
        owned(workspace, run, sid)
        entry(record, run)["renames"] = "off"
        if copy:
            record["rows"][target]["name"] = new
    write(workspace, off)
    return "renamed in place; renames off" if copy else "rename failed"


def hand_over(workspace, run, owner):
    """Makes owner the owner of the run's rows; the caller holds the lock."""
    record = load(workspace)
    if rows := [r for r in record["rows"].values() if isinstance(r, dict) and r.get("grant") == run]:
        for r in rows:
            r["owner"] = dict(owner)
        save(workspace, record)


def adopt(workspace, sid, named=None):
    with reserve_id.workspace_lock(workspace):
        run = owned(workspace, board.find_run(workspace, sid, named, rows=True)["id"], sid)
        hand_over(workspace, run["id"], run["owner"])


def owner(workspace, sid):
    found = load(workspace)["rows"].get(sid)
    return found and found["owner"]


def by_id(listing):
    return {e["sessionId"]: e for e in listing if isinstance(e, dict) and isinstance(e.get("sessionId"), str)}


def shown(record, runs, listing):
    """The rows not replaced of the runs of those ids, and the listing by session id."""
    if not isinstance(listing, list):
        raise ValueError("claude agents --json gave no listing")
    rows = {sid: r for sid, r in record["rows"].items() if r["grant"] in runs and not r["replaced"]}
    return dict(sorted(rows.items(), key=lambda kv: (kv[1]["project"], kv[1]["number"]))), by_id(listing)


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


def check(workspace, listing, now=None, criteria_path=CRITERIA, sid=None, named=None):
    """What hq does with each dead slot of the run find_run gives, one action per line."""
    record, run = load(workspace), board.find_run(workspace, sid, named, True, now, criteria_path)
    rows, agents = shown(record, [run["id"]], listing)
    lapsed = not run["ended"] and board.lapsed(run, now, criteria_path)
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


def table(workspace, listing, now=None, criteria_path=CRITERIA, sid=None, named=None):
    """The slots of the run find_run gives, or with neither sid nor named of every active run, as a markdown table,
    joined to the listing, the session files and board items."""
    record, every = load(workspace), sid is None and named is None
    runs = [g["id"] for g in (board.grants(workspace) if every else [
        board.find_run(workspace, sid, named, True, now, criteria_path)])]
    rows, agents = shown(record, runs, listing)
    off = [f"renames off{' in ' + run if every else ''}: slot rename doesn't take effect" for run in runs
           if entry(record, run)["renames"] == "off"]
    if not rows:
        return "\n".join(["No slots.", *off])
    now = sessions._utc(now)
    seen = {s["id"]: s for s in sessions.read(workspace, now)}
    items = {ref(i): i for i in board.collect(workspace, criteria_path=criteria_path)[0]}
    out = ["| Project " * every + "| Slot | Item | Phase | State | Status | Seen | Waiting on |",
           "|---" * every + "|---|---|---|---|---|---|---|"]
    for sid, r in rows.items():
        agent, s, item = agents.get(sid), seen.get(sid), items.get(r["item"])
        state, status = (agent.get("state", "-"), agent.get("status", "-")) if agent else ("missing", "missing")
        fresh = "missing" if not s else "never" if not s["seen"] else \
            f"{sessions._ago(now, datetime.datetime.fromisoformat(s['seen']))} ago"
        out.append(f"| {r['project']} " * every + f"| {r['name']}{' (ending)' * r['ending']} | {r['item'] or '-'} | "
                   f"{item['phase'] if item else 'not open' if r['item'] else '-'} | {state} | {status} | "
                   f"{fresh}{' (stale)' * bool(s and s['stale'])} | {item['waiting_on'] if item else '-'} |")
    return "\n".join(out + off)


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    common.add_argument("--session")
    named = argparse.ArgumentParser(add_help=False)
    named.add_argument("--run", metavar="RUN")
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
    pl.add_argument("--total", type=int, nargs="?", const=True, metavar="T")
    for command, parents in (("next", [common]), ("drop", [common]), ("end", [common, named]),
                             ("stop", [common, named])):
        sub.add_parser(command, parents=parents).add_argument("sid")
    rn = sub.add_parser("rename", parents=[common])
    rn.add_argument("sid")
    rn.add_argument("item")
    sub.add_parser("owner", parents=[common])
    for command in ("adopt", "table", "check"):
        sub.add_parser(command, parents=[common, named])
    args = p.parse_args(argv)
    if args.session is not None:
        sys.stderr.write("slots: --session isn't accepted; this session is CLAUDE_CODE_SESSION_ID\n")
        return 2
    workspace = args.workspace or board.find_workspace()
    try:
        if args.command in ("table", "check"):
            sid = grant.me() if os.environ.get("CLAUDE_CODE_SESSION_ID") else None
            if args.command == "table":
                print(table(workspace, sessions.agents(), sid=sid, named=args.run))
            else:
                for out in check(workspace, sessions.agents(), sid=sid, named=args.run):
                    print(out)
            return 0
        sid = grant.me()
        if args.command == "add":
            new = add(workspace, sid, args.name, args.item, args.replaces, args.renames)
            print(new or "not listed")
            return 0 if new else 4
        if args.command == "plan":
            total = numbers()["slot total"] if args.total is True else args.total
            print("\n".join(plan(workspace, sid, args.project, args.n, total=total)))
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
            adopt(workspace, sid, args.run)
        elif args.command == "drop":
            drop(workspace, sid, args.sid)
        else:
            {"end": end, "stop": stop}[args.command](workspace, sid, args.sid, args.run)
    except NoPlace as err:
        print(f"no place: {err}")
        sys.stderr.write(f"slots: not recorded; stop and remove {err.sid}\n")
        return 5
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
