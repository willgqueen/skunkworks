"""Write the active grant: its run log and its end (docs/criteria.md#operating-modes).

Usage:
    python3 -I scripts/grant.py append <project>/<id> <event>
        adds `- <date time>: <project>/<id> <event>` as the last line of *Run log*; the events are board.py's
        RUN_EVENTS; exit 2, writing nothing, on an unknown event, a scope not <project>/<NNN> or a project outside
        the grant
    python3 -I scripts/grant.py end <reason>
        adds `ended: <date time>: <reason>` under *Ended*; exit 2, writing nothing, unless the reason is one
        non-empty line
Every command takes [--workspace PATH]. The active grant is the newest without `ended:`, as board.grants reads it;
with none, exit 3. Each write re-reads the grant under the workspace lock and replaces the file atomically, so
unlocked readers never see a torn file. Times are local, YYYY-MM-DD HH:MM.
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

SCOPE = re.compile(r"^([^/\s]+)/\d{3,}$")


class NoGrant(Exception):
    pass


def active(workspace):
    found = board.grants(workspace)
    if not found:
        raise NoGrant("no active grant")
    return found[0]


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


def update(workspace, edit, check=lambda grant: None):
    """Apply edit(text) to the active grant under the workspace lock, after check(grant) passes."""
    active(workspace)
    with reserve_id.workspace_lock(workspace):
        grant = active(workspace)
        check(grant)
        path = workspace / "grants" / f"{grant['id']}.md"
        _replace(path, edit(path.read_text()))


def append(workspace, scope, event):
    if event not in board.RUN_EVENTS:
        raise ValueError(f"unknown event '{event}' ({', '.join(board.RUN_EVENTS)})")
    m = SCOPE.match(scope)
    if not m:
        raise ValueError(f"scope '{scope}' isn't <project>/<NNN>")

    def check(grant):
        if m.group(1) not in grant["projects"]:
            raise ValueError(f"project '{m.group(1)}' isn't in grant {grant['id']}")
    update(workspace, lambda text: add_line(text, "Run log", f"- {now()}: {scope} {event}"), check)


def end(workspace, reason):
    reason = reason.strip()
    if not reason or "\n" in reason or "\r" in reason:
        raise ValueError("the reason must be one non-empty line")
    update(workspace, lambda text: add_line(text, "Ended", f"ended: {now()}: {reason}"))


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", type=pathlib.Path)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("append", parents=[common])
    a.add_argument("scope")
    a.add_argument("event")
    e = sub.add_parser("end", parents=[common])
    e.add_argument("reason")
    args = p.parse_args(argv)
    workspace = args.workspace or board.find_workspace()
    try:
        if args.command == "append":
            append(workspace, args.scope, args.event)
        else:
            end(workspace, args.reason)
    except NoGrant as err:
        sys.stderr.write(f"grant: {err}\n")
        return 3
    except ValueError as err:
        sys.stderr.write(f"grant: {err}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
