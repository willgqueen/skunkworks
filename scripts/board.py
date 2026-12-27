"""Show the board: every open workspace item, its next action and who it waits on.

Implements the Next action table in docs/process.md#next-action, using only
item.md frontmatter and the log vocabulary (docs/workspace.md#log-vocabulary).
Change both together.

Usage:
    python3 -I scripts/board.py                      markdown board
    python3 -I scripts/board.py --json               the same, as JSON
    python3 -I scripts/board.py --item <project>/<id or slug>  one item, as JSON
    python3 -I scripts/board.py --waiting            the rows waiting on you, plus parse problems
    python3 -I scripts/board.py --policy <project>   the project's effective mode, gate and merge policy
    python3 -I scripts/board.py --run-stop           the stop condition that fired for the newest active grant, if any
    python3 -I scripts/board.py --next-start         the backlog item (<project>/<id>) the grant run starts next, if any
    python3 -I scripts/board.py --session <id>       with --run-stop or --next-start: this session's id, else
                                                     $CLAUDE_CODE_SESSION_ID; items another fresh session claims
                                                     don't wait on Claude, but for --run-stop those the grant's slots
                                                     (workspace/slots.json) hold or are assigned
    python3 -I scripts/board.py --pr <url>           the item (<project>/<id>) whose log opened that PR, if any
    python3 -I scripts/board.py --workspace <path>   use another workspace (tests)

Every mode but --item, --policy and --pr warns on stderr for each newest active grant's run log line it can't parse.
Memory is read from $CLAUDE_CONFIG_DIR, else ~/.claude.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOG_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.*)$")
PHASE_EVENT = re.compile(r"^(discover|define|develop|deliver) (drafted|revised|reopened|approved|auto-approved|waived)\b")
RUN_EVENTS = ("advanced", "closed", "parked", "started", "blocked", "failed")
RUN_LOG_LINE = re.compile(rf"^- (\d{{4}}-\d{{2}}-\d{{2}} \d{{2}}:\d{{2}}): (\S+) ({'|'.join(RUN_EVENTS)})$")
OWNER_LINE = re.compile(r"^(\S+)(?: \((.+)\))?$")
ORDER = {"blocked": 0, "you": 1, "active": 2, "proposed": 3}
MODES = {"supervised": ("manual", "manual"), "autonomous": ("auto", "auto")}
RUN_LIMITS = ((r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(K\)", 3), (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(N\)", 15),
              (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(T\)", 12))
RUN_CAPS = ((r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(park breaker\)", 3),
            (r"Run limits:.*?\*\*(\d+)\*\*[^*\n]*\(starts cap\)", 5))
RUN_NAMES = ("K", "N", "T", "park breaker", "starts cap")


def item_paths(workspace, archived=True):
    """Every item.md under projects/, then archive/ unless archived is False."""
    paths = list(workspace.glob("projects/*/items/*/item.md"))
    return paths + list(workspace.glob("archive/*/*/item.md")) if archived else paths


def phases_for(kind, size):
    """Phase path by size and kind (docs/process.md#sizing)."""
    if kind in ("investigation", "initiative"):
        return ["discover", "define", "deliver"]
    return {"S": ["deliver"], "M": ["define", "deliver"]}.get(size, ["discover", "define", "develop", "deliver"])


def parse_item(path):
    text = path.read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        raise ValueError("no frontmatter")
    meta = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            quoted = re.match(r'^"([^"]*)"', value)
            meta[key.strip()] = quoted.group(1) if quoted else re.split(r"\s#", value, 1)[0].strip()
    for key in ("id", "title", "kind", "status", "phase", "size"):
        if not meta.get(key):
            raise ValueError(f"missing {key}")
    log = []
    in_log = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_log = line.strip() == "## Log"
            continue
        m = LOG_LINE.match(line) if in_log else None
        if m:
            log.append((m.group(1), m.group(2)))
    return meta, log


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
        rest = [e for _, e in log if not e.startswith("handoff:")]
        if rest and rest[-1].startswith("waiting on you:"):
            return rest[-1][len("waiting on you: "):].strip() or "See the log", "you"
        if rest and rest[-1].startswith("answered:"):
            return f"Apply the answers (/{phase})", "claude"
    events = [m.group(2) for _, e in log if (m := PHASE_EVENT.match(e)) and m.group(1) == phase]
    # Approved per docs/criteria.md#phase-state: approved, auto-approved or waived, with no later reopened.
    # Deliver's authorization can never be waived, so a deliver waiver is ignored.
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
        # Auto-approvals, auto-decisions, standing authorization (docs/criteria.md#gate-policy) and grant waivers
        # (docs/criteria.md#operating-modes) are reviewed at the PR (local only, the merge report; docs/process.md#next-action).
        auto = any(re.match(r"\w+ auto-(?:approved|decided)\b|\w+ waived: grant:|deliver authorized: standing\b", e)
                   for _, e in log)
        where = "PR" if any(e.startswith("PR opened") for _, e in log) else "merge report"
        flag = f" · review auto-decisions in the {where}" if auto else ""
        if last.startswith("waiting on you:"):
            what = last[len("waiting on you: "):].strip() or "See the log"
            return what + (flag if "merge" in what.lower() else ""), "you"
        if last.startswith("waiting on items:"):
            return f"Wait for items {last[len('waiting on items: '):].strip()}", "items"
        if not any(e.startswith("deliver authorized") for e in deliver_lines):
            return "Run /deliver: plan, then one approval", "claude"
        if last.startswith("review: incomplete"):  # never counts as passed
            return "Finish the review (/review)", "claude"
        if last.startswith("review: failed"):
            return "Fix the findings (/deliver), or accept them", "you"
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


def is_done_line(line):
    """A log line that closes the item: `done`, `done (<note>)`, or `<note>; done`."""
    return bool(re.match(r"(?:[^:]*;\s*)?done\b", line))


def find_workspace(start=ROOT):
    """The live workspace: the nearest folder at or above start that holds workspace/projects,
    so scripts run from a deliver worktree still read the real one."""
    for folder in [start, *start.parents]:
        if (folder / "workspace/projects").is_dir():
            return folder / "workspace"
    return start / "workspace"


def calibration_due(workspace, criteria_path, today=None, problems=None):
    """docs/criteria.md#calibration. Reads its thresholds from criteria.md; unreadable ones are appended to `problems`."""
    problems = problems if problems is not None else []
    text = criteria_path.read_text() if criteria_path.exists() else ""
    rows = re.findall(r"^\| (\d{4}-\d{2}-\d{2}) \| ([^|]*)", text, re.M)
    dates = [d for d, change in rows if "size budget" not in change]
    done_at = re.search(r"after (\d+) items have reached `done`", text)
    days_at = re.search(r"at least (\d+) days have passed", text)
    fired_at = re.search(r"trigger has fired (\d+) times", text)
    if not (done_at and days_at and fired_at):
        problems.append("can't read the calibration thresholds in docs/criteria.md#calibration")
        return []
    done_at, days_at, fired_at = int(done_at.group(1)), int(days_at.group(1)), int(fired_at.group(1))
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


def ids(value):
    return [i.zfill(3) for i in re.findall(r"\d+", value or "")]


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
        project = path.parts[-4] if path.parts[-3] == "items" else path.parts[-3]
        try:
            meta, _ = parse_item(path)
        except ValueError:
            continue
        found[(project, meta["id"].zfill(3))] = (meta["status"], (ids(meta.get("parent")) or [None])[0])
    return found


def threshold(criteria_path, pattern):
    m = re.search(pattern, criteria_path.read_text()) if criteria_path.exists() else None
    return int(m.group(1)) if m else None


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


def stale_days(criteria_path):
    """docs/criteria.md#context: the stale-item threshold."""
    return threshold(criteria_path, r"no log line in the last (\d+) days")


def aged_deferral_days(criteria_path):
    """docs/criteria.md#context: the aged-deferral threshold."""
    return threshold(criteria_path, r"`check deferred to` line more than \*\*(\d+)\*\* days old")


def aged_deferrals(workspace, today=None, criteria_path=ROOT / "docs/criteria.md", problems=None):
    """(<project>/<id>, count, oldest date) of the `check deferred to <its id>` lines past the aged-deferral threshold
    (docs/criteria.md#context) in each open item's own log. Appends an unreadable threshold or a bad date not already
    in `problems`."""
    days = aged_deferral_days(criteria_path)
    if days is None:
        if problems is not None:
            problems.append("can't read the aged-deferral threshold in docs/criteria.md#context")
        return []
    today = today or datetime.date.today()
    found = []
    for path in sorted(item_paths(workspace, archived=False)):
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        item_id = meta["id"].zfill(3)
        dates = [d for d, e in log if (m := re.match(r"check deferred to (\d+)\b", e)) and m.group(1).zfill(3) == item_id]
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
            found.append((f"{path.parts[-4]}/{item_id}", len(aged), min(aged)))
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
    m = re.match(r"^---\n(.*?)\n---(?:\n|\Z)", text, re.S)
    meta, block = {}, None
    for line in m.group(1).splitlines() if m else []:
        key, sep, value = line.partition(":")
        if not sep:
            continue
        if line[:1] in (" ", "\t"):
            if block == "metadata":
                meta[key.strip()] = value.strip().strip("\"'")
        else:
            block = key.strip()
    return meta


def stale_memory(folder, today=None, criteria_path=ROOT / "docs/criteria.md", problems=None):
    """(file, missing) for `project` memory files past the stale-memory threshold (docs/criteria.md#context), then
    MEMORY.md index entries whose file is missing. Appends an unreadable threshold or file to `problems`."""
    days = threshold(criteria_path, r"memory file last modified more than \*\*(\d+)\*\* days ago")
    if days is None and problems is not None:
        problems.append("can't read the stale-memory threshold in docs/criteria.md#context")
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
    days = threshold(criteria_path, r"last refreshed more than (\d+) days ago")
    if days is None and problems is not None:
        problems.append("can't read the stale project.md threshold in docs/criteria.md#context")
    today = today or datetime.date.today()
    found = []
    for folder in sorted(p for p in workspace.glob("projects/*") if p.is_dir()) if days is not None else []:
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
        repos = re.search(r"^## Repos\n(.*?)(?=^## |\Z)", text, re.S | re.M)
        if repos and re.sub(r"<!--.*?-->", "", repos.group(1), flags=re.S).strip().casefold() == "none yet":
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


def section(text, name):
    """The non-blank lines of a `## <name>` section, comments removed, or None if there's no such section."""
    m = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", re.sub(r"<!--.*?-->", "", text, flags=re.S), re.S | re.M)
    return [line.strip() for line in m.group(1).splitlines() if line.strip()] if m else None


def grants(workspace, include_ended=False):
    """Active grants (no `ended:` line) in workspace/grants/, newest start first. `log` holds the run log's
    (date time, <project>/<id>, event) entries, `unparsed` the (line number, line) of its other lines, `owner` the
    *Owner* {id, name (None without one)} or None. With include_ended, ended grants too, and every grant has `ended`
    and `reason` (None while active)."""
    found = []
    for path in sorted((workspace / "grants").glob("*.md")):
        try:
            text = re.sub(r"<!--.*?-->", "", path.read_text(), flags=re.S)
        except (UnicodeDecodeError, OSError):
            continue
        ended = re.search(r"^ended:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})?:?\s*(.*)$", text, re.M)
        if ended and not include_ended:
            continue
        projects = [line[2:].strip().strip("`") for line in section(text, "Projects") or [] if line.startswith("- ")]
        waives = (section(text, "Waives gates") or [""])[0].casefold() == "yes"
        run_log = section(text, "Run log") or []
        log = [m.groups() for line in run_log if (m := RUN_LOG_LINE.match(line))]
        unparsed = [(n, line) for n, line in enumerate(run_log, 1) if not RUN_LOG_LINE.match(line)]
        owner = OWNER_LINE.match((section(text, "Owner") or [""])[0])
        found.append({"id": path.stem, "start": (section(text, "Start") or [""])[0], "projects": projects,
                      "words": " ".join(section(text, "Words") or []), "waives": waives, "log": log,
                      "unparsed": unparsed, "owner": owner and {"id": owner[1], "name": owner[2]}})
        if include_ended:
            found[-1].update(ended=ended and (ended.group(1) or "?"), reason=ended and ended.group(2).strip())
    return sorted(found, key=lambda g: g["start"], reverse=True)


def warn_unparsed(grant):
    for n, line in grant["unparsed"] if grant else ():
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


def project_policy(workspace, project, problems=None, active=None, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """The effective {mode, gate, merge, standing, autonomy_allowed, grant, waives} from project.md and the newest
    active grant, unless it has lapsed (docs/criteria.md#operating-modes).
    Appends an invalid mode, or autonomous without autonomy allowed, to `problems`."""
    path = workspace / "projects" / project / "project.md"
    try:
        text = path.read_text()
    except (UnicodeDecodeError, OSError):
        text = ""
    lines = section(text, "Mode") or []
    allowed = any(re.fullmatch(r"autonomy allowed:\s*yes", line, re.I) for line in lines)
    values = [line for line in lines if not re.match(r"autonomy allowed:", line, re.I)]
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
        old = [section(text, name) for name in ("Gate policy", "Merge policy")]
        gate, merge = ("auto" if s and s[0].casefold() == "auto" else "manual" for s in old)
        mode = "custom" if any(s is not None for s in old) else "supervised"
    newest = ((grants(workspace) if active is None else active) or [None])[0]
    applies = allowed and newest and project in newest["projects"] and not lapsed(newest, now, criteria_path)
    gate = "auto" if applies else gate
    return {"mode": mode, "gate": gate, "merge": merge, "standing": gate == "auto", "autonomy_allowed": allowed,
            "grant": newest["id"] if applies else None, "waives": bool(applies and newest["waives"])}


def policies(workspace, problems=None, active=None, now=None, criteria_path=ROOT / "docs/criteria.md"):
    active = grants(workspace) if active is None else active
    return {p.name: project_policy(workspace, p.name, problems, active, now, criteria_path)
            for p in sorted(workspace.glob("projects/*")) if p.is_dir()}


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
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import sessions  # here, not at the top: sessions imports board
    taken = sessions.claimed_elsewhere(workspace, me, now) - set(own)
    return [i for i in items
            if i["status"] not in ("active", "proposed") or f"{i['project']}/{i['id'].zfill(3)}" not in taken]


def slot_items(workspace, grant):
    """The items the grant's slots not replaced (scripts/slots.py) are assigned or hold; none from an unreadable
    record."""
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import sessions, slots  # here, not at the top: both import board
    try:
        rows = slots.load(workspace)["rows"]
    except ValueError:
        return set()
    mine = {sid: r for sid, r in rows.items()
            if isinstance(r, dict) and r.get("grant") == grant.get("id") and not r.get("replaced")}
    return {r.get("item") for r in mine.values()} | {
        i["scope"] for s in sessions.read(workspace) if s["id"] in mine for i in sessions._items(s)}


def backlog_next(workspace, grant, items, criteria_path=ROOT / "docs/criteria.md", me=None, now=None):
    """The `proposed` item the grant run starts next (docs/criteria.md#operating-modes), or None while an `active`
    item in its projects waits on Claude, the starts cap is reached, or none is eligible. Its project must still
    allow autonomy. Items another fresh session claims are left out."""
    mine = [i for i in unclaimed(workspace, items, me, now)
            if i["project"] in grant["projects"] and i["waiting_on"] == "claude"]
    started = [e for _, _, e in grant["log"]].count("started")
    if any(i["status"] == "active" for i in mine) or started >= run_caps(criteria_path)[1]:
        return None
    return next((i for i in mine if i["status"] == "proposed" and i.get("risk") == [] and i.get("deps_met")
                 and project_policy(workspace, i["project"], active=[grant])["autonomy_allowed"]), None)


def run_stop(workspace, grant, items, now, criteria_path=ROOT / "docs/criteria.md", me=None):
    """The grant run's stop condition that fired (docs/criteria.md#operating-modes), or None. Items another fresh
    session claims don't wait on Claude, unless the grant's slots hold or are assigned them."""
    items = unclaimed(workspace, items, me, now, me and slot_items(workspace, grant))
    k, n, _ = run_limits(criteria_path)
    parks = run_caps(criteria_path)[0]
    if not any(i["project"] in grant["projects"] and i["status"] == "active" and i["waiting_on"] == "claude"
               for i in items) and backlog_next(workspace, grant, items, criteria_path) is None:
        return "no active item waiting on Claude"
    progress = ("advanced", "closed", "blocked", "failed")
    events = [event for _, _, event in grant["log"]]
    results = [e for e in events if e in progress][-k:]
    if len(results) == k and all(e in ("blocked", "failed") for e in results):
        return f"{k} blocked or failed in a row"
    since = max([i + 1 for i, e in enumerate(events) if e in ("advanced", "closed")] or [0])
    if events[since:].count("parked") >= parks:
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


def collect(workspace, today=None, criteria_path=ROOT / "docs/criteria.md", now=None):
    items, problems = [], []
    today = today or datetime.date.today()
    days = stale_days(criteria_path)
    statuses = all_statuses(workspace)
    closed = ("done", "dropped")
    for path in sorted(item_paths(workspace, archived=False)):
        project = path.parts[-4]
        try:
            meta, log = parse_item(path)
        except ValueError as err:
            problems.append(f"{path.relative_to(workspace)}: {err}")
            continue
        if meta["status"] in closed:
            continue
        action, waiting = next_action(meta, log)
        # depends_on (docs/criteria.md#splitting): earlier phases proceed; deliver waits for the dependencies.
        pending = [d for d in ids(meta.get("depends_on")) if statuses.get((project, d), ("",))[0] not in closed]
        if pending and meta["status"] != "blocked":
            if meta["phase"] == "deliver" or action == "Run /deliver":
                action, waiting = f"Wait for items {', '.join(pending)}", "items"
            else:
                action += f" · after {', '.join(pending)}"
        own = meta["id"].zfill(3)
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
    if len(active) > 1:
        problems.append(f"grants: {len(active)} active grants; the newest ({active[0]['id']}) applies")
    problems += [f"grants: {g['id']} has lapsed ({why}); end it"
                 for g in active if (why := lapse(g, now, criteria_path))]
    return nest(items, problems), problems


TASK_LINE = re.compile(r"task \d+ committed [0-9a-f]{7,40} · \d+ files, \+\d+/-\d+")
VERDICT = re.compile(r"review: (passed|failed|incomplete)[^@]*@([0-9a-f]{7,40})\b")


def review_rounds(log):
    """Review rounds counted by docs/criteria.md's review round cap: `passed` and `failed` verdicts."""
    return sum(bool((m := VERDICT.match(e)) and m.group(1) != "incomplete") for _, e in log)


def plan_section(folder):
    path = folder / "deliver.md"
    plan = re.search(r"^## Plan\n(.*?)(?=^## |\Z)", path.read_text() if path.exists() else "", re.S | re.M)
    return plan.group(1) if plan else ""


def deliver_plan(folder):
    """(base sha, worktree) from the folder's deliver.md Plan, each None if absent. The worktree counts only as a
    workspace/worktrees/<repo>/<branch> path."""
    body = plan_section(folder)
    base = re.search(r"^- \*\*Branch:\*\*.*?\bfrom \S+ @ ([0-9a-f]{7,40})\b", body, re.M)
    tree = re.search(r"^- \*\*Worktree:\*\* `?(workspace/worktrees/[^`\s/]+/[^`\s]+)", body, re.M)
    return base and base.group(1), tree and tree.group(1)


def plan_branch(folder):
    m = re.search(r"^- \*\*Branch:\*\* `?([^`\s,]+)`?,", plan_section(folder), re.M)
    return m and m.group(1)


def worktree_dirs(folder):
    if (folder / ".git").exists():
        yield folder
    elif folder.is_dir() and not folder.is_symlink():
        for child in sorted(folder.iterdir()):
            yield from worktree_dirs(child)


def merged_branches(repo):
    """Local branches merged into origin's default branch, other than it and those checked out in any worktree.
    None if the repo has no origin or can't be read. Local refs only, never fetches."""
    git = lambda *args: subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    try:
        remotes = git("remote")
    except OSError:
        return None
    if remotes.returncode or "origin" not in remotes.stdout.split():
        return None
    default = git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD").stdout.strip().removeprefix("origin/")
    default = default or "main"
    merged = git("for-each-ref", "--merged", f"refs/remotes/origin/{default}", "--format=%(refname:short)", "refs/heads")
    trees = git("worktree", "list", "--porcelain")
    if merged.returncode or trees.returncode:
        return None
    checked = re.findall(r"^branch refs/heads/(.+)$", trees.stdout, re.M)
    return [b for b in merged.stdout.split() if b != default and b not in checked]


def leftovers(workspace):
    """(kind, name) for what closed items left behind: review folders and Tidy evidence of no open item, worktrees
    and merged local branches no open item's deliver.md names. Repos come from project.md Repos lines; unreadable
    ones are skipped."""
    open_ids, titles, branches = set(), set(), set()
    for path in item_paths(workspace, archived=False):
        try:
            meta, _ = parse_item(path)
        except ValueError:
            open_ids.add((path.parts[-4], path.parent.name.split("-")[0]))
            continue
        if meta["status"] not in ("done", "dropped"):
            open_ids.add((path.parts[-4], meta["id"].zfill(3)))
            titles.add(meta["title"])
            branches.add(plan_branch(path.parent))
    found = []
    for folder in sorted(p for p in (workspace / "reviews").glob("*") if p.is_dir()):
        tidy = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-tidy(?:-\d+)?", folder.name)
        if tidy and f"Tidy {tidy.group(1)}" not in titles:
            found.append(("review folder", f"reviews/{folder.name}"))
        elif not re.match(r"\d{4}-\d{2}-\d{2}-", folder.name):
            found += [("review folder", f"reviews/{folder.name}/{d.name}") for d in sorted(folder.iterdir())
                      if d.is_dir() and (folder.name, d.name.zfill(3)) not in open_ids]
    root = workspace / "worktrees"
    for tree in worktree_dirs(root):
        parts = tree.relative_to(root).parts
        if len(parts) > 1 and "/".join(parts[1:]) not in branches:
            found.append(("worktree", f"worktrees/{'/'.join(parts)}"))
    repos = {}
    for path in sorted(workspace.glob("projects/*/project.md")):
        try:
            section = re.search(r"^## Repos\n(.*?)(?=^## |\Z)", path.read_text(), re.S | re.M)
        except (UnicodeDecodeError, OSError):
            continue
        for name, repo in re.findall(r"^- `?([^`:\s]+)`?: (/[^,\s]+)", section.group(1) if section else "", re.M):
            repos.setdefault(repo, name)
    for repo, name in repos.items():
        found += [("branch", f"{name}:{b}") for b in merged_branches(repo) or [] if b not in branches]
    return found


def log_checks(workspace):
    """(<project>/<id>, issue) for open items whose log breaks the vocabulary (docs/workspace.md#log-vocabulary)."""
    logs = {}
    for path in item_paths(workspace):
        project = path.parts[-4] if path.parts[-3] == "items" else path.parts[-3]
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        logs.setdefault((project, meta["id"].zfill(3)), (meta, log, path))
    found = []
    for (project, item_id), (meta, log, path) in sorted(logs.items()):
        if path.parts[-3] != "items" or meta["status"] in ("done", "dropped"):
            continue
        ref, approved = f"{project}/{item_id}", {}
        for date, e in log:
            m = PHASE_EVENT.match(e)
            if m:
                phase, event = m.groups()
                if event in ("approved", "auto-approved", "waived"):
                    approved[phase] = event
                elif event == "reopened":
                    approved.pop(phase, None)
                elif event == "revised" and phase in approved:
                    found.append((ref, f'{date}: "{phase} revised" after "{phase} {approved[phase]}" with no "{phase} reopened"'))
            if e.startswith("task ") and not TASK_LINE.fullmatch(e):
                found.append((ref, f'{date}: task line not in the vocabulary: "{e}"'))
            m = re.match(r"check deferred to (\d+)\b(?! \(from)", e)
            if m:
                target = m.group(1).zfill(3)
                if target == item_id:
                    found.append((ref, f'{date}: deferral to itself, not in the "check deferred to {target} (from <origin id>)" form'))
                elif (project, target) not in logs:
                    found.append((ref, f"{date}: deferred to {target}, which doesn't exist"))
                elif not any((r := re.match(r"check deferred to (\d+) \(from (\d+)\b", t))
                             and (r.group(1).zfill(3), r.group(2).zfill(3)) == (target, item_id)
                             for _, t in logs[(project, target)][1]):
                    found.append((ref, f'{date}: deferred to {target}, whose log has no '
                                       f'"check deferred to {target} (from {item_id})" line'))
        if "risk" in meta:
            verdicts = sum(bool(VERDICT.match(e)) for _, e in log)
            deliver = path.parent / "deliver.md"
            plans = len(re.findall(r"^\W*review plan:", deliver.read_text(), re.M)) if deliver.exists() else 0
            if plans < verdicts:
                found.append((ref, f"{verdicts} review verdicts but {plans} review plan lines in deliver.md"))
    return found


def pr_item(workspace, url):
    """<project>/<id> of the open or archived item whose log has `PR opened <url>`, else None."""
    for path in sorted(item_paths(workspace)):
        try:
            meta, log = parse_item(path)
        except ValueError:
            continue
        if any(e == f"PR opened {url}" for _, e in log):
            return f"{path.parts[-4] if path.parts[-3] == 'items' else path.parts[-3]}/{meta['id']}"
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


def inbox_flags(entries, criteria_path=ROOT / "docs/criteria.md", today=None, problems=None):
    """Reasons the inbox needs triage (docs/criteria.md#context). Recently kept entries count toward neither.
    A malformed or future on: or kept: date counts as undated and is appended to `problems`, as is an unreadable
    threshold."""
    problems = problems if problems is not None else []
    today = today or datetime.date.today()
    limits = {}
    for key, name, pattern in (("count", "inbox count", r"at least \*\*(\d+)\*\* entries"),
                               ("age", "inbox age", r"`on:` date older than \*\*(\d+)\*\* days"),
                               ("keep", "keep", r"kept within the last \*\*(\d+)\*\* days")):
        limits[key] = threshold(criteria_path, pattern)
        if limits[key] is None:
            problems.append(f"can't read the {name} threshold in docs/criteria.md#context")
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
    limits = {}
    for key, name, pattern in (("count", "consolidation count", r"open top-level items[^.]*? reach \*\*(\d+)\*\*"),
                               ("floor", "consolidation floor", r"and the last tidy was at least \*\*(\d+)\*\* days ago"),
                               ("interval", "consolidation interval", r"or the last tidy was at least \*\*(\d+)\*\* days ago")):
        limits[key] = threshold(criteria_path, pattern)
        if limits[key] is None:
            problems.append(f"can't read the {name} threshold in docs/criteria.md#context")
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
        elif path.parts[-3] == "items" and meta["status"] == "proposed" and not ids(meta.get("parent")):
            counts[path.parts[-4]] = counts.get(path.parts[-4], 0) + 1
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


def render_waiting(items, problems=(), grant=None, now=None, criteria_path=ROOT / "docs/criteria.md"):
    """Only the rows waiting on you, then the newest active grant and the problems (kept after compaction by a
    SessionStart hook)."""
    waiting_rows = [{**i, "depth": 0} for i in waiting(items)]
    out = ["\n".join(tables(waiting_rows)).rstrip() if waiting_rows else "Nothing is waiting on you."]
    if grant:
        why = lapse(grant, now, criteria_path)
        label = f"Grant (lapsed: {why})" if why else "Grant"
        owner = grant.get("owner")
        who = f", owner {owner['name'] or owner['id']}" if owner else ""
        out.append(f"{label}: {grant['words']} ({', '.join(grant['projects'])}, since {grant['start']}{who})")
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
    parser.add_argument("--waiting", action="store_true", help="print the rows waiting on you, plus parse problems")
    parser.add_argument("--policy", metavar="PROJECT", help="print the project's effective policy")
    parser.add_argument("--run-stop", action="store_true", help="print the newest active grant's stop condition")
    parser.add_argument("--next-start", action="store_true", help="print the backlog item the grant run starts next")
    parser.add_argument("--pr", metavar="URL", help="print the item whose log opened this PR")
    parser.add_argument("--session", metavar="ID", help="this session's id, for --run-stop and --next-start")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    me = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if args.pr is not None:
        if not args.pr.strip():
            parser.error("--pr needs a url")
        if found := pr_item(workspace, args.pr):
            print(found)
        return 0
    if args.policy:
        if not (workspace / "projects" / args.policy).is_dir():
            print(f"board.py: no project {args.policy}", file=sys.stderr)
            return 1
        print(render_policy(project_policy(workspace, args.policy)))
        return 0
    items, problems = collect(workspace)
    active = grants(workspace)
    if not args.item:
        warn_unparsed((active or [None])[0])
    if args.run_stop:
        fired = active and run_stop(workspace, active[0], items, datetime.datetime.now(), me=me)
        if fired:
            print(fired)
        return 0
    if args.next_start:
        if active and not lapsed(active[0]) and (found := backlog_next(workspace, active[0], items, me=me)):
            print(f"{found['project']}/{found['id']}")
        return 0
    if args.item:
        project, _, item_id = args.item.partition("/")
        match = [i for i in items if i["project"] == project and
                 (i["id"] == item_id.zfill(3) or i["path"].endswith(f"-{item_id}"))]
        if not match:
            print(json.dumps({"error": f"no open item {args.item}"}))
            return 1
        print(json.dumps(match[0], indent=2))
        return 0
    if args.waiting:
        print(render_waiting(items, problems, (active or [None])[0]))
        return 0
    calibration = calibration_due(workspace, ROOT / "docs/criteria.md", problems=problems)
    if stale_days(ROOT / "docs/criteria.md") is None:
        problems.append("can't read the stale-item threshold in docs/criteria.md#context")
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
