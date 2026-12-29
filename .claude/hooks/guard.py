"""Guard for subagent tool calls (docs/agents.md#safety-subagents-cant-act-outward).

Reads a PreToolUse payload on stdin. Exit 0 allows, exit 2 blocks (reason on
stderr). Only called for payloads with an agent_id; any error blocks.
Built-in tools pass when in CHECKED, subject to its rules, or UNCHECKED.
MCP tools pass when listed in the committed mcp-allow.txt or in the local
~/.claude/skunkworks/mcp-allow/<agent_type>.txt (a missing file is ignored).
"""
import glob
import json
import os
import re
import shlex
import sys

ALLOW_FILE = os.environ.get("GUARD_MCP_ALLOW") or os.path.join(os.path.dirname(__file__), "mcp-allow.txt")
LOCAL_ALLOW_DIR = os.environ.get("GUARD_MCP_ALLOW_LOCAL") or os.path.expanduser("~/.claude/skunkworks/mcp-allow")
LIVE_ROOT = os.path.normcase(os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())).lower()


def forms(path):
    """A path unresolved (absolute, normalized) and with symlinks resolved."""
    return {os.path.normcase(p).lower() for p in (os.path.abspath(path), os.path.realpath(path))}


HOME = os.path.expanduser("~")
CLAUDE_DIR, USER_FILES = forms(f"{HOME}/.claude"), forms(f"{HOME}/.claude.json")
OVERLAYS = (f"{HOME}/.claude/skunkworks", f"{HOME}/.claude/agents", LOCAL_ALLOW_DIR)
USER_DIRS = set().union(*map(forms, OVERLAYS))
for _file in glob.glob(f"{HOME}/.claude/settings*.json"):
    USER_FILES |= forms(_file)
for _root in OVERLAYS:  # so symlink targets are protected too
    for _base, _dirs, _files in os.walk(_root):
        for _name in _dirs + _files:
            USER_DIRS |= forms(os.path.join(_base, _name))
CHECKED = {"Bash", "Read", "Grep", "Glob", "Edit", "Write", "MultiEdit", "NotebookEdit", "NotebookRead"}
UNCHECKED = {"SubagentHandback", "ToolSearch", "TodoWrite", "LSP", "SendMessage", "WebFetch", "WebSearch"}
NETWORK = {"curl", "wget", "ssh", "scp", "sftp", "rsync", "nc", "ncat", "netcat", "telnet", "ftp", "socat"}
WRAPPERS = {"env", "command", "exec", "nohup", "time", "sudo", "nice", "timeout", "xargs", "stdbuf"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "eval"}
WRITERS = {"tee", "cp", "mv", "rm", "chmod", "chown", "ln", "install", "truncate", "dd", "touch", "mkdir", "rmdir"}
GIT_OUTWARD = {"push", "merge", "pull", "send-pack"}
GUARDED_MSG = ("the guard, settings, agents, git config and the user-level ~/.claude, ~/.claude/skunkworks, "
               "~/.claude/agents, ~/.claude/settings*.json and ~/.claude.json are main-session only.")
GH_READ = {"pr": {"view", "diff", "checks", "list", "status"}, "issue": {"view", "list", "status"},
           "run": {"view", "list"}, "workflow": {"view", "list"}, "repo": {"view"},
           "release": {"view", "list"}, "search": None, "status": None}


class Blocked(Exception):
    pass


def is_secret(text):
    """A .env-style credential file (.env, .env.local, …), except the committed example."""
    name = os.path.basename(str(text).rstrip("/")).lower()
    return name.startswith(".env") and not name.endswith(".example")


def guarded(path, cwd):
    """The live checkout's guard, settings and agents, the user's local overlays, and any repo's git config or hooks.
    Every form counts: as written or env-expanded, each unresolved or resolved."""
    text = str(path)
    found = set().union(*(forms(os.path.join(cwd, os.path.expanduser(t))) for t in (text, os.path.expandvars(text))))
    return any(user_guarded(f) or re.search(r"/\.git/(config|hooks/)", f + "/")
               or f.startswith(LIVE_ROOT + "/.claude/")
               and re.match(r"(hooks|agents)/|settings[^/]*\.json$", f[len(LIVE_ROOT) + 9:]) for f in found)


def user_guarded(full):
    """~/.claude itself, its skunkworks and agents, settings files and ~/.claude.json, resolved or not."""
    return (full in CLAUDE_DIR | USER_FILES or any(full == d or full.startswith(d + "/") for d in USER_DIRS)
            or any(full.startswith(c + "/") and re.fullmatch(r"settings[^/]*\.json", full[len(c) + 1:]) for c in CLAUDE_DIR))


def check_tool(tool, args, cwd):
    paths = [str(args.get(k) or "") for k in ("file_path", "path", "notebook_path", "glob")]
    if tool == "Glob":
        paths.append(str(args.get("pattern") or ""))
    if tool in ("Read", "Grep", "Glob", "NotebookRead") and any(is_secret(p) or re.search(r"(^|/)\.e[\w*?\[\]{}]*$", p.lower())
                                                               for p in paths if p):
        raise Blocked(".env files hold credentials and are main-session only.")
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = args.get("file_path") or args.get("notebook_path") or ""
        if guarded(path, cwd):
            raise Blocked(GUARDED_MSG)


def commands(text):
    """Split a shell string into simple commands (token lists), recursing into $(…), `…` and -c strings.
    Heredoc bodies are data, so they're dropped before parsing."""
    text = re.sub(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n\s*\2\s*(?=\n|$)", r"\3", text, flags=re.S)
    for inner in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", text):
        yield from commands(inner[0] or inner[1])
    lexer = shlex.shlex(text.replace("\\\n", " ").replace("\n", ";"), posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    current = []
    for token in lexer:
        if token and set(token) <= set(";&|()"):
            if current:
                yield current
            current = []
        else:
            current.append(token)
    if current:
        yield current


def check_command(tokens, cwd):
    while tokens and (re.match(r"^\w+=", tokens[0]) or os.path.basename(tokens[0]) in WRAPPERS):
        if tokens[0].upper().startswith("GIT_CONFIG"):
            raise Blocked("git config overrides are main-session only.")
        tokens = tokens[1:]
        while tokens and tokens[0].startswith("-") and os.path.basename(tokens[0]) not in WRAPPERS:
            tokens = tokens[1:]
    if not tokens:
        return
    prog, args = os.path.basename(tokens[0]).lower(), tokens[1:]
    if prog in SHELLS:
        for i, a in enumerate(args):
            if a == "-c" and i + 1 < len(args) or prog == "eval":
                for cmd in commands(" ".join(args[i + 1:] if a == "-c" else args)):
                    check_command(cmd, cwd)
                break
    if prog == "with-env.sh":
        raise Blocked("with-env.sh loads credentials and is main-session only.")
    script = next((i for i, t in enumerate(tokens) if os.path.basename(t).lower() == "review_status.py"), None)
    if script is not None and "post" in tokens[script + 1:]:
        raise Blocked("review_status.py post is main-session only (it writes a commit status to GitHub).")
    if prog in NETWORK:
        raise Blocked(f"{prog} is main-session only (network).")
    if prog == "git":
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] in ("-c", "-C", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(args):
                if args[i] == "-c" and "alias." in args[i + 1].lower():
                    raise Blocked("git aliases are main-session only.")
                i += 1
            elif "alias." in args[i].lower():
                raise Blocked("git aliases are main-session only.")
            i += 1
        sub = args[i].lower() if i < len(args) else ""
        if sub in GIT_OUTWARD or (sub == "config" and any("alias." in a.lower() for a in args)):
            raise Blocked(f"git {sub} is reserved for the main session.")
    if prog == "gh":
        rest = args
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-R", "--repo", "--hostname") else rest[1:]
        group = rest[0] if rest else ""
        if group == "api":
            joined = " ".join(rest[1:])
            if re.search(r"(?:^|\s)(?:-[fF]|--field|--raw-field|--input)", joined) or "graphql" in joined or \
                    re.search(r"(?:-X|--method)[\s=]*(?!get\b)\w", joined, re.I):
                raise Blocked("only GET gh api calls are allowed for subagents.")
        elif group not in GH_READ or (GH_READ[group] is not None and (len(rest) < 2 or rest[1] not in GH_READ[group])):
            raise Blocked(f"gh {' '.join(rest[:2])} is main-session only; subagents may only read.")
    if any(is_secret(a) for a in args):
        raise Blocked(".env files hold credentials and are main-session only.")
    targets = [args[i + 1] for i, a in enumerate(args[:-1]) if a in (">", ">>")]
    if prog in WRITERS or prog in ("sed", "perl") and any(a.startswith("-i") for a in args):
        targets += [a for a in args if not a.startswith("-")]
    if any(guarded(t, cwd) for t in targets):
        raise Blocked(GUARDED_MSG)


def main():
    data = json.load(sys.stdin)
    if not isinstance(data, dict):
        raise Blocked("guard hook got unexpected input.")
    if not data.get("agent_id"):
        return 0
    tool = data.get("tool_name")
    if not tool or not isinstance(tool, str):
        tool = "a call without a tool name"
    args = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    if not isinstance(args, dict):
        raise Blocked("guard hook got unexpected tool input.")
    if tool.startswith("mcp__"):
        agent_type = data.get("agent_type")
        local = isinstance(agent_type, str) and re.fullmatch(r"[A-Za-z0-9_-]+", agent_type)
        allowed = set()
        for path in [ALLOW_FILE] + ([os.path.join(LOCAL_ALLOW_DIR, agent_type + ".txt")] if local else []):
            try:
                allowed |= {l.strip() for l in open(path).read().splitlines() if l.strip() and not l.startswith("#")}
            except OSError:
                pass
        if tool not in allowed:
            raise Blocked(f"{tool} is not in .claude/hooks/mcp-allow.txt or the local list for "
                          f"{agent_type if local else 'this agent'}; MCP tools are main-session only unless allowlisted.")
        return 0
    if tool not in CHECKED | UNCHECKED:
        raise Blocked(f"{tool} is main-session only; the tools subagents may use are in docs/agents.md "
                      "(Safety: subagents can't act outward).")
    check_tool(tool, args, cwd)
    if tool == "Bash":
        command = args.get("command") or ""
        if not isinstance(command, str):
            raise Blocked("guard hook got an unexpected command.")
        for cmd in commands(command):
            check_command(cmd, cwd)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Blocked as err:
        sys.stderr.write(f"Blocked: {err}\n")
        sys.exit(2)
    except Exception as err:
        sys.stderr.write(f"Blocked: guard hook error ({type(err).__name__}).\n")
        sys.exit(2)
