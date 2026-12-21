"""The session board: one presence file per Claude Code session in <workspace>/sessions/.

<id>.json (id, cwd, started, seen, projects, items) changes only under the workspace lock; <id>.beat (seen, name) is
written lock-free, each write whole and built from its own input. A session's freshness is the newer of the two
`seen` values. Thresholds come from docs/criteria.md's Sessions bullet.

Usage:
    python3 -I scripts/sessions.py start [--session ID] [--workspace PATH]
        registers or refreshes this session and prunes presence past the pruning age
    python3 -I scripts/sessions.py end [--session ID] [--workspace PATH]
        removes this session's presence and beat files
    python3 -I scripts/sessions.py claim <project>[/<id>] [--phase P] [--take-over] [--session ID] [--workspace PATH]
        claims a project or item: exit 0 claimed (with a /rename suggestion for an item when this session has no
        name), 3 held by another fresh session, 4 held by a stale one unless --take-over moves it; prints the holder
    python3 -I scripts/sessions.py release <project>[/<id>] [--session ID] [--workspace PATH]
        drops the scope from this session's claims, if held
The session id is the hook input's session_id, else --session, else CLAUDE_CODE_SESSION_ID. A start or end lock wait
past the hook lock wait exits 0, printing nothing; a missing or bad id or scope exits 2.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import reserve_id  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
CRITERIA = ROOT / "docs/criteria.md"
DEFAULTS = {"claim TTL": 30, "view budget": 2000, "hook lock wait": 1, "pruning": 1}
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SCOPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[0-9]{3,})?$")
TITLE = "session_title"


def thresholds(criteria=CRITERIA):
    """ttl and prune as timedeltas, wait in seconds, budget in characters; each unreadable value takes its default."""
    try:
        text = pathlib.Path(criteria).read_text()
    except (OSError, UnicodeDecodeError):
        text = ""
    got = {}
    for label, default in DEFAULTS.items():
        m = re.search(rf"Sessions:\*\*.*?\*\*([\d,]+)\*\*[^*\n]*\({label}\)", text)
        got[label] = int(m.group(1).replace(",", "")) if m else default
    return {"ttl": datetime.timedelta(minutes=got["claim TTL"]), "budget": got["view budget"],
            "wait": got["hook lock wait"], "prune": datetime.timedelta(days=got["pruning"])}


def session_id(hook=None, arg=None, env=os.environ):
    return (hook or {}).get("session_id") or arg or env.get("CLAUDE_CODE_SESSION_ID")


def title(hook):
    """The session's name from hook or status line input, or None."""
    value = (hook or {}).get(TITLE)
    return value if isinstance(value, str) and value.strip() else None


def _utc(now):
    return (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)


def _folder(workspace):
    return pathlib.Path(workspace or board.find_workspace()) / "sessions"


def _path(workspace, sid, ext):
    if not isinstance(sid, str) or not SESSION_ID.match(sid):
        raise ValueError(f"bad session id {sid!r}")
    return _folder(workspace) / f"{sid}{ext}"


def _read(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with tmp:
            json.dump(data, tmp)
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise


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
    """Write the beat file whole and without the lock: never read back, so a concurrent writer can't restore older
    values."""
    _write(_path(workspace, session_id, ".beat"), {"seen": _utc(now).isoformat(), "name": name})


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


def prune(workspace, now, age):
    """Remove presence whose freshness is older than age, with its beat, and beat files with no presence older than
    age. The caller holds the lock."""
    folder = _folder(workspace)
    if not folder.is_dir():
        return
    for path in folder.glob("*.json"):
        beat_path = path.with_suffix(".beat")
        fresh = freshness(_read(path), _read(beat_path)) or _stamp(path, None)
        if fresh and now - fresh > age:
            _unlink(path, beat_path)
    for path in folder.glob("*.beat"):
        if not path.with_suffix(".json").exists():
            fresh = _stamp(path, _read(path))
            if fresh and now - fresh > age:
                _unlink(path)


def start(session_id, cwd, name=None, now=None, workspace=None, wait=None, limits=None):
    """Register or refresh the session, keeping its claims, after pruning. A name, when given, goes to the beat."""
    now, limits = _utc(now), limits or thresholds()
    path = _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        prune(workspace, now, limits["prune"])
        presence = _read(path) or {"id": session_id, "started": now.isoformat(), "projects": [], "items": []}
        presence.update(cwd=str(cwd), seen=now.isoformat())
        _write(path, presence)
    if name is not None:
        beat(session_id, name, now, workspace)


def end(session_id, workspace=None, wait=None):
    """Remove the presence and beat files under the lock; past the wait, without it."""
    path = _path(workspace, session_id, ".json")
    files = (path, path.with_suffix(".beat"))
    try:
        with reserve_id.workspace_lock(path.parent.parent, thresholds()["wait"] if wait is None else wait):
            _unlink(*files)
    except TimeoutError:
        _unlink(*files)


def _list(presence, key):
    value = presence.get(key)
    return value if isinstance(value, list) else []


def _item(presence, scope):
    return next((i for i in _list(presence, "items") if isinstance(i, dict) and i.get("scope") == scope), None)


def _holds(presence, scope):
    return bool(_item(presence, scope)) if "/" in scope else scope in _list(presence, "projects")


def _drop(presence, scope):
    presence["projects"] = [p for p in _list(presence, "projects") if p != scope]
    presence["items"] = [i for i in _list(presence, "items") if not (isinstance(i, dict) and i.get("scope") == scope)]


def _own(path, session_id, cwd, now):
    presence = _read(path) or {"id": session_id, "started": now.isoformat(), "cwd": str(cwd), "projects": [],
                               "items": []}
    presence["seen"] = now.isoformat()
    return presence


def claim(session_id, scope, phase=None, take_over=False, cwd=".", now=None, workspace=None, wait=None, limits=None):
    """Claim a project or item under the lock, refreshing this session's `seen` whatever the outcome. Returns
    (0, holders taken over), (3, fresh holders) or (4, stale holders); take_over moves the claim from stale holders,
    never recreating a holder's removed file."""
    if not SCOPE.match(scope):
        raise ValueError(f"bad scope {scope!r}")
    now, limits = _utc(now), limits or thresholds()
    path = _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        holders = [s for s in read(workspace, now, limits) if s["id"] != session_id and _holds(s, scope)]
        fresh = [h for h in holders if not h["stale"]]
        code = 3 if fresh else 4 if holders and not take_over else 0
        presence = _own(path, session_id, cwd, now)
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
    return code, fresh or holders


def release(session_id, scope, cwd=".", now=None, workspace=None, wait=None):
    """Drop a scope from this session's claims under the lock; a scope it doesn't hold is a no-op."""
    now, path = _utc(now), _path(workspace, session_id, ".json")
    with reserve_id.workspace_lock(path.parent.parent, wait):
        presence = _own(path, session_id, cwd, now)
        _drop(presence, scope)
        _write(path, presence)


def named(session_id, workspace=None):
    return bool((_read(_path(workspace, session_id, ".beat")) or {}).get("name"))


def read(workspace=None, now=None, limits=None):
    """Every readable presence, by start time, with `seen` its freshness, `name` the beat's name or else the id, and
    `stale` past the claim TTL."""
    now, limits, folder = _utc(now), limits or thresholds(), _folder(workspace)
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        presence, b = _read(path), _read(path.with_suffix(".beat"))
        if not presence or presence.get("id") != path.stem:
            continue
        fresh = freshness(presence, b)
        out.append({**presence, "seen": fresh.isoformat() if fresh else None,
                    "name": (b or {}).get("name") or presence["id"], "stale": stale(fresh, now, limits["ttl"])})
    return sorted(out, key=lambda s: str(s.get("started")))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=("start", "end", "claim", "release"))
    p.add_argument("scope", nargs="?")
    p.add_argument("--phase")
    p.add_argument("--take-over", action="store_true")
    p.add_argument("--session")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args(argv)
    sid = session_id(arg=a.session)
    if not sid or not SESSION_ID.match(sid):
        sys.stderr.write(f"sessions: bad or missing session id {sid!r}\n")
        return 2
    if (a.command in ("claim", "release")) != bool(a.scope) or (a.scope and not SCOPE.match(a.scope)):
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
                print(f"/rename {a.scope.replace('/', '-')} <context>")
        return code
    try:
        if a.command == "release":
            release(sid, a.scope, os.getcwd(), workspace=workspace)
        elif a.command == "start":
            start(sid, os.getcwd(), workspace=workspace, wait=thresholds()["wait"])
        else:
            end(sid, workspace=workspace)
    except TimeoutError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
