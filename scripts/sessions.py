"""The session board: one presence file per Claude Code session in <workspace>/sessions/.

<id>.json (id, cwd, started, seen, name, projects, items) changes only under the workspace lock; <id>.beat (seen,
name) is written lock-free, each write whole, by the status line from its own input and by the tool hook keeping the
beat's name; <id>.looked holds the session's last look at notices, one `at`. A session's freshness is the newer of the
two `seen` values; its name is the presence name (a custom name), else the beat name, else its id. Thresholds come
from docs/criteria.md's Sessions bullet.

Usage (hook commands read the hook JSON on stdin):
    python3 -I scripts/sessions.py start [--session ID] [--workspace PATH]
        SessionStart: registers or refreshes this session, prunes presence and taken handoffs past the pruning age,
        posting a release notice for each scope a pruned session held, moves a workspace handoff.md into a handoff for
        all and prints the view, with this session's handoffs after the sessions, as additionalContext, then sets
        the last look to the newest notice `at` read, own included
    python3 -I scripts/sessions.py prompt [--session ID] [--workspace PATH]
        UserPromptSubmit: refreshes this session's seen and custom name, then prints other sessions' notices dated
        after the last look, ranked and cut as in view, as additionalContext and moves the last look to the newest
        `at` read, own included; with no readable presence before the refresh it prints nothing
    python3 -I scripts/sessions.py tool [--session ID] [--workspace PATH]
        PostToolUse and PostToolUseFailure: when sessions/ exists, rewrites this session's beat, keeping its name,
        unless the beat file is newer than the beat interval; takes no lock
    python3 -I scripts/sessions.py end [--session ID] [--workspace PATH]
        SessionEnd: removes this session's presence, beat and last-look files, then posts a release notice for each
        scope it held; it posts nothing when it removes them without the lock
    python3 -I scripts/sessions.py claim <project>[/<id>] [--phase P] [--take-over] [--session ID] [--workspace PATH]
        claims a project or item: exit 0 claimed (with a /rename suggestion for an item when this session has no
        custom name), 3 held by another fresh session, 4 held by a stale one unless --take-over moves it; prints the
        holder; a new claim posts a claim or take-over notice
    python3 -I scripts/sessions.py claim <project>/<id> --replace OLD --to NEW [--workspace PATH]
        hq's claim move for a dead slot's replacement: moves OLD's claim on the item to NEW, or claims it for NEW
        when OLD holds none, posting a take-over notice from this session; exit 0, or 3 (another fresh session holds
        it) or 4 (a stale one other than OLD does), changing nothing
    python3 -I scripts/sessions.py release <project>[/<id>] [--session ID] [--workspace PATH]
        drops the scope from this session's claims, if held, posting a release notice
    python3 -I scripts/sessions.py release <project>[/<id>] --holder SID [--workspace PATH]
        drops the scope from slot SID's claims, if held, posting a release notice from this session
    python3 -I scripts/sessions.py view [--all] [--others] [--session ID] [--workspace PATH]
        lists sessions, this one first, with their claims and the sessions owning them, then other sessions' notices,
        those on its claimed items first, then on its claimed projects, their items and all, newest first in each;
        within the view budget, cutting notices first (--all: uncut, own notices included); --others lists only the
        other sessions, printing nothing when no other session is registered
    python3 -I scripts/sessions.py handoff write --scope <scope> [--session ID] [--workspace PATH]
        writes the body on stdin to a new handoff in sessions/handoffs/ and prints its file name
    python3 -I scripts/sessions.py handoff list [--scope <scope>] [--session ID] [--workspace PATH]
        prints each untaken handoff matching the scope, else this session's claims, else all: file, scope, from, at
    python3 -I scripts/sessions.py handoff take <name> [--workspace PATH]
        prints the handoff's body and moves it to sessions/handoffs/taken/: exit 0, or 3 when missing or taken
    python3 -I scripts/sessions.py post --scope <scope> (--text T | --text-file PATH) [--event E] [--session ID]
            [--workspace PATH]
        appends a notice (event post, else claim, release, take-over, decision, handoff, close or restart) with the
        text, or the file's stripped content, and prints `posted <at>`, then `push: <name>` for each other fresh
        session holding the item whose name isn't its id; exit 2 when the file is unreadable, 1 with the reason on
        stderr when the append fails
    python3 -I scripts/sessions.py restart --from <sha> --to <sha> [--repo PATH] [--session ID] [--workspace PATH]
        when the range changes a restart file (CLAUDE.md, .claude/settings.json, .claude/skills/*/SKILL.md; a rename
        counts both sides), posts a restart notice for all, `restart needed: <short to> changed <files>`, and prints
        as post does, pushing to every other fresh session whose name isn't its id; else prints nothing; exit 2 on a
        bad sha or repo, writing nothing, 1 with the reason on stderr when the append fails
    python3 -I scripts/sessions.py restart-due [--session ID] [--workspace PATH]
        prints the newest restart notice, own included, posted after this session's start (its `startedAt` in
        `claude agents --json`, else its presence `started`): exit 0, or 1 with none
--replace and --holder are for slots, each sid in the slot record (scripts/slots.py): this session is
CLAUDE_CODE_SESSION_ID, never --session. --replace needs both rows in an active run it owns, OLD marked replaced and
both on the item; --holder needs a row slots.py's may_write allows it; else exit 1 (not allowed, or the run has ended)
or 2. The check trusts that variable, so it prevents mistakes but can't stop a session that sets it itself.
A handoff or notice scope is <project>[/<id>] or all; a handoff matches its item, its item's project and all, and a
project scope also matches every item in it.
The session id is the hook input's session_id, else --session, else CLAUDE_CODE_SESSION_ID. Hook commands always
exit 0 and print nothing on any failure or past the hook lock wait (end waits the end lock wait, then removes its files
without the lock; prompt skips only its refresh, still printing new notices, since reading them and moving the last look
need no lock); other commands exit 2 on a missing or bad id or scope.
"""
import json
import os
import sys
import time

BEAT_INTERVAL = 60
ID_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")


def valid_id(sid):
    return isinstance(sid, str) and sid[:1] not in ("", "_", "-") and ID_CHARS.issuperset(sid)


def find_workspace(root):
    """board.find_workspace without its imports."""
    folder = root
    while not os.path.isdir(os.path.join(folder, "workspace", "projects")):
        if os.path.dirname(folder) == folder:
            return os.path.join(root, "workspace")
        folder = os.path.dirname(folder)
    return os.path.join(folder, "workspace")


def beat_interval(criteria):
    """thresholds()'s beat interval by string search, so the tool hook's fast path skips re."""
    try:
        with open(criteria) as f:
            lines = f.read().splitlines()
    except (OSError, ValueError):
        return BEAT_INTERVAL
    for line in lines:
        start, end = line.find("Sessions:**") + len("Sessions:**"), line.find("(beat interval)")
        close = line.rfind("**", start, end)
        left = line.rfind("**", start, close)
        if start < len("Sessions:**") or end < 0 or left < 0 or "*" in line[close + 2:end]:
            continue
        value = line[left + 2:close].replace(",", "")
        try:
            return float(value) if "." in value else int(value)
        except ValueError:
            return BEAT_INTERVAL
    return BEAT_INTERVAL


def refresh(folder, sid, now, seen, interval):
    """Rewrite <folder>/<sid>.beat whole as seen and its old name when folder exists and the file is missing or at least
    interval seconds older than the timestamp now."""
    if not valid_id(sid):
        raise ValueError(f"bad session id {sid!r}")
    path = os.path.join(folder, sid + ".beat")
    if not os.path.isdir(folder):
        return
    try:
        if now - os.stat(path).st_mtime < interval:
            return
    except FileNotFoundError:
        pass
    try:
        with open(path) as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = None
    name = old.get("name") if isinstance(old, dict) else None
    tmp = os.path.join(folder, f".{sid}.beat.{os.urandom(6).hex()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({"seen": seen, "name": name if isinstance(name, str) and name.strip() else None}, f)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def fast_tool(argv, stdin, env):
    """The tool hook without the module's other imports, since it runs on every tool call."""
    opts = {}
    while argv:
        key, _, value = argv.pop(0).partition("=")
        if key not in ("--session", "--workspace"):
            return
        opts[key] = value or argv.pop(0)
    data = {} if stdin.isatty() else json.loads(stdin.read() or "null")
    data = data if isinstance(data, dict) else {}
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    workspace = opts.get("--workspace") or find_workspace(root)
    now = time.time()
    seen = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1e6):06d}+00:00"
    refresh(os.path.join(workspace, "sessions"), data.get("session_id") or opts.get("--session")
            or env.get("CLAUDE_CODE_SESSION_ID"), now, seen, beat_interval(os.path.join(root, "docs", "criteria.md")))


if __name__ == "__main__" and sys.argv[1:2] == ["tool"]:
    # A hook's nonzero exit can block the call, so any failure exits 0.
    try:
        fast_tool(sys.argv[2:], sys.stdin, os.environ)
    except BaseException:
        pass
    sys.exit(0)

import argparse  # noqa: E402
import datetime  # noqa: E402
import pathlib  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import records  # noqa: E402
import reserve_id  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
CRITERIA = ROOT / "docs/criteria.md"
DEFAULTS = {"claim TTL": 30, "beat interval": BEAT_INTERVAL, "view budget": 2000, "hook lock wait": 1,
            "end lock wait": 0.25, "pruning": 1}
SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[0-9]{3,})?")
TITLE = "session_title"
HOOKS = ("start", "prompt", "end", "tool")
EVENTS = ("claim", "release", "take-over", "decision", "handoff", "close", "post", "restart")
RESTART = re.compile(r"CLAUDE\.md|\.claude/settings\.json|\.claude/skills/[^/]+/SKILL\.md")
HANDOFF = re.compile(r"^---\nscope: ([^\n]*)\nfrom: ([^\n]*)\nat: ([^\n]*)\n---\n(.*)\Z", re.S)


def thresholds(criteria=CRITERIA):
    """ttl and prune as timedeltas, beat, wait and end_wait in seconds, budget in characters; each unreadable value
    takes its default."""
    try:
        text = pathlib.Path(criteria).read_text()
    except (OSError, UnicodeDecodeError):
        text = ""
    got = {}
    for label, default in DEFAULTS.items():
        m = re.search(rf"Sessions:\*\*.*?\*\*(\d[\d,]*(?:\.\d+)?)\*\*[^*\n]*\({label}\)", text)
        value = m and m[1].replace(",", "")
        got[label] = default if not m else float(value) if "." in value else int(value)
    return {"ttl": datetime.timedelta(minutes=got["claim TTL"]), "beat": got["beat interval"],
            "budget": got["view budget"], "wait": got["hook lock wait"], "end_wait": got["end lock wait"],
            "prune": datetime.timedelta(days=got["pruning"])}


def session_id(hook=None, arg=None, env=os.environ):
    return (hook or {}).get("session_id") or arg or env.get("CLAUDE_CODE_SESSION_ID")


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def title(hook):
    """The session's name from hook or status line input, or None."""
    return _text((hook or {}).get(TITLE))


def _utc(now):
    return (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)


def _folder(workspace):
    return pathlib.Path(workspace or board.find_workspace()) / "sessions"


def _path(workspace, sid, ext):
    if not valid_id(sid):
        raise ValueError(f"bad session id {sid!r}")
    return _folder(workspace) / f"{sid}{ext}"


def _read(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = data.encode() if isinstance(data, str) else data
    tmp = tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise


def _write(path, data):
    _put(path, json.dumps(data))


def _seen(data):
    try:
        at = datetime.datetime.fromisoformat(data["seen"])
    except (TypeError, KeyError, ValueError):
        return None
    return at if at.tzinfo else None


def freshness(presence, beat):
    """The newer `seen` of a presence and its beat (either may be None), or None when neither has one."""
    stamps = [s for s in (_seen(presence), _seen(beat)) if s]
    return max(stamps) if stamps else None


def stale(fresh, now=None, ttl=None):
    return fresh is None or _utc(now) - fresh > (ttl or thresholds()["ttl"])


def beat(session_id, name=None, now=None, workspace=None):
    """Write the beat file whole and without the lock. Only `refresh` reads it back, for the name alone, so a concurrent
    writer can't restore an older `seen`."""
    path = _path(workspace, session_id, ".beat")
    if path.parent.parent.is_dir():
        _write(path, {"seen": _utc(now).isoformat(), "name": name})


def tool(session_id, now=None, workspace=None, interval=None):
    """Rewrite the beat, keeping its name, when sessions/ exists and the beat file is missing or older than interval
    seconds (default the beat interval)."""
    now = _utc(now)
    refresh(str(_folder(workspace)), session_id, now.timestamp(), now.isoformat(),
            thresholds()["beat"] if interval is None else interval)


def _stamp(path, data):
    seen = _seen(data)
    if seen:
        return seen
    try:
        return datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)
    except OSError:
        return None


def _unlink(*paths):
    for path in paths:
        path.unlink(missing_ok=True)


def _name(presence, beat, sid):
    return _text((presence or {}).get("name")) or _text((beat or {}).get("name")) or sid


def _notices(workspace, events, now):
    """Append a notice per (scope, text, session, name, event[, holder]) under the caller's lock; a failed post is
    dropped so it never changes the command."""
    for scope, text, sid, name, event, *holder in events:
        try:
            records.append_locked(workspace, scope=scope, kind="notice", text=text, now=now, attrs={
                "session": sid, "name": name, "event": event, **({"holder": holder[0]} if holder else {})})
        except Exception:
            pass


def prune(workspace, now, age):
    """Remove presence whose freshness is older than age, with its beat and last look, posting a release for each
    scope it held; beat and last-look files with no presence older than age; and handoffs taken longer ago than age.
    The caller holds the lock."""
    folder = _folder(workspace)
    if not folder.is_dir():
        return
    events = []
    for path in folder.glob("*.json"):
        beat_path = path.with_suffix(".beat")
        presence, b = _read(path), _read(beat_path)
        fresh = freshness(presence, b) or _stamp(path, None)
        if fresh and now - fresh > age:
            _unlink(path, beat_path, path.with_suffix(".looked"))
            name = _name(presence, b, path.stem)
            events += [(s, f"{s} released: session {name} pruned", path.stem, name, "release")
                       for s in _scopes(presence or {})]
    for path in [*folder.glob("*.beat"), *folder.glob("*.looked")]:
        if not path.with_suffix(".json").exists():
            fresh = _stamp(path, _read(path))
            if fresh and now - fresh > age:
                _unlink(path)
    for path in (folder / "handoffs/taken").glob("*.md"):
        taken = _stamp(path, None)
        if taken and now - taken > age:
            _unlink(path)
    _notices(folder.parent, events, now)


def migrate(workspace):
    """Move <workspace>/handoff.md, unless empty, into a handoff for all from `migrated` at its mtime, named by that
    mtime so a rerun after an interruption only removes it. The caller holds the lock."""
    folder, old = _folder(workspace) / "handoffs", _folder(workspace).parent / "handoff.md"
    try:
        body, mtime = old.read_bytes(), old.stat().st_mtime
    except OSError:
        return
    at = datetime.datetime.fromtimestamp(mtime, datetime.timezone.utc)
    name = f"{at:%Y%m%dT%H%M%SZ}-all+migrated.md"
    if body.strip() and not (folder / name).exists() and not (folder / "taken" / name).exists():
        _put(folder / name, f"---\nscope: all\nfrom: migrated\nat: {at.isoformat()}\n---\n".encode() + body)
    _unlink(old)


def start(session_id, cwd, name=None, now=None, workspace=None, wait=None, limits=None):
    """Register or refresh the session, keeping its claims, after pruning and migrating; a name, when given, is its
    custom name."""
    now, limits = _utc(now), limits or thresholds()
    path = _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        prune(workspace, now, limits["prune"])
        migrate(workspace)
        presence = _read(path) or {"id": session_id, "started": now.isoformat(), "projects": [], "items": []}
        presence.update(cwd=str(cwd), seen=now.isoformat())
        if name:
            presence["name"] = name
        _write(path, presence)


def end(session_id, workspace=None, wait=None, now=None):
    """Remove the presence, beat and last-look files under the lock if it comes free within wait (default the end lock
    wait), then post a release for each scope held; else remove them without the lock, posting nothing."""
    path = _path(workspace, session_id, ".json")
    looked = path.with_suffix(".looked")
    files = (path, path.with_suffix(".beat")) + ((looked,) if looked.exists() else ())
    try:
        with reserve_id.workspace_lock(path.parent.parent, thresholds()["end_wait"] if wait is None else wait):
            presence, b = _read(path) or {}, _read(files[1])
            _unlink(*files)
            name = _name(presence, b, session_id)
            _notices(path.parent.parent, [(s, f"released {s}", session_id, name, "release") for s in _scopes(presence)],
                     _utc(now))
    except TimeoutError:
        _unlink(*files)


def _list(presence, key):
    value = presence.get(key)
    return value if isinstance(value, list) else []


def _item(presence, scope):
    return next((i for i in _list(presence, "items") if isinstance(i, dict) and i.get("scope") == scope), None)


def _holds(presence, scope):
    return bool(_item(presence, scope)) if "/" in scope else scope in _list(presence, "projects")


def _scopes(presence):
    return [p for p in _list(presence, "projects") if isinstance(p, str)] + [i["scope"] for i in _items(presence)]


def _drop(presence, scope):
    presence["projects"] = [p for p in _list(presence, "projects") if p != scope]
    presence["items"] = [i for i in _list(presence, "items") if not (isinstance(i, dict) and i.get("scope") == scope)]


def _own(path, session_id, cwd, now):
    presence = _read(path) or {"id": session_id, "started": now.isoformat(), "cwd": str(cwd), "projects": [],
                               "items": []}
    presence["seen"] = now.isoformat()
    return presence


def claim(session_id, scope, phase=None, take_over=False, cwd=".", now=None, workspace=None, wait=None, limits=None):
    """Claim a project or item under the lock, refreshing this session's `seen` whatever the outcome, and post a claim
    or take-over notice unless refused or already held. Returns (0, holders taken over), (3, fresh holders) or
    (4, stale holders); take_over moves the claim from stale holders, never recreating a holder's removed file."""
    if not SCOPE.fullmatch(scope):
        raise ValueError(f"bad scope {scope!r}")
    now, limits = _utc(now), limits or thresholds()
    path = _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        holders = [s for s in read(workspace, now, limits) if s["id"] != session_id and _holds(s, scope)]
        fresh = [h for h in holders if not h["stale"]]
        code = 3 if fresh else 4 if holders and not take_over else 0
        presence = _own(path, session_id, cwd, now)
        held = _holds(presence, scope)
        if not code:
            for h in holders:
                other = path.with_name(f"{h['id']}.json")
                data = _read(other)
                if data:
                    _drop(data, scope)
                    _write(other, data)
            phase = phase or (_item(presence, scope) or {}).get("phase")
            _drop(presence, scope)
            if "/" in scope:
                presence["items"].append({"scope": scope, "phase": phase})
            else:
                presence["projects"].append(scope)
        _write(path, presence)
        if not code and (holders or not held):
            names = ", ".join(h["name"] for h in holders)
            text, event = (f"took over {scope} from {names}", "take-over") if holders else (
                "claimed " + _label({"scope": scope, "phase": phase}), "claim")
            name = _name(presence, _read(path.with_suffix(".beat")), session_id)
            _notices(path.parent.parent, [(scope, text, session_id, name, event)], now)
    return code, fresh or holders


def _who(workspace, sid):
    path = _path(workspace, sid, ".json")
    return _name(_read(path), _read(path.with_suffix(".beat")), sid)


def move(caller, old, new, scope, cwd=".", now=None, workspace=None, wait=None, limits=None):
    """hq's claim move for a dead slot's replacement, under the lock: old's claim on the item goes to new, or new
    claims it when old holds none, with a take-over notice from the caller. Returns (0, []), or changes nothing and
    returns (3, fresh holders) or (4, stale holders other than old); slots.Refused or board.NoRun unless the caller owns
    their active run."""
    import slots  # here, not at the top: slots imports sessions
    if "/" not in scope or not SCOPE.fullmatch(scope):
        raise ValueError(f"bad item {scope!r}")
    now, limits = _utc(now), limits or thresholds()
    path, source = _path(workspace, new, ".json"), _path(workspace, old, ".json")
    ws = path.parent.parent
    with reserve_id.workspace_lock(ws, wait):
        record = slots.load(ws)
        was, to = slots.row(record, old), slots.row(record, new)
        slots.owned(ws, was["grant"], caller)
        if not was["replaced"] or to["replaced"] or {was["item"], to["item"]} != {scope} or was["grant"] != to["grant"]:
            raise ValueError(f"{old} isn't marked replaced by {new} on {scope} in the slot record")
        everyone = read(ws, now, limits)
        holders = [s for s in everyone if s["id"] not in (old, new) and _holds(s, scope)]
        fresh = [h for h in holders if not h["stale"]]
        if holders:
            return (3, fresh) if fresh else (4, holders)
        data, presence = _read(source), _read(path) or {"id": new, "started": now.isoformat(), "seen": now.isoformat(),
                                                         "cwd": str(cwd), "projects": [], "items": []}
        phase = (_item(data or {}, scope) or _item(presence, scope) or {}).get("phase")
        if data and _holds(data, scope):
            _drop(data, scope)
            _write(source, data)
        _drop(presence, scope)
        presence["items"].append({"scope": scope, "phase": phase})
        _write(path, presence)
        _notices(ws, [(scope, f"moved {scope} from {_who(ws, old)} to {_who(ws, new)}", caller, _who(ws, caller),
                       "take-over", new)], now)
    return 0, []


def release_holder(caller, holder, scope, now=None, workspace=None, wait=None):
    """hq's release of a slot's claim, under the lock, with a release notice from the caller; slots.Refused when
    slots.may_write doesn't allow the caller."""
    import slots  # here, not at the top: slots imports sessions
    now, path = _utc(now), _path(workspace, holder, ".json")
    ws = path.parent.parent
    listing = slots.look(ws, caller, [holder])
    with reserve_id.workspace_lock(ws, wait):
        slots.may_write(ws, slots.load(ws), caller, holder, listing)
        presence = _read(path)
        if presence and _holds(presence, scope):
            _drop(presence, scope)
            _write(path, presence)
            _notices(ws, [(scope, f"released {scope} from {_who(ws, holder)}", caller, _who(ws, caller), "release",
                           holder)], now)


def prompt(session_id, cwd=".", name=None, now=None, workspace=None, wait=None):
    """Refresh `seen` and, when given, the custom name under the lock."""
    now, path = _utc(now), _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        presence = _own(path, session_id, cwd, now)
        if name:
            presence["name"] = name
        _write(path, presence)


def release(session_id, scope, cwd=".", now=None, workspace=None, wait=None):
    """Drop a scope from this session's claims under the lock, posting a release notice; a scope it doesn't hold only
    refreshes `seen`."""
    now, path = _utc(now), _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        presence = _own(path, session_id, cwd, now)
        held = _holds(presence, scope)
        _drop(presence, scope)
        _write(path, presence)
        if held:
            name = _name(presence, _read(path.with_suffix(".beat")), session_id)
            _notices(path.parent.parent, [(scope, f"released {scope}", session_id, name, "release")], now)


def named(session_id, workspace=None):
    """Whether the session has a custom name: its presence `name`."""
    return bool(_text((_read(_path(workspace, session_id, ".json")) or {}).get("name")))


def suggestion(scope):
    return f"/rename {scope.replace('/', '-')} <context>"


def read(workspace=None, now=None, limits=None):
    """Every readable presence, by start time, with `seen` its freshness, `name` the presence name, else the beat's,
    else the id, and `stale` past the claim TTL."""
    now, limits, folder = _utc(now), limits or thresholds(), _folder(workspace)
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        presence, b = _read(path), _read(path.with_suffix(".beat"))
        if not presence or presence.get("id") != path.stem:
            continue
        fresh = freshness(presence, b)
        out.append({**presence, "seen": fresh.isoformat() if fresh else None,
                    "name": _name(presence, b, presence["id"]),
                    "stale": stale(fresh, now, limits["ttl"])})
    return sorted(out, key=lambda s: str(s.get("started")))


def _items(session):
    return [i for i in _list(session, "items") if isinstance(i, dict) and isinstance(i.get("scope"), str)]


def claimed_elsewhere(workspace, me, now=None):
    """The item scopes claimed by fresh sessions other than me; empty when me is None."""
    if not me:
        return set()
    return {i["scope"] for s in read(workspace, now) if s["id"] != me and not s["stale"] for i in _items(s)}


def _label(item):
    return f"{item['scope']} ({item['phase']})" if item.get("phase") else item["scope"]


def _when(session):
    return datetime.datetime.fromisoformat(session["seen"]) if session["seen"] else datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc)


def _ago(now, at):
    minutes = max(0, int((now - at).total_seconds() // 60))
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h"


def _block(session, me, shown, now):
    age = f"seen {_ago(now, _when(session))} ago" if session["seen"] else "never seen"
    lines = [f"- {session['name']}" + (" (this session)" if session["id"] == me else "") + f", {age}"
             + (", stale" if session["stale"] else "")]
    for project in (p for p in _list(session, "projects") if isinstance(p, str)):
        lines.append(f"  - project {project}")
        lines += [f"    - {_label(i)} by {o['name']}" for o in shown if o is not session for i in _items(o)
                  if i["scope"].split("/")[0] == project]
    return "\n".join(lines + [f"  - {_label(i)}" for i in _items(session)])


def notices(workspace, me, now=None, full=False):
    """Unexpired notices, read without the lock, leaving out me's own unless `full`: those on an item me claims, then
    on a project it claims, an item in one, or all, then the rest; newest first in each. A notice without the session,
    name and event attrs is skipped."""
    presence = (_read(_path(workspace, me, ".json")) or {}) if me else {}
    projects = {p for p in _list(presence, "projects") if isinstance(p, str)}
    items = {i["scope"] for i in _items(presence)}
    try:
        found = records.read(workspace or board.find_workspace(), now=_utc(now))
    except OSError:
        found = []
    found = [r for r in found if r["kind"] == "notice" and all(isinstance(r["attrs"].get(k), str) for k in (
        "session", "name", "event")) and (full or r["attrs"]["session"] != me)]

    def rank(r):
        return 0 if r["scope"] in items else 1 if r["scope"] == "all" or r["scope"].split("/")[0] in projects else 2

    return sorted(sorted(found, key=lambda r: r["at"], reverse=True), key=rank)


def _at(record):
    return datetime.datetime.fromisoformat(record["at"])


def _line(record, now):
    attrs = record["attrs"]
    return (f"- {_flat(record['scope'])} · {_flat(attrs['event'])} · {_flat(attrs['name'])}, "
            f"{_ago(now, _at(record))} ago: {_flat(record['text'])}")


def _looked(path):
    try:
        at = datetime.datetime.fromisoformat(path.read_text().strip())
    except (OSError, ValueError):
        return None
    return at if at.tzinfo else None


def _look(workspace, me, found):
    """Set me's last look to the newest `at` in found, unless found is empty or it already is."""
    path = _path(workspace, me, ".looked")
    if found and _at(newest := max(found, key=_at)) != _looked(path):
        _put(path, newest["at"])


def _flat(text):
    """text on one line, so another session's notice can't add lines that pass for the view's own."""
    return " ".join(text.split())


def _listing(heading, lines, room, command):
    """heading and lines cut to room characters with a +N more line naming command; only that line when no line fits,
    and empty when it doesn't fit either."""
    n, size, best = len(lines), len(heading), None
    for k in range(n + 1):
        size += len(lines[k - 1]) + 1 if k else 0
        more = [f"+{n - k} more: python3 -I scripts/sessions.py {command}"] if k < n else []
        if (size + bool(more) if k else 0) + sum(map(len, more)) <= room:
            best = k, more
    if best is None:
        return ""
    k, more = best
    return "\n".join(([heading, *lines[:k]] if k else []) + more)


def render(workspace, me, now=None, limits=None, others=False, full=False, start=False, found=None):
    """The view as text, within the view budget unless `full`. Sessions: this session first unless `others`, then the
    rest by most recent, each with its claims and the items other sessions hold inside its projects. Then, when
    `start`, this session's handoffs; then, unless `others`, the notices `notices` ranks, or found, its full read, when
    given. Without a custom name, the view ends with a /rename suggestion for this session's first claimed item,
    reserved first; the handoffs fill what the sessions leave, and the notices what is left after both."""
    now, limits = _utc(now), limits or thresholds()
    budget = float("inf") if full else limits["budget"]
    everyone = read(workspace, now, limits)
    mine = [s for s in everyone if s["id"] == me]
    shown = ([] if others else mine) + sorted((s for s in everyone if s["id"] != me), key=_when, reverse=True)
    if others and not shown:
        return ""
    blocks = [_block(s, me, shown, now) for s in shown]
    items = _items(mine[0]) if mine and not others and not named(me, workspace) else []
    tail = suggestion(items[0]["scope"]) if items else ""

    def head(k):
        more = [f"+{len(blocks) - k} more: python3 -I scripts/sessions.py view --all"] if k < len(blocks) else []
        return "\n".join(["Other sessions:" if others else "Sessions:", *blocks[:k], *more]) if shown else ""

    for k in range(len(blocks), -1, -1):
        parts = [p for p in (head(k), tail) if p]
        if len("\n".join(parts)) <= budget:
            break
    else:
        return "\n".join(parts)[:budget]
    found = [] if others else notices(workspace, me, now, full) if found is None else [
        r for r in found if full or r["attrs"]["session"] != me]
    lines = [_line(r, now) for r in found]
    sections = [lambda room: handoff_block(workspace, me, room)] if start else []
    for make in sections + [lambda room: _listing("Notices:", lines, room, "view --all")]:
        used = len("\n".join(parts))
        part = make(budget - used - bool(used))
        if part:
            parts.insert(len(parts) - bool(tail), part)
    return "\n".join(parts)


def handoff_scope(scope):
    return isinstance(scope, str) and (scope == "all" or bool(SCOPE.fullmatch(scope)) and scope.split("/")[0] != "all")


def write_handoff(session_id, scope, body, now=None, workspace=None, wait=None):
    """Write body as a new handoff from session_id for scope under the lock and return its file name; a name already
    used, in handoffs/ or taken/, gets a numeric suffix."""
    if not handoff_scope(scope):
        raise ValueError(f"bad scope {scope!r}")
    if not _text(body):
        raise ValueError("empty body")
    now, folder = _utc(now), _path(workspace, session_id, ".json").parent / "handoffs"
    base = f"{now:%Y%m%dT%H%M%SZ}-{scope.replace('/', '-')}"
    with reserve_id.workspace_lock(folder.parent.parent, wait):
        name, n = f"{base}.md", 1
        while (folder / name).exists() or (folder / "taken" / name).exists():
            n += 1
            name = f"{base}-{n}.md"
        _put(folder / name, f"---\nscope: {scope}\nfrom: {session_id}\nat: {now.isoformat()}\n---\n{body}")
    return name


def _handoff(path):
    try:
        m = HANDOFF.match(path.read_text(errors="replace"))
    except OSError:
        return None
    return m and {"file": path.name, "scope": m[1], "from": m[2], "at": m[3], "body": m[4]}


def _matches(handoff, scope):
    got = handoff["scope"]
    return got in ("all", scope, scope.split("/")[0]) or "/" not in scope and got.split("/")[0] == scope


def handoffs(workspace=None, me=None, scope=None):
    """The untaken handoffs, by file name, matching scope, else any project or item session me claims, else all."""
    if scope is not None and not handoff_scope(scope):
        raise ValueError(f"bad scope {scope!r}")
    scopes = [scope]
    if scope is None:
        presence = (_read(_path(workspace, me, ".json")) or {}) if me else {}
        scopes = _scopes(presence)
    folder = _folder(workspace) / "handoffs"
    found = (_handoff(p) for p in sorted(folder.glob("*.md")))
    return [h for h in found if h and (not scopes or any(_matches(h, s) for s in scopes))]


def take_handoff(name, now=None, workspace=None, wait=None):
    """Move the named handoff to taken/ under the lock, with the take time as its mtime, and return its body; None
    when it's missing or already taken."""
    if not name or "/" in name or ".." in name:
        raise ValueError(f"bad handoff name {name!r}")
    now, folder = _utc(now), _folder(workspace) / "handoffs"
    with reserve_id.workspace_lock(folder.parent.parent, wait):
        path = folder / name
        if not path.is_file():
            return None
        text = path.read_text(errors="replace")
        (folder / "taken").mkdir(exist_ok=True)
        os.rename(path, folder / "taken" / name)
        os.utime(folder / "taken" / name, (now.timestamp(), now.timestamp()))
    m = HANDOFF.match(text)
    return m[4] if m else text


def handoff_block(workspace, me, room):
    """The handoffs `handoffs(workspace, me)` returns, one line each, cut to room characters with a +N more line; only
    that line when no handoff fits, and empty when it doesn't fit either."""
    lines = [f"- {h['file']}: {h['scope']}, from {h['from']}, at {h['at']}" for h in handoffs(workspace, me)]
    return _listing("Handoffs:", lines, room, "handoff list")


def start_view(workspace, me, now=None, limits=None, found=None):
    """`render` with this session's handoffs."""
    return render(workspace, me, now, limits, start=True, found=found)


def prompt_view(workspace, me, now=None, limits=None):
    """Other sessions' notices dated after me's last look (all when unset), ranked by `notices` and cut to the view
    budget, read without the lock; then the last look moves to the newest `at` read, own included."""
    now, limits = _utc(now), limits or thresholds()
    last, found = _looked(_path(workspace, me, ".looked")), notices(workspace, me, now, full=True)
    new = [_line(r, now) for r in found if r["attrs"]["session"] != me and (last is None or _at(r) > last)]
    _look(workspace, me, found)
    return _listing("Notices:", new, limits["budget"], "view --all")


def handoff_cli(argv):
    p = argparse.ArgumentParser(prog="sessions.py handoff", description="Per-file handoffs between sessions")
    p.add_argument("action", choices=("write", "list", "take"))
    p.add_argument("name", nargs="?")
    p.add_argument("--scope")
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args(argv)
    sid, workspace = session_id(arg=a.session), a.workspace or board.find_workspace()
    try:
        if (a.action == "take") != (a.name is not None):
            raise ValueError(f"unexpected name {a.name!r}" if a.name else "missing name")
        if a.action == "write":
            print(write_handoff(sid, a.scope, sys.stdin.read(), workspace=workspace))
        elif a.action == "list":
            for h in handoffs(workspace, sid, a.scope):
                print("\t".join((h["file"], h["scope"], h["from"], h["at"])))
        else:
            body = take_handoff(a.name, workspace=workspace)
            if body is None:
                return 3
            sys.stdout.write(body)
    except ValueError as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 2
    return 0


def post(session_id, scope, text, event="post", now=None, workspace=None, limits=None, registry=None):
    """Append a notice from session_id through records.append and return (its at, the names to push): other fresh
    sessions holding the item scope whose listed name isn't their id."""
    if not handoff_scope(scope):
        raise ValueError(f"bad scope {scope!r}")
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r}")
    now, workspace = _utc(now), workspace or board.find_workspace()
    everyone = read(workspace, now, limits)
    name = next((s["name"] for s in everyone if s["id"] == session_id), session_id)
    at = records.append(workspace, scope=scope, kind="notice", text=text, registry=registry, now=now,
                        attrs={"session": session_id, "name": name, "event": event})
    push = [s["name"] for s in everyone if "/" in scope and s["id"] != session_id and not s["stale"]
            and s["name"] != s["id"] and _holds(s, scope)]
    return at, push


def post_cli(argv):
    p = argparse.ArgumentParser(prog="sessions.py post", description="Post a notice to other sessions")
    p.add_argument("--scope", required=True)
    text = p.add_mutually_exclusive_group(required=True)
    text.add_argument("--text")
    text.add_argument("--text-file", type=pathlib.Path)
    p.add_argument("--event", choices=EVENTS, default="post")
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args(argv)
    sid = session_id(arg=a.session)
    if not valid_id(sid):
        sys.stderr.write(f"sessions: bad or missing session id {sid!r}\n")
        return 2
    if not handoff_scope(a.scope):
        sys.stderr.write(f"sessions: bad scope {a.scope!r}\n")
        return 2
    try:
        body = a.text if a.text_file is None else a.text_file.read_text().strip()
    except (OSError, UnicodeDecodeError) as e:
        sys.stderr.write(f"sessions: unreadable text file: {e}\n")
        return 2
    try:
        at, push = post(sid, a.scope, body, a.event, workspace=a.workspace)
    except (ValueError, OSError) as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 1
    print(f"posted {at}")
    for name in push:
        print(f"push: {_flat(name)}")
    return 0


def _git(repo, *args):
    try:
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise ValueError(f"git: {e}") from None
    if out.returncode:
        raise ValueError(out.stderr.strip() or f"git {args[0]} failed")
    return out.stdout


def restart_files(repo, frm, to):
    """(to's short sha, the restart files frm..to changes, both sides of a rename); ValueError on a bad repo or sha."""
    _git(repo, "rev-parse", "--git-dir")
    shas = []
    for sha in (frm, to):
        try:
            shas.append(_git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{sha}^{{commit}}").strip())
        except ValueError:
            raise ValueError(f"bad sha {sha!r}") from None
    changed = _git(repo, "diff", "--name-only", "--no-renames", *shas).splitlines()
    return _git(repo, "rev-parse", "--short", shas[1]).strip(), [f for f in changed if RESTART.fullmatch(f)]


def restart(session_id, short, files, now=None, workspace=None, limits=None, registry=None):
    """Post `restart needed: <short> changed <files>` for all and return (its at, the names to push: every other fresh
    session whose listed name isn't its id)."""
    now, workspace = _utc(now), workspace or board.find_workspace()
    at, _ = post(session_id, "all", f"restart needed: {short} changed {', '.join(files)}", "restart", now, workspace,
                 limits, registry)
    return at, [s["name"] for s in read(workspace, now, limits) if s["id"] != session_id and not s["stale"]
                and s["name"] != s["id"]]


def agents(timeout=10):
    """Claude Code's session listing (`claude agents --json`), or None on any failure."""
    try:
        out = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, check=True)
        data = json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, list) else None


def started(session_id, workspace=None, listing=None):
    """The session's process start: its listing entry's `startedAt` (epoch ms), else its presence `started`, else
    None."""
    for entry in listing or ():
        ms = entry.get("startedAt") if isinstance(entry, dict) and entry.get("sessionId") == session_id else None
        if isinstance(ms, (int, float)) and not isinstance(ms, bool):
            try:
                return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
            except (OverflowError, OSError, ValueError):
                break
    try:
        at = datetime.datetime.fromisoformat(_read(_path(workspace, session_id, ".json"))["started"])
    except (TypeError, KeyError, ValueError):
        return None
    return at if at.tzinfo else None


def restart_due(session_id, workspace=None, now=None, listing=None):
    """The newest restart notice, own included, posted after the session's start; None without one or a start."""
    since = started(session_id, workspace, listing)
    due = [r for r in notices(workspace, session_id, now, full=True) if r["attrs"]["event"] == "restart"
           and _at(r) > since] if since else []
    return max(due, key=_at, default=None)


def restart_cli(argv):
    p = argparse.ArgumentParser(prog="sessions.py restart", description="Post a restart notice for a range")
    p.add_argument("--from", dest="frm", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--repo", type=pathlib.Path, default=pathlib.Path("."))
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args(argv)
    sid = session_id(arg=a.session)
    if not valid_id(sid):
        sys.stderr.write(f"sessions: bad or missing session id {sid!r}\n")
        return 2
    try:
        short, files = restart_files(a.repo, a.frm, a.to)
    except ValueError as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 2
    if not files:
        return 0
    try:
        at, push = restart(sid, short, files, workspace=a.workspace)
    except (ValueError, OSError) as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 1
    print(f"posted {at}")
    for name in push:
        print(f"push: {_flat(name)}")
    return 0


def restart_due_cli(argv):
    p = argparse.ArgumentParser(prog="sessions.py restart-due", description="Print a restart notice due here")
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args(argv)
    sid = session_id(arg=a.session)
    if not valid_id(sid):
        sys.stderr.write(f"sessions: bad or missing session id {sid!r}\n")
        return 2
    now = _utc(None)
    due = restart_due(sid, a.workspace or board.find_workspace(), now, agents())
    if due is None:
        return 1
    print(_line(due, now))
    return 0


def hook_input(stream):
    """The hook JSON object from stream, or {} when it isn't one."""
    if stream is None or stream.isatty():
        return {}
    try:
        data = json.loads(stream.read())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def hook(command, data, arg=None, workspace=None):
    """Run a hook command and return its output ("" for none); raises on any failure, TimeoutError past the wait
    except for prompt's refresh."""
    sid, workspace, limits = session_id(data, arg), workspace or board.find_workspace(), thresholds()
    if command == "tool":
        tool(sid, workspace=workspace, interval=limits["beat"])
        return ""
    if command == "end":
        end(sid, workspace, limits["end_wait"])
        return ""
    cwd = data["cwd"] if isinstance(data.get("cwd"), str) else os.getcwd()
    if command == "prompt":
        known = _read(_path(workspace, sid, ".json")) is not None
        try:
            prompt(sid, cwd, title(data), workspace=workspace, wait=limits["wait"])
        except TimeoutError:
            pass
        event, view = "UserPromptSubmit", prompt_view(workspace, sid, limits=limits) if known else ""
    else:
        start(sid, cwd, title(data), workspace=workspace, wait=limits["wait"], limits=limits)
        found = notices(workspace, sid, full=True)
        event, view = "SessionStart", start_view(workspace, sid, limits=limits, found=found)
        _look(workspace, sid, found)
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": view}}) if view else ""


def slot_cli(a):
    replace = a.command == "claim" and a.replace and a.to and not (a.holder or a.take_over or a.phase)
    if not (replace or a.command == "release" and a.holder and not (a.replace or a.to)) or a.session is not None \
            or not a.scope or not SCOPE.fullmatch(a.scope):
        sys.stderr.write("sessions: use claim <item> --replace OLD --to NEW or release <scope> --holder SID, without "
                         "--session: this session is CLAUDE_CODE_SESSION_ID\n")
        return 2
    import slots  # here, not at the top: slots imports sessions
    sid, workspace = os.environ.get("CLAUDE_CODE_SESSION_ID"), a.workspace or board.find_workspace()
    try:
        if not valid_id(sid):
            raise ValueError("CLAUDE_CODE_SESSION_ID is unset or invalid")
        if not replace:
            release_holder(sid, a.holder, a.scope, workspace=workspace)
            return 0
        code, holders = move(sid, a.replace, a.to, a.scope, os.getcwd(), workspace=workspace)
    except (slots.Refused, board.NoRun) as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 1
    except ValueError as e:
        sys.stderr.write(f"sessions: {e}\n")
        return 2
    names = ", ".join(h["name"] for h in holders)
    print(f"{a.scope} is held by {names}" + (", stale" if code == 4 else "") if code else f"moved {a.scope} to {a.to}")
    return code


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=(*HOOKS, "claim", "release", "view"))
    p.add_argument("scope", nargs="?")
    p.add_argument("--phase")
    p.add_argument("--take-over", action="store_true")
    p.add_argument("--replace")
    p.add_argument("--to")
    p.add_argument("--holder")
    p.add_argument("--all", action="store_true")
    p.add_argument("--others", action="store_true")
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    argv = sys.argv[1:] if argv is None else argv
    cli = {"handoff": handoff_cli, "post": post_cli, "restart": restart_cli, "restart-due": restart_due_cli}
    if argv[:1] and argv[0] in cli:
        return cli[argv[0]](argv[1:])
    if argv[:1] and argv[0] in HOOKS:
        # A hook's nonzero exit can block the prompt, so even a bad command line exits 0.
        try:
            a = p.parse_args(argv)
            if a.scope:
                raise ValueError(f"unexpected scope {a.scope!r}")
            out = hook(a.command, hook_input(sys.stdin), a.session, a.workspace)
        except (Exception, SystemExit):
            return 0
        if out:
            print(out)
        return 0
    a = p.parse_args(argv)
    if a.replace or a.to or a.holder:
        return slot_cli(a)
    sid = session_id(arg=a.session)
    if not valid_id(sid):
        sys.stderr.write(f"sessions: bad or missing session id {sid!r}\n")
        return 2
    if (a.command in ("claim", "release")) != bool(a.scope) or (a.scope and not SCOPE.fullmatch(a.scope)):
        sys.stderr.write(f"sessions: bad or missing scope {a.scope!r}\n")
        return 2
    workspace = a.workspace or board.find_workspace()
    if a.command == "claim":
        code, holders = claim(sid, a.scope, a.phase, a.take_over, os.getcwd(), workspace=workspace)
        names = ", ".join(h["name"] for h in holders)
        if code == 3:
            print(f"{a.scope} is held by {names}")
        elif code == 4:
            print(f"{a.scope} is held by {names}, stale: --take-over takes it")
        else:
            print(f"claimed {a.scope}" + (f", taken over from {names}" if holders else ""))
            if "/" in a.scope and not named(sid, workspace):
                print(suggestion(a.scope))
        return code
    if a.command == "view":
        out = render(workspace, sid, others=a.others, full=a.all)
        if out:
            print(out)
        return 0
    release(sid, a.scope, os.getcwd(), workspace=workspace)
    return 0


if __name__ == "__main__":
    sys.exit(main())
