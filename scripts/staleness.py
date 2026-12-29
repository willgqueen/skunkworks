"""What the board flags as stale or due: calibration (docs/criteria.md#calibration), and old deferrals, memory and
project.md files, inbox triage and backlog consolidation (docs/criteria.md#context)."""
import datetime
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common  # noqa: E402
from common import ids, is_done_line, item_paths, item_ref, pad, parse_item, threshold  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
STALE_DAYS = r"no log line in the last (\d+) days"
AGED_DEFERRAL_DAYS = r"`check deferred to` line more than \*\*(\d+)\*\* days old"


def calibration_due(workspace, criteria_path, today=None, problems=None):
    """docs/criteria.md#calibration. Reads its thresholds from criteria.md; unreadable ones are appended to `problems`."""
    problems = problems if problems is not None else []
    text = criteria_path.read_text() if criteria_path.exists() else ""
    rows = re.findall(r"^\| (\d{4}-\d{2}-\d{2}) \| ([^|]*)", text, re.M)
    dates = [d for d, change in rows if "size budget" not in change]
    done_at, days_at, fired_at = limits = common.read_thresholds(criteria_path, (
        ("done count", r"after (\d+) items have reached `done`"), ("days", r"at least (\d+) days have passed"),
        ("re-size trigger", r"trigger has fired (\d+) times")), "calibration")
    if None in limits:
        problems.append("can't read the calibration thresholds in docs/criteria.md#calibration")
        return []
    since = max(dates) if dates else "0000-00-00"
    today = today or datetime.date.today()
    try:
        days_ok = not dates or (today - datetime.date.fromisoformat(since)).days >= days_at
    except ValueError:
        problems.append(f"bad calibration date '{since}' in docs/criteria.md#calibration")
        return []
    done, triggers = 0, {}
    for path in item_paths(workspace):
        try:
            _, log = parse_item(path)
        except ValueError:
            continue
        done += any(is_done_line(e) for d, e in log if d >= since)
        for d, e in log:
            m = re.match(r"re-sized \S+: (.*)", e)
            if m and d >= since:
                triggers[m.group(1)] = triggers.get(m.group(1), 0) + 1
    reasons = []
    if done >= done_at and days_ok:
        reasons.append(f"{done} items done since {since}")
    reasons += [f"re-size trigger '{t}' logged {n} times" for t, n in triggers.items() if n >= fired_at]
    return reasons


def stale_days(criteria_path):
    """docs/criteria.md#context: the stale-item threshold."""
    return threshold(criteria_path, STALE_DAYS)


def aged_deferral_days(criteria_path):
    """docs/criteria.md#context: the aged-deferral threshold."""
    return threshold(criteria_path, AGED_DEFERRAL_DAYS)


def aged_deferrals(workspace, today=None, criteria_path=ROOT / "docs/criteria.md", problems=None):
    """(<project>/<id>, count, oldest date) of the `check deferred to <its id>` lines past the aged-deferral threshold
    (docs/criteria.md#context) in each open item's own log. Appends an unreadable threshold or a bad date not already
    in `problems`."""
    [days] = common.read_thresholds(criteria_path, [("aged-deferral", AGED_DEFERRAL_DAYS)], "context", problems)
    if days is None:
        return []
    today = today or datetime.date.today()
    found = []
    for path in sorted(item_paths(workspace, archived=False)):
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        item_id = pad(meta["id"])
        dates = [d for d, e in log if (m := re.match(r"check deferred to (\d+)\b", e)) and pad(m.group(1)) == item_id]
        if meta["status"] in ("done", "dropped") or not dates:
            continue
        aged = []
        for d in dates:
            try:
                if (today - datetime.date.fromisoformat(d)).days > days:
                    aged.append(d)
            except ValueError:
                bad = f"{path.relative_to(workspace)}: bad date {d!r}"
                if problems is not None and bad not in problems:
                    problems.append(bad)
        if aged:
            found.append((f"{item_ref(path)[0]}/{item_id}", len(aged), min(aged)))
    return found


def memory_dir(root, config=None):
    """Claude Code's memory folder for root's main checkout, so a worktree reads the same one."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-common-dir"], capture_output=True, text=True,
                             check=True).stdout.strip()
        main = (pathlib.Path(root) / out).resolve().parent
    except (OSError, subprocess.CalledProcessError):
        main = root
    config = config or pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")
    return config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(main)) / "memory"


def memory_meta(text):
    """The `metadata:` block of a memory file's frontmatter."""
    meta, parent = {}, None
    for key, value in common.fields(common.frontmatter(text, r"(?:\n|\Z)")[0] or ""):
        if key[:1] in (" ", "\t"):
            if parent == "metadata":
                meta[key.strip()] = value.strip("\"'")
        else:
            parent = key.strip()
    return meta


def stale_memory(folder, today=None, criteria_path=ROOT / "docs/criteria.md", problems=None):
    """(file, missing) for `project` memory files past the stale-memory threshold (docs/criteria.md#context), then
    MEMORY.md index entries whose file is missing. Appends an unreadable threshold or file to `problems`."""
    [days] = common.read_thresholds(criteria_path, [
        ("stale-memory", r"memory file last modified more than \*\*(\d+)\*\* days ago")], "context", problems)
    if not folder.is_dir():
        return []
    today = today or datetime.date.today()
    found, index = [], ""
    for path in sorted(folder.glob("*.md")):
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError) as err:
            if problems is not None:
                problems.append(f"memory/{path.name}: {err}")
            continue
        if path.name == "MEMORY.md":
            index = text
            continue
        meta = memory_meta(text)
        if days is None or meta.get("type") != "project":
            continue
        try:
            date = datetime.date.fromisoformat(meta.get("modified", "")[:10])
        except ValueError:
            date = datetime.date.fromtimestamp(path.stat().st_mtime)
        if (today - date).days > days:
            found.append((path.name, False))
    links = re.findall(r"^\s*- \[[^\]]*\]\(([^)]+\.md)\)", index, re.M)
    return found + [(name, True) for name in links if not (folder / name).exists()]


def stale_projects(workspace, today=None, criteria_path=ROOT / "docs/criteria.md", problems=None):
    """(project, refreshed date | None | "missing") for each project.md past the threshold, undated or missing.
    Projects whose Repos section is just "none yet" are skipped. Appends unreadable files and an unreadable
    threshold to `problems`."""
    [days] = common.read_thresholds(criteria_path, [
        ("stale project.md", r"last refreshed more than (\d+) days ago")], "context", problems)
    today = today or datetime.date.today()
    found = []
    for folder in common.project_dirs(workspace) if days is not None else []:
        path = folder / "project.md"
        if not path.exists():
            found.append((folder.name, "missing"))
            continue
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError) as err:
            if problems is not None:
                problems.append(f"{path.relative_to(workspace)}: {err}")
            continue
        if common.strip_comments(common.section(text, "Repos") or "").strip().casefold() == "none yet":
            continue
        m = re.search(r"^_Last refreshed: (\d{4}-\d{2}-\d{2})_", text, re.M)
        try:
            age = (today - datetime.date.fromisoformat(m.group(1))).days if m else None
        except ValueError:
            age = None
        if age is None:
            found.append((folder.name, None))
        elif age > days:
            found.append((folder.name, m.group(1)))
    return found


def inbox_flags(entries, criteria_path=ROOT / "docs/criteria.md", today=None, problems=None):
    """Reasons the inbox needs triage (docs/criteria.md#context). Recently kept entries count toward neither.
    A malformed or future on: or kept: date counts as undated and is appended to `problems`, as is an unreadable
    threshold."""
    problems = problems if problems is not None else []
    today = today or datetime.date.today()
    limits = dict(zip(("count", "age", "keep"), common.read_thresholds(criteria_path, (
        ("inbox count", r"at least \*\*(\d+)\*\* entries"),
        ("inbox age", r"`on:` date older than \*\*(\d+)\*\* days"),
        ("keep", r"kept within the last \*\*(\d+)\*\* days")), "context", problems)))
    open_entries, dates = 0, []
    for entry in entries:
        found = {}
        for key, value in re.findall(r"(?<!\S)(on|kept):(\S+)", entry[2:]):
            try:
                date = datetime.date.fromisoformat(value)
            except ValueError:
                problems.append(f"inbox.md: bad {key}: date {value!r}")
                continue
            if date > today:
                problems.append(f"inbox.md: bad {key}: date {value!r} (in the future)")
            else:
                found.setdefault(key, date)
        kept = found.get("kept")
        if kept and limits["keep"] is not None and (today - kept).days <= limits["keep"]:
            continue
        open_entries += 1
        if "on" in found:
            dates.append(found["on"])
    reasons = []
    if limits["count"] is not None and open_entries >= limits["count"]:
        reasons.append(f"{open_entries} entries")
    if limits["age"] is not None and dates and (today - min(dates)).days > limits["age"]:
        reasons.append(f"oldest entry dated {min(dates)} ({(today - min(dates)).days} days)")
    return reasons


def consolidation_due(workspace, criteria_path=ROOT / "docs/criteria.md", today=None, problems=None, calibration=()):
    """{project: reasons} for projects whose backlog needs a tidy pass (docs/criteria.md#context). The last tidy is
    the newest item titled `Tidy <date>`, by its `created` date. Empty while calibration is due. Unreadable
    thresholds and tidy dates are appended to `problems`."""
    problems = problems if problems is not None else []
    if calibration:
        return {}
    today = today or datetime.date.today()
    limits = dict(zip(("count", "floor", "interval"), common.read_thresholds(criteria_path, (
        ("consolidation count", r"open top-level items[^.]*? reach \*\*(\d+)\*\*"),
        ("consolidation floor", r"and the last tidy was at least \*\*(\d+)\*\* days ago"),
        ("consolidation interval", r"or the last tidy was at least \*\*(\d+)\*\* days ago")), "context", problems)))
    last, counts = None, {}
    for path in item_paths(workspace):
        try:
            meta, _ = parse_item(path)
        except ValueError:
            continue
        if re.fullmatch(r"Tidy \d{4}-\d{2}-\d{2}", meta["title"]):
            try:
                created = datetime.date.fromisoformat(meta.get("created", ""))
            except ValueError:
                problems.append(f"{path.relative_to(workspace)}: bad created date {meta.get('created', '')!r}")
                continue
            last = max(last or created, created)
        elif not common.archived(path) and meta["status"] == "proposed" and not ids(meta.get("parent")):
            project, _ = item_ref(path)
            counts[project] = counts.get(project, 0) + 1
    age = (today - last).days if last else None
    found = {}
    for project, count in sorted(counts.items()):
        reasons = []
        if limits["count"] is not None and limits["floor"] is not None and count >= limits["count"] \
                and (age is None or age >= limits["floor"]):
            reasons.append(f"{count} open items")
        if limits["interval"] is not None and age is not None and age >= limits["interval"]:
            reasons.append(f"last tidy {last} ({age} days ago)")
        if reasons:
            found[project] = reasons
    return found
