"""Shared tracking records: dated notes sessions leave each other, one JSON line each.

The record kinds live in docs/workspace.md#record-kinds.
"""
import datetime
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs/workspace.md"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def kinds(path=None):
    """{kind: {"level", "required", "retention", "pickup"}} from the Record kinds table; values unchecked."""
    text = pathlib.Path(path or REGISTRY).read_text()
    m = re.search(r"^## Record kinds\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    rows = [r for r in (m.group(1) if m else "").splitlines() if r.startswith("|")][2:]
    out = {}
    for row in rows:
        kind, level, required, retention, pickup = (c.strip() for c in row.strip().strip("|").split("|"))
        out[kind.strip("`")] = {"level": level.strip("`"),
                                "required": [f.strip(" `") for f in required.split(",") if f.strip(" `")],
                                "retention": retention, "pickup": pickup}
    return out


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
