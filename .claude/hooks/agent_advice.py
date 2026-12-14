"""Advisory PreToolUse hook on agent launches (docs/agents.md#reminders-on-agent-launches).

Reads the payload on stdin and prints additionalContext reminders; never a permission decision.
Subagent calls, and any error, give no output and exit 0.
"""
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import board
except Exception:
    board = None

POLICY = "docs/criteria.md#agents-and-parallelism"


def custom_agents(root=ROOT):
    """name -> frontmatter model, for .claude/agents/*.md."""
    found = {}
    for path in sorted((root / ".claude/agents").glob("*.md")):
        m = re.match(r"^---\n(.*?)\n---\n", path.read_text(), re.S)
        meta = dict(re.findall(r"^(\w+):\s*(.*?)\s*$", m.group(1), re.M)) if m else {}
        if meta.get("name"):
            found[meta["name"]] = meta.get("model", "")
    return found


def builtin_agents(root=ROOT):
    """The `built-in` rows of docs/agents.md's roster table."""
    rows = [[c.strip() for c in line.strip().strip("|").split("|")]
            for line in (root / "docs/agents.md").read_text().splitlines() if line.startswith("|")]
    return {re.sub(r"^\[([^\]]+)\].*", r"\1", r[0]) for r in rows if len(r) > 1 and r[1] == "built-in"}


def items(workspace, prompt):
    """Metadata of the open items the prompt names, by item folder or by the worktree in deliver.md's Plan."""
    folders = set(re.findall(r"projects/([\w.-]+)/items/(\d{3})-", prompt))
    found = []
    for path in board.item_paths(workspace, archived=False):
        try:
            meta, _ = board.parse_item(path)
        except ValueError:
            continue
        if meta["status"] in ("done", "dropped"):
            continue
        named = (path.parts[-4], path.parent.name[:3]) in folders
        deliver = path.parent / "deliver.md"
        if not named and deliver.exists():
            plan = re.search(r"^## Plan\n(.*?)(?=^## |\Z)", deliver.read_text(), re.M | re.S)
            tree = plan and re.search(r"^- \*\*Worktree:\*\* `?([^`\s]+)", plan.group(1), re.M)
            named = bool(tree) and re.search(r"(?<![\w.-])" + re.escape(tree.group(1)) + r"(?![\w-]|\.[\w-])", prompt)
        if named:
            found.append((f"{path.parts[-4]}/{meta['id']}", meta))
    return found


def advice(data, workspace, home):
    if data.get("agent_id") or data.get("tool_name") not in ("Agent", "Task"):
        return []
    args = data.get("tool_input") or {}
    kind, model, prompt = (str(args.get(k) or "") for k in ("subagent_type", "model", "prompt"))
    kind = kind or "general-purpose"
    custom = custom_agents()
    notes = []
    if kind in custom and custom[kind] != "opus" and model != "opus":
        hits = [ref for ref, meta in items(workspace, prompt) if meta["size"] == "L" or board.item_risk(meta)]
        if hits:
            notes.append(f"Model policy ({POLICY}): {', '.join(hits)} is L or a risk area; pass model: opus to {kind}.")
    user_scope = re.fullmatch(r"[\w-]+", kind) and (pathlib.Path(home) / ".claude/agents" / f"{kind}.md").is_file()
    if kind not in custom and kind not in builtin_agents() and not user_scope:
        notes.append(f"Roster rule ({POLICY}): skills spawn only roster agents (docs/agents.md); {kind} isn't one.")
    return notes


def main():
    if board is None:
        return
    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict) or data.get("agent_id"):
        return
    notes = advice(data, board.find_workspace(board.ROOT), os.path.expanduser("~"))
    if notes:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n".join(notes)}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
