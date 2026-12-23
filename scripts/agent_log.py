"""The agent log: fan-out briefs and reports as `brief` and `report` records (docs/workspace.md#record-kinds).

Usage:
    python3 -I scripts/agent_log.py brief --scope <project>/<id> --run <agent>-<n> --agent A --phase P --round R
            --text OBJECTIVE
        records a brief; prints its at
    python3 -I scripts/agent_log.py report --scope <project>/<id> --run <agent>-<n> --file PATH [--retry]
        parses the report in PATH (its envelope, and the verifier's or reviewer's body) and records it with the
        run's latest brief's agent, phase and round; prints `<run> <status>`. A report with no envelope or a
        malformed one or body exits 3 and prints the reason, recording nothing; with --retry it is recorded as
        `failed` with the reason instead
Every command takes [--workspace PATH] [--registry PATH]. Bad arguments exit 2; other errors exit 1.
"""
import argparse
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import records  # noqa: E402

SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[0-9]{3,}")
AGENT = re.compile(r"[a-z][a-z-]*")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
STATUSES = ("completed", "failed", "input-required")
ENVELOPE = ("status", "summary", "artifacts", "coverage", "open")
AC_LINE = re.compile(r"(?:- )?(AC\d+): (verified|failed|pending): (\S.*)")
AC_START = re.compile(r"(?:- )?\**`?AC\d+\b")
SEVERITIES = {s.lower(): s for s in ("Blocking", "Non-blocking", "Nit", "Pre-existing")}
FINDING_START = re.compile(r"- \**(blocking|non-blocking|nit|pre-existing)\b", re.I)
LOCATION = re.compile(r"\S+:\d+(-\d+)?")
VERDICT_LINE = re.compile(r"(?:- )?(KEEP|DROP) (C\d+): (\S.*)")
VERDICT_START = re.compile(r"(?:- )?\**(KEEP|DROP)\b")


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


def _finding(n, line):
    parts = [p.strip() for p in line[2:].split(" · ")]
    severity = SEVERITIES.get(parts[0].strip("*").lower())
    needed = 4 if severity in ("Blocking", "Non-blocking") else 3
    if not severity or len(parts) not in (needed, 4) or "" in parts or not LOCATION.fullmatch(parts[1].strip("`")):
        raise BadReport(f"body line {n}: not `- <severity> · <file:line> · <issue> · <scenario>`")
    return {"severity": severity, "location": parts[1].strip("`"), "issue": parts[2],
            "scenario": parts[3] if len(parts) == 4 else ""}


def _reviewer(body, completed):
    findings, verdicts, seen = [], [], set()
    for n, line in body:
        if FINDING_START.match(line):
            findings.append(_finding(n, line))
            continue
        m = VERDICT_LINE.fullmatch(line)
        if not m:
            if VERDICT_START.match(line):
                raise BadReport(f"body line {n}: not `KEEP|DROP C<n>: <why>`")
            continue
        if m[2] in seen:
            raise BadReport(f"body line {n}: {m[2]} judged twice")
        seen.add(m[2])
        verdicts.append({"id": m[2], "verdict": m[1], "why": m[3]})
    return {"findings": findings, "verdicts": verdicts}


BODIES = {"verifier": _verifier, "reviewer": _reviewer}


def parse(agent, text):
    """A report's attrs: the envelope's status, artifacts, coverage and open, its summary, and the agent's parsed
    body; BadReport with the reason when the envelope is missing or either is malformed."""
    env, body = envelope(text)
    attrs = {k: env[k] for k in ENVELOPE}
    numbered = [(n, line.strip()) for n, line in enumerate(body, 1)]
    if agent in BODIES:
        attrs.update(BODIES[agent](numbered, env["status"] == "completed"))
    return attrs


def _check(**values):
    for name, (value, pattern) in values.items():
        if not (isinstance(value, str) and pattern.fullmatch(value)):
            raise ValueError(f"bad {name} {value!r}")


def brief(workspace, *, scope, run, agent, phase, round, text, registry=None, now=None):
    """Record a brief and return its at."""
    _check(scope=(scope, SCOPE), agent=(agent, AGENT), phase=(phase, TOKEN), round=(round, TOKEN))
    if not re.fullmatch(rf"{re.escape(agent)}-[0-9]+", run):
        raise ValueError(f"bad run {run!r}: must be {agent}-<n>")
    return records.append(workspace, scope=scope, kind="brief", text=text, registry=registry, now=now,
                          attrs={"run": run, "agent": agent, "phase": phase, "round": round})


def report(workspace, *, scope, run, text, retry=False, registry=None, now=None):
    """Record a run's report and return its status and the reason it failed parsing (or None). Without retry, a bad
    report raises BadReport and records nothing."""
    _check(scope=(scope, SCOPE))
    briefs = [r for r in records.read(workspace, scope, registry=registry, now=now)
              if r["kind"] == "brief" and r["scope"] == scope and r["attrs"].get("run") == run]
    if not briefs:
        raise ValueError(f"no brief for run {run!r} in {scope}")
    run_attrs = {k: briefs[-1]["attrs"].get(k) for k in ("run", "agent", "phase", "round")}
    try:
        attrs, reason = parse(run_attrs["agent"], text), None
    except BadReport as err:
        if not retry:
            raise
        reason = str(err)
        attrs = {"status": "failed", "summary": f"failed: {reason}", "artifacts": [], "coverage": "", "open": [],
                 "reason": reason}
    summary = attrs.pop("summary")
    records.append(workspace, scope=scope, kind="report", text=summary, registry=registry, now=now,
                   attrs={**run_attrs, **attrs})
    return attrs["status"], reason


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    common.add_argument("--registry", type=pathlib.Path)
    common.add_argument("--scope", required=True)
    common.add_argument("--run", required=True)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("brief", parents=[common])
    for flag in ("--agent", "--phase", "--round", "--text"):
        b.add_argument(flag, required=True)
    r = sub.add_parser("report", parents=[common])
    r.add_argument("--file", type=pathlib.Path, required=True)
    r.add_argument("--retry", action="store_true")
    a = p.parse_args(argv)
    workspace = a.workspace or board.find_workspace()
    try:
        if a.command == "brief":
            print(brief(workspace, scope=a.scope, run=a.run, agent=a.agent, phase=a.phase, round=a.round,
                        text=a.text, registry=a.registry))
            return 0
        status, reason = report(workspace, scope=a.scope, run=a.run, text=a.file.read_text(errors="replace"),
                                retry=a.retry, registry=a.registry)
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
