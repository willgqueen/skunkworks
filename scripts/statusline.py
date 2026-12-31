"""Claude Code status line: context fill, the skunkworks project's mode (plus `grant` while an active grant that
hasn't lapsed holds it), and a hand-off nudge at the fill threshold. Each run is the session board's heartbeat
(sessions.beat).

The threshold is the fill trigger in docs/criteria.md (Context, Hand off bullet).
Never fails: unknown or malformed input still prints a line and exits 0.

Usage (reads the status line JSON on stdin):
    python3 -I scripts/statusline.py
"""
import json
import math
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CRITERIA = ROOT / "docs/criteria.md"
FILL = re.compile(r"context fill\b[^*]*?reaches \*\*(\d+)%\*\*")
NUDGE = "tell Claude to hand off at the next gate"
PROJECT = "skunkworks"
sys.path.insert(0, str(ROOT / "scripts"))


def fill_threshold(criteria=CRITERIA):
    """The fill percentage from criteria.md, or None if it can't be read."""
    try:
        match = FILL.search(criteria.read_text())
    except (OSError, UnicodeDecodeError):
        return None
    return int(match.group(1)) if match else None


def used_percentage(raw):
    """The context fill as a rounded int from the status line JSON, or None."""
    try:
        value = json.loads(raw)["context_window"]["used_percentage"]
    except (ValueError, TypeError, KeyError):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(value)


def mode(workspace=None):
    """` · <mode>` for the skunkworks project, plus ` · grant` while an active grant that hasn't lapsed holds it; ""
    on any error."""
    try:
        import board
        import common
        import runs
        workspace = workspace or board.find_workspace()
        if not common.project_dir(workspace, PROJECT).is_dir():
            return ""
        active = runs.grants(workspace)
        run = runs.holding(active, PROJECT)
        live = run and not runs.lapsed(run)
        return f" · {runs.project_policy(workspace, PROJECT, active=active)['mode']}" + (" · grant" if live else "")
    except Exception:
        return ""


def heartbeat(raw, workspace=None):
    """Write this session's beat from the status line JSON; any failure is ignored."""
    try:
        import sessions
        data = json.loads(raw)
        name = data.get("session_name")
        sessions.beat(data["session_id"], name if isinstance(name, str) else None, workspace=workspace)
    except Exception:
        pass


def render(percent, threshold, suffix=""):
    if percent is None:
        return "context -" + suffix
    line = f"context {percent}%{suffix}"
    if threshold is not None and percent >= threshold:
        line += f" | \033[33m{NUDGE}\033[0m"
    return line


def main():
    try:
        raw = sys.stdin.read()
    except (OSError, UnicodeDecodeError):
        raw = ""
    heartbeat(raw)
    print(render(used_percentage(raw), fill_threshold(), mode()))


if __name__ == "__main__":
    main()
