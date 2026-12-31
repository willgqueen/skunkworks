"""Grants, each project's effective policy, and the grant run's limits, next start and stop condition
(docs/criteria.md#operating-modes)."""
import datetime
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common  # noqa: E402
from common import pad, threshold  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUN_EVENTS = ("advanced", "closed", "parked", "started", "blocked", "failed")
RUN_LOG_LINE = re.compile(rf"^- (\d{{4}}-\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}): (\S+) ({'|'.join(RUN_EVENTS)})$")
OWNER_LINE = re.compile(r"^(\S+)(?: \((.+)\))?$")
MODES = {"supervised": ("manual", "manual"), "autonomous": ("auto", "auto")}
RUN_LIMITS = ((r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(K\)", 3), (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(N\)", 15),
              (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(T\)", 12))
RUN_CAPS = ((r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(park breaker\)", 3),
            (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(starts cap\)", 5))
RUN_NAMES = ("K", "N", "T", "park breaker", "starts cap")


class NoRun(Exception):
    pass


class SeveralRuns(ValueError):
    def __init__(self, runs):
        super().__init__("several active runs: " + ", ".join(f"{g['id']} ({', '.join(g['projects'])})" for g in runs)
                         + "; name a project or run id with --run")


def lines(text, name):
    """The non-blank lines of a `## <name>` section, comments removed, or None if there's no such section."""
    body = common.section(common.strip_comments(text), name)
    return None if body is None else [line.strip() for line in body.splitlines() if line.strip()]


def grants(workspace, include_ended=False):
    """Active grants (no `ended:` line) in workspace/grants/, newest start first. `log` holds the run log's
    (date time, <project>/<id>, event) entries, `unparsed` the (line number, line) of its other lines, `owner` the
    *Owner* {id, name (None without one)} or None. With include_ended, ended grants too, and every grant has `ended`
    and `reason` (None while active)."""
    found = []
    for path in sorted((workspace / "grants").glob("*.md")):
        try:
            text = common.strip_comments(path.read_text())
        except (UnicodeDecodeError, OSError):
            continue
        ended = re.search(r"^ended:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})?:?\s*(.*)$", text, re.M)
        if ended and not include_ended:
            continue
        projects = [line[2:].strip().strip("`") for line in lines(text, "Projects") or [] if line.startswith("- ")]
        waives = (lines(text, "Waives gates") or [""])[0].casefold() == "yes"
        run_log = lines(text, "Run log") or []
        log = [m.groups() for line in run_log if (m := RUN_LOG_LINE.match(line))]
        unparsed = [(n, line) for n, line in enumerate(run_log, 1) if not RUN_LOG_LINE.match(line)]
        owner = OWNER_LINE.match((lines(text, "Owner") or [""])[0])
        found.append({"id": path.stem, "start": (lines(text, "Start") or [""])[0], "projects": projects,
                      "words": " ".join(lines(text, "Words") or []), "waives": waives, "log": log,
                      "unparsed": unparsed, "owner": owner and {"id": owner[1], "name": owner[2]}})
        if include_ended:
            found[-1].update(ended=ended and (ended.group(1) or "?"), reason=ended and ended.group(2).strip())
    return sorted(found, key=lambda g: g["start"], reverse=True)


def warn_unparsed(grant):
    for n, line in grant["unparsed"]:
        print(f"warning: {grant['id']} run log line {n} not counted: {line}", file=sys.stderr)


def grant_age(grant, now):
    try:
        return now - datetime.datetime.strptime(grant["start"], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def lapse(grant, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """Why the grant no longer applies (docs/criteria.md#operating-modes): an unreadable or future start, or its T
    limit passed; else None."""
    age = grant_age(grant, now or datetime.datetime.now())
    t = run_limits(criteria_path)[2]
    if age is None:
        return f"unreadable grant start {grant['start']!r}"
    if age < datetime.timedelta(0):
        return "grant start in the future"
    if age >= datetime.timedelta(hours=t):
        return f"{t} h since the grant started"
    return None


def lapsed(grant, now=None, criteria_path=ROOT / "docs/criteria.md"):
    return lapse(grant, now, criteria_path) is not None


def holding(active, project, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """The run that applies to the project (docs/criteria.md#operating-modes): the newest of active holding it that
    hasn't lapsed, else the newest lapsed one, else None."""
    held = [g for g in active if project in g["projects"]]
    return next((g for g in held if not lapsed(g, now, criteria_path)), held[0] if held else None)


def effective(workspace, grant, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """The grant's projects, less those another active run applies to."""
    active = grants(workspace) if workspace else []
    held = {p: holding(active, p, now, criteria_path) for p in grant["projects"]}
    return [p for p, run in held.items() if run is None or run["id"] == grant["id"]]


def in_charge(workspace, grant, now=None):
    """The grant's owner's session (scripts/sessions.py) while it's fresh, else None."""
    import sessions  # here, not at the top: sessions imports board, which imports runs
    owner = grant["owner"]
    return owner and next((s for s in sessions.read(workspace, now) if s["id"] == owner["id"] and not s["stale"]), None)


def slot_rows(workspace, strict=False):
    """The slot record's rows by session id (scripts/slots.py); from an unreadable record none, or with strict a
    ValueError."""
    import slots  # here, not at the top: slots imports board, which imports runs
    try:
        rows = slots.load(workspace)["rows"]
    except ValueError:
        if strict:
            raise
        return {}
    return {sid: r for sid, r in rows.items() if isinstance(r, dict)}


def find_run(workspace, sid=None, named=None, rows=False, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """The run a command of session sid acts on, as grants(include_ended=True) gives it. With named, the active (for
    rows, the slot commands, also ended) run of that id, else the active one holding that project. Without, the first
    of: sid's active run (its slot's or one it owns); of the ended runs it owned or has a slot row of, the one that
    ended last (an unreadable time last, then the newest start); the only active run. The ended one is returned only
    for rows; otherwise its slot has no active run, and its former owner goes on to the last.
    Raises NoRun, or SeveralRuns naming them."""
    found = grants(workspace, include_ended=True)
    active = [g for g in found if not g["ended"]]
    if named is not None:
        run = next((g for g in (found if rows else active) if g["id"] == named), None) or \
            holding(active, named, now, criteria_path)
        if not run:
            raise NoRun(f"no active run for {named!r}")
        return run
    slot = slot_rows(workspace).get(sid, {}).get("grant") if sid else None
    mine = [g for g in found if sid and (g["id"] == slot or g["owner"] and g["owner"]["id"] == sid)]
    left = [g for g in mine if not g["ended"]]
    if mine and not left:
        last = max(mine, key=lambda g: (g["ended"] != "?", g["ended"]))
        if rows:
            return last
        if last["id"] == slot:
            raise NoRun("no active run")
    left = left or active
    if not left:
        raise NoRun("no active run")
    if len(left) > 1:
        raise SeveralRuns(left)
    return left[0]


def project_policy(workspace, project, problems=None, active=None, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """The effective {mode, gate, merge, standing, autonomy_allowed, grant, waives} from project.md and the
    run that applies to the project (holding), unless it has lapsed (docs/criteria.md#operating-modes).
    Appends an invalid mode, or autonomous without autonomy allowed, to `problems`."""
    path = common.project_dir(workspace, project) / "project.md"
    try:
        text = path.read_text()
    except (UnicodeDecodeError, OSError):
        text = ""
    mode_lines = lines(text, "Mode") or []
    allowed = any(re.fullmatch(r"autonomy allowed:\s*yes", line, re.I) for line in mode_lines)
    values = [line for line in mode_lines if not re.match(r"autonomy allowed:", line, re.I)]
    mode = values[0].casefold() if values else None
    where = f"projects/{project}/project.md"
    if mode == "autonomous" and not allowed:
        if problems is not None:
            problems.append(f"{where}: mode autonomous without `Autonomy allowed: yes`; counts as supervised")
        mode = "supervised"
    if mode in MODES:
        gate, merge = MODES[mode]
    else:
        if values and problems is not None:
            problems.append(f"{where}: invalid mode {values[0]!r} (supervised or autonomous)")
        old = [lines(text, name) for name in ("Gate policy", "Merge policy")]
        gate, merge = ("auto" if s and s[0].casefold() == "auto" else "manual" for s in old)
        mode = "custom" if any(s is not None for s in old) else "supervised"
    run = holding(grants(workspace) if active is None else active, project, now, criteria_path)
    applies = allowed and run and not lapsed(run, now, criteria_path)
    gate = "auto" if applies else gate
    return {"mode": mode, "gate": gate, "merge": merge, "standing": gate == "auto", "autonomy_allowed": allowed,
            "grant": run["id"] if applies else None, "waives": bool(applies and run["waives"])}


def policies(workspace, problems=None, active=None, now=None, criteria_path=ROOT / "docs/criteria.md"):
    active = grants(workspace) if active is None else active
    return {p.name: project_policy(workspace, p.name, problems, active, now, criteria_path)
            for p in common.project_dirs(workspace)}


def run_limits(criteria_path):
    """docs/criteria.md#operating-modes: K, N and T, else their defaults."""
    return [threshold(criteria_path, pattern) or default for pattern, default in RUN_LIMITS]


def run_caps(criteria_path):
    """docs/criteria.md#operating-modes: the park breaker and the starts cap, else their defaults."""
    return [threshold(criteria_path, pattern) or default for pattern, default in RUN_CAPS]


def unstated_limits(criteria_path):
    """(name, fallback) of each run limit the criteria leave out or state as 0."""
    return [(name, default) for name, (pattern, default) in zip(RUN_NAMES, RUN_LIMITS + RUN_CAPS)
            if not threshold(criteria_path, pattern)]


def unclaimed(workspace, items, me=None, now=None, own=()):
    """Items less the active and proposed ones another fresh session claims (scripts/sessions.py), but for those in
    own; all with no me."""
    if not me:
        return items
    import sessions  # here, not at the top: sessions imports board, which imports runs
    taken = sessions.claimed_elsewhere(workspace, me, now) - set(own)
    return [i for i in items
            if i["status"] not in ("active", "proposed") or f"{i['project']}/{pad(i['id'])}" not in taken]


def unreserved(workspace, items):
    """Items less the proposed ones a slot of any run or a reserved place has (scripts/slots.py); all from an
    unreadable record."""
    import slots  # here, not at the top: slots imports board, which imports runs
    try:
        record = slots.load(workspace)
        slots.prune(workspace, record)  # in memory only, so an ended run's places don't count
        held = slots.taken(record)
    except (ValueError, KeyError, TypeError):
        return items
    return [i for i in items if i["status"] != "proposed" or slots.ref(i) not in held]


def slot_items(workspace, grant):
    """The items the grant's slots not replaced (scripts/slots.py) are assigned or hold; none from an unreadable
    record."""
    import sessions  # here, not at the top: sessions imports board, which imports runs
    mine = {sid: r for sid, r in slot_rows(workspace).items()
            if r.get("grant") == grant.get("id") and not r.get("replaced")}
    return {r.get("item") for r in mine.values()} | {
        i["scope"] for s in sessions.read(workspace) if s["id"] in mine for i in sessions._items(s)}


def startable(workspace, item):
    """Whether a grant run may start the `proposed` item: it waits on Claude, has no risk area, its dependencies are met
    and its project still allows autonomy."""
    return (item["status"] == "proposed" and item["waiting_on"] == "claude" and item.get("risk") == []
            and bool(item.get("deps_met"))
            and project_policy(workspace, item["project"], active=[])["autonomy_allowed"])


def backlog_next(workspace, grant, items, criteria_path=ROOT / "docs/criteria.md", me=None, now=None):
    """The `proposed` item the grant run starts next (docs/criteria.md#operating-modes), or None while an `active`
    item in its effective projects waits on Claude, the starts cap is reached, or none is startable. Items another
    fresh session claims are left out."""
    projects = effective(workspace, grant, now, criteria_path)
    mine = [i for i in unclaimed(workspace, items, me, now)
            if i["project"] in projects and i["waiting_on"] == "claude"]
    started = [e for _, _, e in grant["log"]].count("started")
    if any(i["status"] == "active" for i in mine) or started >= run_caps(criteria_path)[1]:
        return None
    return next((i for i in mine if startable(workspace, i)), None)


def run_stop(workspace, grant, items, now, criteria_path=ROOT / "docs/criteria.md", me=None):
    """The grant run's stop condition that fired (docs/criteria.md#operating-modes), or None. Items another fresh
    session claims don't wait on Claude, unless the grant's slots hold or are assigned them; those slots' items count
    also in a project another run applies to."""
    projects = effective(workspace, grant, now, criteria_path)
    shared = set(grant["projects"]) - set(projects)
    own = slot_items(workspace, grant) if me or shared else set()
    items = unclaimed(workspace, items, me, now, own)
    k, n, _ = run_limits(criteria_path)
    parks = run_caps(criteria_path)[0]
    if not any(i["status"] == "active" and i["waiting_on"] == "claude" and
               (i["project"] in projects or i["project"] in shared and f"{i['project']}/{pad(i['id'])}" in own)
               for i in items) and backlog_next(workspace, grant, items, criteria_path, now=now) is None:
        return "no active item waiting on Claude"
    progress = ("advanced", "closed", "blocked", "failed")
    events = [event for _, _, event in grant["log"]]
    results = [e for e in events if e in progress][-k:]
    if len(results) == k and all(e in ("blocked", "failed") for e in results):
        return f"{k} blocked or failed in a row"
    since = max([i + 1 for i, e in enumerate(events) if e in ("advanced", "closed")] or [0])
    if events[since:].count("parked") >= parks and not any(
            r.get("grant") == grant.get("id") and not r.get("replaced") and not r.get("ending")
            for r in slot_rows(workspace).values()):
        return f"{parks} parked since the last advanced or closed"
    if len({ref for _, ref, e in grant["log"] if e in progress}) >= n:
        return f"{n} items in the run"
    return lapse(grant, now, criteria_path)


def render_policy(policy):
    yes = lambda v: "yes" if v else "no"
    line = (f"mode: {policy['mode']} · gate: {policy['gate']} · merge: {policy['merge']} · "
            f"standing: {yes(policy['standing'])} · autonomy allowed: {yes(policy['autonomy_allowed'])}")
    return line + (f" · grant: {policy['grant']}" if policy["grant"] else "") + \
        (" · waives gates: yes" if policy["waives"] else "")
