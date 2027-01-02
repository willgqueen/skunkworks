"""Write a run's grant file: its run log, its owner and its end (docs/criteria.md#operating-modes).

Usage:
    python3 -I scripts/grant.py append <project>/<id> <event>
        adds `- <date time>: <project>/<id> <event>` as the last line of *Run log*; the events are board.py's
        RUN_EVENTS. A slot (scripts/slots.py) writes only to its own run, an owner to its own run holding the project,
        and another session to the run that applies to the project, only while it holds the item or, having let go of
        it since the run started, until another session claims it; anyone else: exit 1. Exit 2 on an unknown event, a
        scope not <project>/<NNN> or, but for an owner, an unreadable slot record
    python3 -I scripts/grant.py end <reason> [--run RUN]
        adds `ended: <date time>: <reason>` under *Ended*; exit 1 unless this session owns the run, 2 unless the
        reason is one non-empty line
    python3 -I scripts/grant.py owner [--run RUN]
        prints `mine`, `other <name or id>` when another fresh session owns the run, else `none` (no *Owner*, an
        empty one, or the owner's session is stale or gone)
    python3 -I scripts/grant.py owner set [--run RUN]
        takes the run over: writes *Owner* as this session's id and its name, if it has one other than the id, on one
        line without comment marks (adding the section before *Run log* without one), and makes this session the owner
        of the run's slot rows (scripts/slots.py), unless their record can't be read: stderr then says so; exit 1 while
        another fresh session owns it. Without --run: the only active run no fresh session owns, else this session's own
    python3 -I scripts/grant.py owner clear [--run RUN]
        empties *Owner*; exit 1 unless this session owns the run
RUN is an active run's id, tried first, or a project it holds; without it, the run is this session's (runs.find_run).
This session is CLAUDE_CODE_SESSION_ID. A refused command writes nothing: exit 1 when this session may not do it, 2 on
a bad argument, that variable unset or invalid, or several runs (listed), 3 with no active run.
Every command takes [--workspace PATH]. Each write picks the run and checks this session under the workspace lock and
replaces the file atomically, so unlocked readers never see a torn file. Times are local, YYYY-MM-DD HH:MM.
"""
import argparse
import datetime
import os
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import reserve_id  # noqa: E402
import sessions  # noqa: E402

SCOPE = re.compile(r"[^/\s]+/\d{3,}")
NoGrant = board.NoRun


class Refused(Exception):
    pass


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def add_line(text, heading, line):
    """text with line after the last non-blank line of `## <heading>`, or a new section at the end without one."""
    lines = text.split("\n")
    start = next((i for i, x in enumerate(lines) if x.rstrip() == f"## {heading}"), None)
    if start is None:
        return text.rstrip("\n") + f"\n\n## {heading}\n{line}\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    last = max(i for i in range(start, end) if lines[i].strip())
    lines.insert(last + 1, line)
    return "\n".join(lines)


def put_section(text, heading, line, before):
    """text with `## <heading>` holding only its comment lines and line (if any), added before `## <before>`
    (else at the end) without one."""
    lines = text.split("\n")
    start = next((i for i, x in enumerate(lines) if x.rstrip() == f"## {heading}"), None)
    body = [line] if line else []
    if start is None:
        at = next((i for i, x in enumerate(lines) if x.rstrip() == f"## {before}"), None)
        if at is None:
            return text.rstrip("\n") + "\n\n" + "\n".join([f"## {heading}", *body]) + "\n"
        lines[at:at] = [f"## {heading}", *body, ""]
        return "\n".join(lines)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    notes = [x for x in lines[start + 1:end] if re.fullmatch(r"\s*<!--.*-->\s*", x)]
    lines[start + 1:end] = [*notes, *body, ""]
    return "\n".join(lines)


def _replace(path, text):
    tmp = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(text)
        os.chmod(tmp.name, path.stat().st_mode & 0o777)
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise


def update(workspace, pick, edit, after=None):
    """Apply edit(text) to the run pick() returns, then after(its id), all under the workspace lock."""
    if not board.grants(workspace):
        raise NoGrant("no active run")
    with reserve_id.workspace_lock(workspace):
        run = pick()["id"]
        path = workspace / "grants" / f"{run}.md"
        _replace(path, edit(path.read_text()))
        if after:
            after(run)


def not_holder(workspace, grant, scope, sid):
    """Why session sid neither holds the item nor was the last to, letting go since the grant's start; else None."""
    holders = [s for s in sessions.read(workspace) if sessions._holds(s, scope)]
    if any(s["id"] == sid for s in holders):
        return None
    if holders:
        return f"{scope} is held by {', '.join(s['name'] for s in holders)}"
    last = next((r for r in sessions.notices(workspace, None, full=True)
                 if r["scope"] == scope and r["attrs"]["event"] in ("claim", "release", "take-over")), None)
    if not last or last["attrs"]["event"] != "release" or last["attrs"].get("holder", last["attrs"]["session"]) != sid:
        return f"this session isn't its owner, a slot of it or the last to hold {scope}"
    let_go = sessions._at(last).astimezone().replace(tzinfo=None)
    age = board.grant_age(grant, let_go)
    if age is None or age < datetime.timedelta(0):
        return f"this session let go of {scope} {let_go:%Y-%m-%d %H:%M}, not since the run's start ({grant['start']})"
    return None


def log_run(workspace, scope, sid):
    """The run session sid logs the item's event to."""
    project, active = scope.split("/")[0], board.grants(workspace)
    run = board.holding(active, project)
    if not run:
        raise NoGrant(f"no active run for {project!r}")
    mine = board.holding([g for g in active if g["owner"] and g["owner"]["id"] == sid], project)
    slots = board.slot_rows(workspace, strict=not mine)
    if sid in slots:
        own = next((g for g in active if g["id"] == slots[sid].get("grant")), None)
        if not own:
            raise NoGrant("no active run: this slot's has ended")
        if project not in own["projects"]:
            raise Refused(f"this slot's run {own['id']} doesn't hold {project}")
        return own
    if mine:
        return mine
    if why := not_holder(workspace, run, scope, sid):
        raise Refused(f"can't log to run {run['id']}: {why}")
    return run


def append(workspace, scope, event):
    if event not in board.RUN_EVENTS:
        raise ValueError(f"unknown event '{event}' ({', '.join(board.RUN_EVENTS)})")
    if not SCOPE.fullmatch(scope):
        raise ValueError(f"scope '{scope}' isn't <project>/<NNN>")
    sid = me()
    update(workspace, lambda: log_run(workspace, scope, sid),
           lambda text: add_line(text, "Run log", f"- {now()}: {scope} {event}"))


def me():
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sessions.valid_id(sid):
        raise ValueError("CLAUDE_CODE_SESSION_ID is unset or invalid")
    return sid


def status(workspace, grant, sid):
    owner = grant["owner"]
    if not owner:
        return "none"
    if owner["id"] == sid:
        return "mine"
    fresh = board.in_charge(workspace, grant)
    return f"other {fresh['name']}" if fresh else "none"


def refused(grant, held):
    who = f"{held[len('other '):]} is in charge of it" if held != "none" else \
        "no session is in charge of it; take it over first (grant.py owner set)"
    return Refused(f"this session doesn't own run {grant['id']}: {who}")


def owned(workspace, sid, run):
    """The run find_run gives session sid, which must own it."""
    grant = board.find_run(workspace, sid, run)
    if (held := status(workspace, grant, sid)) != "mine":
        raise refused(grant, held)
    return grant


def end(workspace, reason, run=None):
    reason = reason.strip()
    if not reason or "\n" in reason or "\r" in reason:
        raise ValueError("the reason must be one non-empty line")
    sid = me()
    update(workspace, lambda: owned(workspace, sid, run),
           lambda text: add_line(text, "Ended", f"ended: {now()}: {reason}"))


def owner(workspace, run=None):
    sid = me()
    return status(workspace, board.find_run(workspace, sid, run), sid)


def free_run(workspace, sid, run):
    """The run, else of the active ones, that no fresh session owns, else that sid owns."""
    active = board.grants(workspace) if run is None else [board.find_run(workspace, sid, run)]
    if not active:
        raise NoGrant("no active run")
    held = [(g, status(workspace, g, sid)) for g in active]
    found = [g for g, h in held if h == "none"] or [g for g, h in held if h == "mine"]
    if not found:
        raise Refused("; ".join(str(refused(g, h)) for g, h in held))
    if len(found) > 1:
        raise board.SeveralRuns(found)
    return found[0]


def owner_set(workspace, run=None):
    sid = me()
    mine = next((s for s in sessions.read(workspace) if s["id"] == sid), None)
    name = " ".join(re.sub(r"<!--|-->", " ", mine["name"]).split()) or sid if mine else sid
    line = sid if name == sid else f"{sid} ({name})"

    def move_rows(taken):
        import slots  # here, not at the top: slots imports grant
        try:
            slots.hand_over(workspace, taken, {"id": sid, "name": None if name == sid else name})
        except (ValueError, OSError) as err:
            sys.stderr.write(f"grant: took over run {taken}, but its slot rows weren't moved: {err}; once that is "
                             f"fixed, run slots.py adopt --run {taken}\n")
    update(workspace, lambda: free_run(workspace, sid, run), lambda text: put_section(text, "Owner", line, "Run log"),
           move_rows)


def owner_clear(workspace, run=None):
    sid = me()
    update(workspace, lambda: owned(workspace, sid, run), lambda text: put_section(text, "Owner", None, "Run log"))


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    named = argparse.ArgumentParser(add_help=False)
    named.add_argument("--run", metavar="RUN")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("append", parents=[common])
    a.add_argument("scope")
    a.add_argument("event")
    e = sub.add_parser("end", parents=[common, named])
    e.add_argument("reason")
    o = sub.add_parser("owner", parents=[common, named])
    o.add_argument("action", nargs="?", choices=("set", "clear"))
    args = p.parse_args(argv)
    workspace = args.workspace or board.find_workspace()
    try:
        if args.command == "append":
            append(workspace, args.scope, args.event)
        elif args.command == "end":
            end(workspace, args.reason, args.run)
        elif args.action:
            {"set": owner_set, "clear": owner_clear}[args.action](workspace, args.run)
        else:
            print(owner(workspace, args.run))
    except Refused as err:
        sys.stderr.write(f"grant: {err}\n")
        return 1
    except NoGrant as err:
        sys.stderr.write(f"grant: {err}\n")
        return 3
    except ValueError as err:
        sys.stderr.write(f"grant: {err}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
