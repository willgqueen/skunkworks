"""The agent log: fan-out briefs and reports as `brief` and `report` records (docs/workspace.md#record-kinds).

Usage:
    python3 -I scripts/agent_log.py brief --scope <project>/<id> --run <agent>-<n> --agent A --phase P --round R
            (--text OBJECTIVE | --text-file PATH) [--candidates PATH]
        records a brief; prints its at. A reviewer's refute run takes its candidates from PATH, one per line:
        `C<n> · <severity> · <file:line> · <issue> · <scenario>`; a re-brief without them keeps the run's earlier ones
    python3 -I scripts/agent_log.py report --scope <project>/<id> --run <agent>-<n> --file PATH [--retry] [--now ISO]
        parses the report in PATH (its envelope, and the verifier's or reviewer's body) and records it with the
        run's latest brief's agent, phase and round; prints `<run> <status>`. A report with no envelope or a
        malformed one or body exits 3 and prints the reason, recording nothing; with --retry it is recorded as
        `failed` with the reason instead. A refute run's body is its `KEEP|DROP C<n>: <why>` lines (a completed one
        judging every candidate), a finder's its findings
    python3 -I scripts/agent_log.py open --scope <project>/<id> --phase P [--now ISO]
        prints `<run> input-required|stalled|open` for each run in the phase whose latest record isn't a `completed` or
        `failed` report: input-required after such a report, else stalled when its latest brief is older than the
        stall threshold (docs/criteria.md#context), else open
    python3 -I scripts/agent_log.py close --scope <project>/<id> (--run <agent>-<n> [--phase P] | --phase P --all-open)
            --abandoned [--now ISO]
        records `failed: abandoned` for the open run, or every open run in the phase; prints `<run> failed: abandoned`
        for each
    python3 -I scripts/agent_log.py render verification|review --scope <project>/<id>
        verification: `- AC<n>: <result>: <detail>` for each AC's latest result in the latest wave, by AC number;
        review: a `| <severity> | <file:line> | <issue> | <scenario> |` row for each candidate of the latest round
        kept by its latest verdict across the round's refute runs (a failed run keeps all its candidates; an id with
        no verdict is dropped), most severe first
Every command takes [--workspace PATH] [--registry PATH]. Bad arguments exit 2; other errors exit 1.
"""
import argparse
import datetime
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import records  # noqa: E402

CRITERIA = pathlib.Path(__file__).resolve().parent.parent / "docs/criteria.md"
STALL = r"\*\*Stalled agent run:\*\* no report \*\*(\d+)\*\* minutes"
SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[0-9]{3,}")
AGENT = re.compile(r"[a-z][a-z-]*")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
STATUSES = ("completed", "failed", "input-required")
ENVELOPE = ("status", "summary", "artifacts", "coverage", "open")
AC_LINE = re.compile(r"(?:- )?(AC\d+): (verified|failed|pending): (\S.*)")
AC_START = re.compile(r"(?:- )?\**`?AC\d+\b")
SEVERITIES = {s.lower(): s for s in ("Blocking", "Non-blocking", "Nit", "Pre-existing")}
RANK = {s: n for n, s in enumerate(SEVERITIES.values())}
CANDIDATE = re.compile(r"C\d+")
FINDING_START = re.compile(r"- \**(blocking|non-blocking|nit|pre-existing)\**(?=[\s,·]|$)", re.I)
LOCATION = re.compile(r"\S+:\d+(-\d+)?")
VERDICT_LINE = re.compile(r"(?:- )?(`?)(KEEP|DROP) (C\d+): (\S.*?)\1")
VERDICT_START = re.compile(r"(?:- )?\**`?(KEEP|DROP)\b")


class BadReport(ValueError):
    pass


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def envelope(text):
    """(envelope, body) from a report opening with a fenced ```json block; BadReport with the reason otherwise."""
    lines = text.strip().split("\n")
    if lines[0].strip() != "```json":
        raise BadReport("no envelope: the report doesn't open with a ```json block")
    end = next((n for n, line in enumerate(lines[1:], 1) if line.strip() == "```"), None)
    if end is None:
        raise BadReport("envelope: no closing ```")
    try:
        env = json.loads("\n".join(lines[1:end]))
    except (ValueError, RecursionError) as err:
        raise BadReport(f"envelope: not JSON: {err}")
    if not isinstance(env, dict):
        raise BadReport("envelope: must be a JSON object")
    if set(env) != set(ENVELOPE):
        raise BadReport(f"envelope: fields must be exactly {', '.join(ENVELOPE)}")
    for field, ok, expected in (
            ("status", env["status"] in STATUSES, f"one of {', '.join(STATUSES)}"),
            ("summary", isinstance(env["summary"], str) and env["summary"].strip(), "a non-empty string"),
            ("artifacts", _strings(env["artifacts"]), "a list of strings"),
            ("coverage", isinstance(env["coverage"], str), "a string"),
            ("open", _strings(env["open"]), "a list of strings")):
        if not ok:
            raise BadReport(f"envelope: {field} must be {expected}")
    return env, lines[end + 1:]


def _verifier(body, completed):
    results, seen = [], set()
    for n, line in body:
        m = AC_LINE.fullmatch(line)
        if not m:
            if AC_START.match(line):
                raise BadReport(f"body line {n}: not `AC<n>: verified|failed|pending: <detail>`")
            continue
        if m[1] in seen:
            raise BadReport(f"body line {n}: {m[1]} listed twice")
        seen.add(m[1])
        results.append({"ac": m[1], "result": m[2], "detail": m[3]})
    if completed and not results:
        raise BadReport("body: no `AC<n>: verified|failed|pending: <detail>` lines")
    return {"results": results}


def _finding(text):
    parts = [p.strip() for p in text.split(" · ")]
    severity = SEVERITIES.get(parts[0].strip("*").lower())
    needed = 4 if severity in ("Blocking", "Non-blocking") else 3
    if not severity or len(parts) not in (needed, 4) or "" in parts or not LOCATION.fullmatch(parts[1].strip("`")):
        return None
    return {"severity": severity, "location": parts[1].strip("`"), "issue": parts[2],
            "scenario": parts[3] if len(parts) == 4 else ""}


def _findings(body):
    findings = []
    for n, line in body:
        if FINDING_START.match(line):
            finding = _finding(line[2:])
            if not finding:
                raise BadReport(f"body line {n}: not `- <severity> · <file:line> · <issue> · <scenario>`")
            findings.append(finding)
    return {"findings": findings}


def _verdicts(body, ids, completed):
    verdicts, seen = [], set()
    for n, line in body:
        m = VERDICT_LINE.fullmatch(line)
        if not m:
            if VERDICT_START.match(line):
                raise BadReport(f"body line {n}: not `KEEP|DROP C<n>: <why>`")
            continue
        _, verdict, cid, why = m.groups()
        if cid not in ids:
            raise BadReport(f"body line {n}: {cid} isn't a candidate")
        if cid in seen:
            raise BadReport(f"body line {n}: {cid} judged twice")
        seen.add(cid)
        verdicts.append({"id": cid, "verdict": verdict, "why": why})
    missing = [cid for cid in ids if cid not in seen]
    if completed and missing:
        raise BadReport(f"body: no `KEEP|DROP` verdict for {', '.join(missing)}")
    return {"verdicts": verdicts}


def parse(agent, text, candidates=None):
    """A report's attrs: the envelope's status, artifacts, coverage and open, its summary, and the agent's parsed
    body (a reviewer's verdicts on the candidates when given, else its findings); BadReport with the reason when the
    envelope is missing or either is malformed."""
    env, body = envelope(text)
    attrs = {k: env[k] for k in ENVELOPE}
    numbered = [(n, line.strip()) for n, line in enumerate(body, 1)]
    completed = env["status"] == "completed"
    if agent == "verifier":
        attrs.update(_verifier(numbered, completed))
    elif agent == "reviewer":
        attrs.update(_verdicts(numbered, [c["id"] for c in candidates], completed) if candidates is not None
                     else _findings(numbered))
    return attrs


def parse_candidates(text):
    """A refute run's candidates, one `C<n> · <severity> · <file:line> · <issue> · <scenario>` per non-blank line;
    ValueError when a line isn't one, an id repeats or there are none."""
    candidates = []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        cid, _, rest = line.strip().partition(" · ")
        finding = CANDIDATE.fullmatch(cid) and _finding(rest)
        if not finding:
            raise ValueError(f"bad candidates line {n}: not `C<n> · <severity> · <file:line> · <issue> · "
                             "<scenario>`")
        if any(c["id"] == cid for c in candidates):
            raise ValueError(f"bad candidates line {n}: {cid} listed twice")
        candidates.append({"id": cid, **finding})
    if not candidates:
        raise ValueError("bad candidates: none listed")
    return candidates


def _check(**values):
    for name, (value, pattern) in values.items():
        if not (isinstance(value, str) and pattern.fullmatch(value)):
            raise ValueError(f"bad {name} {value!r}")


def _briefs(workspace, scope, run, registry, now):
    return [r for r in records.read(workspace, scope, registry=registry, now=now)
            if r["kind"] == "brief" and r["scope"] == scope and r["attrs"].get("run") == run]


def brief(workspace, *, scope, run, agent, phase, round, text, candidates=None, registry=None, now=None):
    """Record a brief, with a refute run's candidates text (parse_candidates), and return its at. A re-brief without
    candidates keeps those of the run's latest brief in the phase."""
    _check(scope=(scope, SCOPE), agent=(agent, AGENT), phase=(phase, TOKEN), round=(round, TOKEN))
    if not re.fullmatch(rf"{re.escape(agent)}-[0-9]+", run):
        raise ValueError(f"bad run {run!r}: must be {agent}-<n>")
    attrs = {"run": run, "agent": agent, "phase": phase, "round": round}
    if candidates is not None:
        if agent != "reviewer":
            raise ValueError("bad candidates: only a reviewer's refute run takes them")
        attrs["candidates"] = parse_candidates(candidates)
    else:
        earlier = [r for r in _briefs(workspace, scope, run, registry, now) if r["attrs"].get("phase") == phase]
        if earlier and "candidates" in earlier[-1]["attrs"]:
            attrs["candidates"] = earlier[-1]["attrs"]["candidates"]
    return records.append(workspace, scope=scope, kind="brief", text=text, registry=registry, now=now, attrs=attrs)


def _failed(reason):
    return {"status": "failed", "summary": f"failed: {reason}", "artifacts": [], "coverage": "", "open": [],
            "reason": reason}


def report(workspace, *, scope, run, text, retry=False, registry=None, now=None):
    """Record a run's report and return its status and the reason it failed parsing (or None). Without retry, a bad
    report raises BadReport and records nothing."""
    _check(scope=(scope, SCOPE))
    briefs = _briefs(workspace, scope, run, registry, now)
    if not briefs:
        raise ValueError(f"no brief for run {run!r} in {scope}")
    run_attrs = {k: briefs[-1]["attrs"].get(k) for k in ("run", "agent", "phase", "round")}
    try:
        attrs, reason = parse(run_attrs["agent"], text, briefs[-1]["attrs"].get("candidates")), None
    except BadReport as err:
        if not retry:
            raise
        reason = str(err)
        attrs = _failed(reason)
    summary = attrs.pop("summary")
    records.append(workspace, scope=scope, kind="report", text=summary, registry=registry, now=now,
                   attrs={**run_attrs, **attrs})
    return attrs["status"], reason


def stall_threshold(criteria=CRITERIA):
    """docs/criteria.md#context: the stall threshold as a timedelta; ValueError when it can't be read."""
    try:
        minutes = board.threshold(pathlib.Path(criteria), STALL)
    except (OSError, UnicodeDecodeError):
        minutes = None
    if not minutes:
        raise ValueError(f"can't read the stall threshold from {criteria}")
    return datetime.timedelta(minutes=minutes)


def _latest(workspace, scope, phase, registry, now):
    latest = {}
    for r in records.read(workspace, scope, registry=registry, now=now):
        if r["scope"] == scope and r["kind"] in ("brief", "report") and phase in (None, r["attrs"].get("phase")):
            latest[r["attrs"].get("run")] = r
    return latest


def _open(rec):
    return rec["kind"] == "brief" or rec["attrs"].get("status") not in ("completed", "failed")


def open_runs(workspace, *, scope, phase, registry=None, now=None, criteria=CRITERIA):
    """(run, mark) for each run in the phase whose latest record isn't a completed or failed report, in brief order."""
    _check(scope=(scope, SCOPE), phase=(phase, TOKEN))
    stall = stall_threshold(criteria)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return [(run, "input-required" if r["kind"] == "report"
             else "stalled" if now - datetime.datetime.fromisoformat(r["at"]) > stall else "open")
            for run, r in _latest(workspace, scope, phase, registry, now).items() if _open(r)]


def close(workspace, *, scope, run=None, phase=None, registry=None, now=None):
    """Record `failed: abandoned` for the run if open (in the phase, if given), or with no run for every open run in the
    phase; return the runs closed."""
    _check(scope=(scope, SCOPE))
    if phase is not None:
        _check(phase=(phase, TOKEN))
    latest = _latest(workspace, scope, phase, registry, now)
    if run is None:
        if phase is None:
            raise ValueError("bad phase: closing every open run needs one")
        targets = [r for r in latest.values() if _open(r)]
    elif run not in latest:
        raise ValueError(f"no brief for run {run!r} in {scope}")
    elif not _open(latest[run]):
        raise ValueError(f"run {run!r} in {scope} isn't open")
    else:
        targets = [latest[run]]
    attrs = _failed("abandoned")
    summary = attrs.pop("summary")
    for r in targets:
        records.append(workspace, scope=scope, kind="report", text=summary, registry=registry, now=now,
                       attrs={**{k: r["attrs"].get(k) for k in ("run", "agent", "phase", "round")}, **attrs})
    return [r["attrs"]["run"] for r in targets]


def _round(recs, agent):
    recs = [r for r in recs if r["attrs"].get("agent") == agent]
    latest = next((r["attrs"]["round"] for r in reversed(recs) if r["kind"] == "brief"), None)
    return [r for r in recs if r["attrs"].get("round") == latest]


def _cell(value):
    return " " + value.replace("|", r"\|") + " " if value else " "


def render(workspace, *, scope, what, registry=None, now=None):
    """The latest wave's *Verification* lines or the latest round's *Review* rows (see the module docstring)."""
    _check(scope=(scope, SCOPE))
    recs = [r for r in records.read(workspace, scope, registry=registry, now=now)
            if r["scope"] == scope and r["kind"] in ("brief", "report")]
    if what == "verification":
        results = {}
        for r in _round(recs, "verifier"):
            for res in r["attrs"].get("results", []):
                results[res["ac"]] = res
        return [f"- {ac}: {res['result']}: {res['detail']}"
                for ac, res in sorted(results.items(), key=lambda item: int(item[0][2:]))]
    candidates, refuting, verdicts = {}, {}, {}
    for r in _round(recs, "reviewer"):
        run = r["attrs"].get("run")
        if r["kind"] == "brief":
            refuting[run] = r["attrs"].get("candidates")
            candidates.update((c["id"], c) for c in refuting[run] or [])
        elif refuting.get(run) is not None:
            if r["attrs"].get("status") == "failed":
                verdicts.update((c["id"], "KEEP") for c in refuting[run])
            else:
                verdicts.update((v["id"], v["verdict"]) for v in r["attrs"].get("verdicts", []))
    kept = sorted((c for cid, c in candidates.items() if verdicts.get(cid) == "KEEP"),
                  key=lambda c: (RANK[c["severity"]], int(c["id"][1:])))
    return ["|" + "|".join(_cell(c[k]) for k in ("severity", "location", "issue", "scenario")) + "|" for c in kept]


def _iso(value):
    try:
        at = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"bad --now {value!r}")
    return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    common.add_argument("--registry", type=pathlib.Path)
    common.add_argument("--scope", required=True)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("brief", parents=[common])
    for flag in ("--run", "--agent", "--phase", "--round"):
        b.add_argument(flag, required=True)
    objective = b.add_mutually_exclusive_group(required=True)
    objective.add_argument("--text")
    objective.add_argument("--text-file", type=pathlib.Path)
    b.add_argument("--candidates", type=pathlib.Path)
    r = sub.add_parser("report", parents=[common])
    r.add_argument("--run", required=True)
    r.add_argument("--file", type=pathlib.Path, required=True)
    r.add_argument("--retry", action="store_true")
    r.add_argument("--now", type=_iso)
    o = sub.add_parser("open", parents=[common])
    o.add_argument("--phase", required=True)
    o.add_argument("--now", type=_iso)
    c = sub.add_parser("close", parents=[common])
    which = c.add_mutually_exclusive_group(required=True)
    which.add_argument("--run")
    which.add_argument("--all-open", action="store_true")
    c.add_argument("--phase")
    c.add_argument("--abandoned", action="store_true", required=True)
    c.add_argument("--now", type=_iso)
    v = sub.add_parser("render", parents=[common])
    v.add_argument("what", choices=("verification", "review"))
    a = p.parse_args(argv)
    if a.command == "close" and a.all_open and not a.phase:
        c.error("--all-open needs --phase")
    workspace = a.workspace or board.find_workspace()
    try:
        if a.command == "brief":
            text = a.text if a.text_file is None else a.text_file.read_text(errors="replace").strip()
            candidates = a.candidates and a.candidates.read_text(errors="replace")
            print(brief(workspace, scope=a.scope, run=a.run, agent=a.agent, phase=a.phase, round=a.round,
                        text=text, candidates=candidates, registry=a.registry))
            return 0
        if a.command == "render":
            for line in render(workspace, scope=a.scope, what=a.what, registry=a.registry):
                print(line)
            return 0
        if a.command == "open":
            for run, mark in open_runs(workspace, scope=a.scope, phase=a.phase, registry=a.registry, now=a.now):
                print(f"{run} {mark}")
            return 0
        if a.command == "close":
            for run in close(workspace, scope=a.scope, run=a.run, phase=a.phase, registry=a.registry, now=a.now):
                print(f"{run} failed: abandoned")
            return 0
        status, reason = report(workspace, scope=a.scope, run=a.run, text=a.file.read_text(errors="replace"),
                                retry=a.retry, registry=a.registry, now=a.now)
    except BadReport as err:
        print(err)
        return 3
    except ValueError as err:
        sys.stderr.write(f"agent_log: {err}\n")
        return 2 if str(err).startswith("bad ") else 1
    except OSError as err:
        sys.stderr.write(f"agent_log: {err}\n")
        return 1
    print(f"{a.run} {status}" + (f": {reason}" if reason else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
