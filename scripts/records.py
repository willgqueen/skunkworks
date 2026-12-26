"""Shared tracking records: dated notes sessions leave each other, one JSON line each.

The record kinds live in docs/workspace.md#record-kinds.

Usage:
    python3 -I scripts/records.py append --scope S --kind K --text T [--affects A ...] [--until DATE] [--attrs JSON]
            [--lock-wait SECONDS]
        prints the record's at; a failed compaction after the write is reported on stderr and still exits 0;
        the workspace lock still busy after --lock-wait seconds exits 1, writing nothing
    python3 -I scripts/records.py read [--prefix P]
        prints one JSON line per record
    python3 -I scripts/records.py compact
        removes expired records; append also does this
    python3 -I scripts/records.py lint
        checks the registry, and each records.jsonl under tests/fixtures against the kinds.md beside it,
        else the registry; exit 1 on problems
Every command takes [--workspace PATH] [--registry PATH]. The registry defaults to docs/workspace.md in the
repo holding the workspace, else this checkout's. Errors exit 1; usage errors exit 2.
"""
import argparse
import datetime
import json
import math
import os
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import reserve_id  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs/workspace.md"
RECORDS = "records.jsonl"
MARK = "records.at"
MICRO = datetime.timedelta(microseconds=1)
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
HEADER = "| Kind | Scope level | Required fields | Retention (days) | Pick-up point |"
LEVELS = ("session", "action")
FIELDS = ("at", "scope", "kind", "text", "affects", "until", "attrs")
REQUIRABLE = FIELDS[1:]


def _table(path):
    """The Record kinds table's lines, header first, or None without the section."""
    text = pathlib.Path(path or REGISTRY).read_text()
    m = re.search(r"^## Record kinds\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return [r.strip() for r in m.group(1).splitlines() if r.startswith("|")] if m else None


def _cells(row):
    return [c.strip() for c in row.strip("|").split("|")]


def _entry(cells):
    kind, level, required, retention, pickup = cells
    return kind.strip("`"), {"level": level.strip("`"),
                             "required": [f.strip(" `") for f in required.split(",") if f.strip(" `")],
                             "retention": retention, "pickup": pickup}


def _days(retention):
    """A retention cell as a positive, finite number of days, or None."""
    try:
        days = float(retention)
    except ValueError:
        return None
    return days if math.isfinite(days) and days > 0 else None


def _registry(workspace, registry):
    """The workspace's own repo registry, so a worktree's older kinds can't expire live records."""
    if registry:
        return registry
    beside = pathlib.Path(workspace).resolve().parent / "docs/workspace.md"
    return beside if beside.is_file() else REGISTRY


def kinds(path=None):
    """{kind: {"level", "required", "retention", "pickup"}} from the Record kinds table; values unchecked."""
    return dict(_entry(_cells(row)) for row in (_table(path) or [])[2:])


def _path(value):
    return isinstance(value, str) and all(value.split("/"))


def _date(value):
    if not (isinstance(value, str) and DATE.fullmatch(value)):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


TYPES = {
    "scope": (_path, "a non-empty /-separated path"),
    "text": (lambda v: isinstance(v, str) and v != "", "a non-empty string"),
    "affects": (lambda v: isinstance(v, list) and all(map(_path, v)), "a list of scope paths"),
    "until": (lambda v: v is None or _date(v), "an ISO date or null"),
    "attrs": (lambda v: isinstance(v, dict), "an object"),
}


def validate(record, kinds):
    """The first problem with a caller's record as an error string, or None."""
    if "at" in record:
        return "at: set by the helper, not the caller"
    kind = record.get("kind")
    if not isinstance(kind, str) or kind not in kinds:
        return f"kind: not registered: {kind!r}"
    for field in kinds[kind]["required"]:
        if record.get(field) in (None, "", [], {}):
            return f"{kind}: required field empty: {field}"
    for field, (ok, expected) in TYPES.items():
        if not ok(record.get(field)):
            return f"{field}: must be {expected}"
    return None


def _at(value):
    try:
        at = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else None


def _utc(now):
    return (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)


def _lines(data):
    """Newline-terminated lines only: a last line without one may be mid-write."""
    out = []
    for line in data.split("\n")[:-1]:
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _after(at):
    try:
        return at + MICRO
    except OverflowError:
        return None


def _prepare(workspace, *, scope, kind, text, affects=(), until=None, attrs=None, registry=None, now=None):
    record = {"scope": scope, "kind": kind, "text": text,
              "affects": list(affects) if isinstance(affects, tuple) else affects,
              "until": until, "attrs": {} if attrs is None else attrs}
    workspace = pathlib.Path(workspace)
    known = kinds(_registry(workspace, registry))
    error = validate(record, known)
    if error:
        raise ValueError(error)
    if not workspace.is_dir():
        raise ValueError(f"no workspace: {workspace}")
    return workspace, record, known, _utc(now)


def _write_locked(workspace, record, known, now):
    path, mark = workspace / RECORDS, workspace / MARK
    data = path.read_bytes() if path.exists() else b""
    earlier = [_at(r.get("at")) for r in _lines(data.decode(errors="replace"))]
    if mark.exists():
        earlier.append(_at(mark.read_text().strip()))
    later = [_after(t) for t in earlier if t]
    at = max([now] + [t for t in later if t]).isoformat(timespec="microseconds")
    mark.write_text(at + "\n")
    line = json.dumps({"at": at, **record}, ensure_ascii=False) + "\n"
    with open(path, "ab") as f:
        f.write((b"\n" if data and not data.endswith(b"\n") else b"") + line.encode())
    try:
        _compact_locked(workspace, known, now)
    except OSError as err:
        sys.stderr.write(f"records: appended, but compaction failed: {err}\n")
    return at


def append_locked(workspace, **fields):
    """append without taking the lock; the caller holds the workspace lock."""
    return _write_locked(*_prepare(workspace, **fields))


def append(workspace, *, lock_wait=None, **fields):
    """Append one record and return its at, strictly later than every earlier record's.
    Fields are scope, kind, text, affects, until, attrs, registry and now. lock_wait=None blocks on the
    workspace lock; a number of seconds raises TimeoutError once passed, writing nothing.
    Once the record is written, a failed compaction is reported on stderr rather than raised."""
    prepared = _prepare(workspace, **fields)
    with reserve_id.workspace_lock(prepared[0], wait=lock_wait):
        return _write_locked(*prepared)


def _valid(rec, known):
    return _at(rec.get("at")) is not None and not validate({k: v for k, v in rec.items() if k != "at"}, known)


def _expired(rec, known, now):
    """Past its kind's retention from at, or past the end of its until's UTC day."""
    if rec.get("until") and now.date() > datetime.date.fromisoformat(rec["until"]):
        return True
    days = _days(known[rec["kind"]]["retention"])
    if days is None:  # a bad retention is the registry lint's to report; keep the data meanwhile
        return False
    try:
        return now - _at(rec["at"]) > datetime.timedelta(days=days)
    except OverflowError:
        return False


def _droppable(line, known, now):
    try:
        rec = json.loads(line)
    except (ValueError, RecursionError):
        return False
    return isinstance(rec, dict) and _valid(rec, known) and _expired(rec, known, now)


def _compact_locked(workspace, known, now):
    """Remove expired records, keeping every other line byte for byte; the caller holds the lock."""
    path = workspace / RECORDS
    if not path.exists():
        return 0
    *lines, tail = path.read_bytes().split(b"\n")
    kept = [line for line in lines if not _droppable(line, known, now)]
    if len(kept) == len(lines):
        return 0
    tmp = tempfile.NamedTemporaryFile(dir=workspace, prefix=".records.", delete=False)
    try:
        with tmp:
            tmp.write(b"".join(line + b"\n" for line in kept) + tail)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise
    return len(lines) - len(kept)


def compact(workspace, registry=None, now=None):
    """Remove expired records under the workspace lock; returns how many."""
    workspace = pathlib.Path(workspace)
    if not workspace.is_dir():
        raise ValueError(f"no workspace: {workspace}")
    known = kinds(_registry(workspace, registry))
    with reserve_id.workspace_lock(workspace):
        return _compact_locked(workspace, known, _utc(now))


def read(workspace, prefix="", registry=None, now=None):
    """Live records whose scope is prefix or under it (all for ""), in append order."""
    path = pathlib.Path(workspace) / RECORDS
    if not path.is_file():
        return []
    known, now, prefix = kinds(_registry(workspace, registry)), _utc(now), prefix.rstrip("/")
    return [r for r in _lines(path.read_text(errors="replace"))
            if _valid(r, known) and not _expired(r, known, now) and _under(r["scope"], prefix)]


def _under(scope, prefix):
    return prefix == "" or scope == prefix or scope.startswith(prefix + "/")


def _rel(path):
    try:
        return path.resolve().relative_to(ROOT)
    except ValueError:
        return path


def _lint_registry(path):
    rows = _table(path)
    if rows is None:
        return [f"{_rel(path)}: no ## Record kinds section"]
    if rows[:1] != [HEADER] or not re.fullmatch(r"\|( *:?-+:? *\|){5}", rows[1] if len(rows) > 1 else ""):
        return [f"{_rel(path)}: Record kinds table must start with {HEADER} and a separator row"]
    problems, seen = [], set()
    for row in rows[2:]:
        cells = _cells(row)
        if len(cells) != 5:
            problems.append(f"{_rel(path)}: row must have 5 cells: {row}")
            continue
        kind, entry = _entry(cells)
        where = f"{_rel(path)}: kind {kind!r}: "
        problems += [where + p for p, bad in (
            ("empty name", not kind),
            ("listed twice", kind in seen),
            (f"scope level must be one of {', '.join(LEVELS)}", entry["level"] not in LEVELS),
            (f"required fields must be from {', '.join(REQUIRABLE)}", not set(entry["required"]) <= set(REQUIRABLE)),
            ("retention must be a positive number of days", _days(entry["retention"]) is None),
            ("empty pick-up point", not entry["pickup"])) if bad]
        seen.add(kind)
    return problems


def _lint_records(path, known):
    text = path.read_text()
    problems = [] if text.endswith("\n") or not text else [f"{_rel(path)}: no newline at the end"]
    for n, line in enumerate(text.splitlines(), 1):
        where = f"{_rel(path)}:{n}: "
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            problems.append(where + "not JSON")
            continue
        if not isinstance(rec, dict) or set(rec) != set(FIELDS):
            problems.append(where + f"fields must be exactly {', '.join(FIELDS)}")
            continue
        at = _at(rec["at"])
        if at is None or rec["at"] != at.isoformat(timespec="microseconds"):
            problems.append(where + "at: must be an ISO timestamp with microseconds and a UTC offset")
        error = validate({k: v for k, v in rec.items() if k != "at"}, known)
        if error:
            problems.append(where + error)
    return problems


def lint(registry=None, records=None):
    """Problems in the registry, and in each records file against the kinds.md beside it, else the registry."""
    registry = pathlib.Path(registry or REGISTRY)
    records = sorted((ROOT / "tests/fixtures").rglob(RECORDS)) if records is None else records
    pairs = [(p, p.parent / "kinds.md" if (p.parent / "kinds.md").exists() else registry) for p in records]
    found = {reg: _lint_registry(reg) for reg in dict.fromkeys([registry] + [reg for _, reg in pairs])}
    problems = [p for ps in found.values() for p in ps]
    for path, reg in pairs:
        if found[reg]:
            problems.append(f"{_rel(path)}: not checked: {_rel(reg)} has problems")
        else:
            problems += _lint_records(path, kinds(reg))
    return problems


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    common.add_argument("--registry", type=pathlib.Path)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("append", parents=[common])
    a.add_argument("--scope", required=True)
    a.add_argument("--kind", required=True)
    a.add_argument("--text", required=True)
    a.add_argument("--affects", nargs="+", default=[])
    a.add_argument("--until")
    a.add_argument("--attrs", type=json.loads)
    a.add_argument("--lock-wait", type=float)
    r = sub.add_parser("read", parents=[common])
    r.add_argument("--prefix", default="")
    sub.add_parser("compact", parents=[common])
    sub.add_parser("lint", parents=[common])
    args = p.parse_args(argv)
    if args.command == "lint":
        problems = lint(args.registry)
        for line in problems:
            print(line)
        print(f"records lint: {len(problems)} problems")
        return 1 if problems else 0
    workspace = args.workspace or board.find_workspace()
    try:
        if args.command == "append":
            print(append(workspace, scope=args.scope, kind=args.kind, text=args.text, affects=args.affects,
                         until=args.until, attrs=args.attrs, registry=args.registry, lock_wait=args.lock_wait))
        elif args.command == "compact":
            compact(workspace, args.registry)
        else:
            for rec in read(workspace, args.prefix, registry=args.registry):
                print(json.dumps(rec, ensure_ascii=False))
    except (ValueError, OSError) as err:
        sys.stderr.write(f"records: {err}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
