"""PreToolUse hook on agent launches (docs/agents.md#reminders-on-agent-launches).

Reads the payload on stdin; denies model-policy slips and prints other notes as additionalContext reminders.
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
MODEL_NOTE = "Model policy"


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
        project, item_id = board.item_ref(path)
        named = (project, item_id[:3]) in folders
        tree = None if named else board.deliver_plan(path.parent)[1]
        if tree:
            named = re.search(r"(?<![\w.-])" + re.escape(tree) + r"(?![\w-]|\.[\w-])", prompt)
        if named:
            found.append((f"{project}/{meta['id']}", meta))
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
            notes.append(f"{MODEL_NOTE} ({POLICY}): {', '.join(hits)} is L or a risk area; pass model: opus to {kind}.")
    user_scope = re.fullmatch(r"[\w-]+", kind) and (pathlib.Path(home) / ".claude/agents" / f"{kind}.md").is_file()
    if kind not in custom and kind not in builtin_agents() and not user_scope:
        notes.append(f"Roster rule ({POLICY}): skills spawn only roster agents (docs/agents.md); {kind} isn't one.")
    return notes


def split(notes):
    """(the model-policy note or None, the other notes)."""
    model = [n for n in notes if n.startswith(MODEL_NOTE)]
    return (model[0] if model else None), [n for n in notes if not n.startswith(MODEL_NOTE)]


def main():
    if board is None:
        return
    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict) or data.get("agent_id"):
        return
    model, rest = split(advice(data, board.find_workspace(board.ROOT), os.path.expanduser("~")))
    out = {"hookEventName": "PreToolUse"}
    if model:
        out.update(permissionDecision="deny", permissionDecisionReason=model)
    if rest:
        out["additionalContext"] = "\n".join(rest)
    if len(out) > 1:
        print(json.dumps({"hookSpecificOutput": out}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
