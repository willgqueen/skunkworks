"""Track a local-config item's changes: what the user approves, as exact text before and after.

Usage:
    python3 -I scripts/local_config.py plan <project> <id> < CHANGE.json
        store one change under the next number, or print `refused: <where>: <why>` on stderr, storing nothing, exit 1
    python3 -I scripts/local_config.py show <project> <id>
        print each change as `change <n>: <what> at <where> via <how>` and its diff
    python3 -I scripts/local_config.py drop <project> <id> <n>
        remove a change that isn't in place; numbers are never reused
    --workspace <path>    use another workspace (tests)

CHANGE.json is one object:
    {"kind": "edit", "path": P, "old": TEXT, "new": TEXT}      also "executable": true or false
    {"kind": "create", "path": P, "new": TEXT}                 also "executable": true
    {"kind": "delete", "path": P, "old": TEXT}
    {"kind": "executable", "path": P, "executable": true or false}
    {"kind": "mcp", "name": N, "scope": "local" or "user", "before": ENTRY or null, "after": ENTRY or null}

The changes are kept in the item's folder, in local-config/changes.json. The script never writes a local-config file.
Which items and paths it takes, and the credentials it refuses, are docs/criteria.md#building-blocks' *Local-config
item* and *Local config*. A refusal never shows a file's content or the change's text.
"""
import argparse
import contextlib
import difflib
import fcntl
import fnmatch
import json
import os
import pathlib
import re
import shlex
import stat
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import common  # noqa: E402
from ledger import SECRETS  # noqa: E402

# kind: (required keys, optional keys)
FIELDS = {"edit": (("path", "old", "new"), ("executable",)), "create": (("path", "new"), ("executable",)),
          "delete": (("path", "old"), ()), "executable": (("path", "executable"), ()),
          "mcp": (("name", "scope", "before", "after"), ())}
TYPES = {"executable": bool, "before": (dict, type(None)), "after": (dict, type(None))}
CREDENTIAL_NAME = re.compile(r"^\.env|\.(?:pem|key)$|^id_|token|secret|credential", re.I)
SECRET_TEXT = "holds text that looks like a secret"
ENV_KEY = re.compile(r"""(?<![\w.-])(["']?)(?:env|headers)\1[ \t]*:""", re.I)
EMPTY_YAML = re.compile(r"""(?:\{\s*\}|\[\s*\]|null|~|""|'')\s*(?:$|[,}\]])""")


class Refused(Exception):
    pass


class Misfit(Exception):
    pass


def item_folder(workspace, project, item_id):
    ref = f"{project}/{item_id}"
    if not (re.fullmatch(r"[\w.-]+", project) and item_id.isdigit()):
        raise Refused(f"{ref}: bad item")
    paths = sorted(common.project_dir(workspace, project).glob(f"items/{common.pad(item_id)}-*/item.md"))
    if not paths:
        raise Refused(f"{ref}: no open item")
    try:
        meta, _ = board.parse_item(paths[0])
    except (ValueError, OSError) as err:
        raise Refused(f"{ref}: item.md: {err}")
    if not board.local_config(meta):
        raise Refused(f"{ref}: not a local-config item: a feature or task with `repos: []`")
    return paths[0].parent


def below(path, root):
    """path's parts under root, by whatever symlinks the path reaches it, or None."""
    for parent in path.parents:
        with contextlib.suppress(OSError):
            if parent.samefile(root):
                return path.relative_to(parent).parts
    return None


def path_problem(path, workspace):
    """Why a change may not touch this path, or None."""
    home = below(path, pathlib.Path.home()) or ()
    inside = home[1:] if home[:1] == (".claude",) else path.parts[-1:]
    if any(CREDENTIAL_NAME.search(name) for name in inside):
        return "named like a credential file; change it yourself"
    if home == (".claude.json",):
        return "changes only through `claude mcp`: plan an mcp change"
    if below(path, workspace.parent) == (".claude", "settings.local.json"):
        return None
    if home[:1] == (".claude",) and (len(home) > 2 and home[1] in ("skunkworks", "agents")
                                     or len(home) == 2 and fnmatch.fnmatchcase(home[1], "settings*.json")):
        return None
    for folder in (path, *path.parents):
        if os.path.lexists(folder / ".git"):
            return "in a repo: put the repo in `repos:`"
        with contextlib.suppress(OSError):
            if folder.samefile(workspace):
                return "in the workspace: change it in an ordinary task"
    return "not local config"


def locate(given, workspace):
    """The file a path names, with symlinks resolved; refused unless it's local config both as given and resolved."""
    if SECRETS.search(given):
        raise Refused(f"the path: {SECRET_TEXT}")
    if not given.isprintable():
        raise Refused("the path: holds unprintable characters")
    path = pathlib.Path(os.path.normpath(pathlib.Path.home() / given[2:] if given.startswith("~/") else given))
    if not path.is_absolute():
        raise Refused(f"{given}: not an absolute or ~/ path")
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        raise Refused(f"{given}: can't be resolved")
    problems = [p for p in (path_problem(path, workspace), path_problem(resolved, workspace)) if p]
    if problems:
        raise Refused(f"{given}: {next((p for p in problems if p != 'not local config'), problems[0])}")
    return resolved


def json_secret(value):
    """Why JSON parsed with objects as lists of (key, value) holds a secret, or None."""
    if isinstance(value, tuple):
        key, inner = value
        if key.lower() in ("env", "headers") and inner not in (None, "", []):
            return f"holds an `{key.lower()}` value"
        return json_secret(f"{key}: {inner}" if isinstance(inner, str) else inner)
    if isinstance(value, list):
        return next(filter(None, map(json_secret, value)), None)
    return SECRET_TEXT if isinstance(value, str) and SECRETS.search(value) else None


def frontmatter_secret(text):
    """Why a Markdown file's frontmatter holds a secret, or None. What it can't read as empty counts as a value."""
    text = text.lstrip("\ufeff")
    if not text.startswith("---"):
        return None
    lines = (common.frontmatter(text, close=r"[ \t]*(?:\n|\Z)")[0] or text).splitlines()
    for i, line in enumerate(lines):
        for m in ENV_KEY.finditer(line):
            value = re.sub(r"(?:^|\s)#.*", "", line[m.end():]).strip()
            if not value:
                nested = next((l for l in lines[i + 1:] if l.strip() and not l.lstrip().startswith("#")), "")
                indent = len(nested) - len(nested.lstrip())
                if indent < m.start() or indent == m.start() and not nested.lstrip().startswith("-"):
                    continue
            elif EMPTY_YAML.match(value):
                continue
            return "holds an `env` or `headers` value"
    return None


def content_problem(text, suffix):
    if SECRETS.search(text):
        return SECRET_TEXT
    try:
        if problem := json_secret(json.loads(text, object_pairs_hook=list)):
            return problem
    except (ValueError, RecursionError):
        if suffix == ".json":
            return "doesn't parse as JSON"
    return frontmatter_secret(text) if suffix in (".md", ".markdown") else None


def check(change, state, when=""):
    """Refuse a file or MCP entry that holds a secret."""
    if change["kind"] == "mcp":
        text, suffix = None if state is None else entry_text(state), ".json"
    else:
        text, suffix = state[0], pathlib.Path(change["path"]).suffix.lower()
    problem = text is not None and content_problem(text, suffix)
    if problem:
        raise Refused(f"{label(change)}: {problem}{when}; change it yourself")


def entry_text(entry):
    return json.dumps(entry, indent=2, sort_keys=True) + "\n"


def read_file(path):
    try:
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode):
            raise Refused(f"{path}: not a regular file")
        return path.read_bytes().decode(), bool(mode & stat.S_IXUSR)
    except FileNotFoundError:
        return None, False
    except UnicodeDecodeError:
        raise Refused(f"{path}: not UTF-8 text") from None
    except OSError as err:
        raise Refused(f"{path}: can't be read ({err.strerror})")


def read_entry(name, scope, workspace):
    text, _ = read_file(pathlib.Path.home() / ".claude.json")
    keys = ["mcpServers", name] if scope == "user" else ["projects", str(workspace.parent), "mcpServers", name]
    try:
        value = json.loads(text) if text is not None else {}
    except (ValueError, RecursionError):
        raise Refused("~/.claude.json: doesn't parse as JSON") from None
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    if not isinstance(value, (dict, type(None))):
        raise Refused(f"~/.claude.json: MCP server {name} ({scope} scope) isn't an object")
    return value


def live(change, workspace):
    """The target's state now: (text or None, executable) for a file, the entry or None for an MCP server. Refused if
    a change may not touch it."""
    if change["kind"] == "mcp":
        state = read_entry(change["name"], change["scope"], workspace)
    else:
        state = read_file(locate(change["path"], workspace))
    check(change, state)
    return state


def move(change, state, back=False):
    """The state with the change made, or reversed with `back`. Raises Misfit when its text isn't there to change."""
    before, after = ("after", "before") if back else ("before", "after")
    if change["kind"] == "mcp":
        if entry_text(state) != entry_text(change[before]):
            raise Misfit(f"the server's entry isn't the change's `{before}`")
        return change[after]
    text, executable = state
    old, new = change.get("old"), change.get("new")
    if back:
        old, new = new, old
    if "executable" in change:
        if executable != (change["executable"] == back):
            raise Misfit("the file is already " + ("executable" if executable else "not executable"))
        executable = not executable
    if change["kind"] in ("create", "delete"):
        if text != old:
            raise Misfit("the file exists" if old is None else "the file doesn't exist" if text is None else
                         "the file's content isn't exactly the change's")
        text = new
    elif text is None:
        raise Misfit("the file doesn't exist")
    elif change["kind"] == "edit":
        at = text.find(old)
        if at < 0:
            raise Misfit("the text to change isn't there")
        if at != text.rfind(old):
            raise Misfit("the text to change is there more than once: give more context")
        text = text[:at] + new + text[at + len(old):]
    return text, executable


def in_place(change, state):
    """Whether the change is made in this state, which has the item's later changes reversed."""
    try:
        move(change, state, back=True)
    except Misfit:
        return False
    if change["kind"] != "edit":
        return True
    text, old, new = state[0], change["old"], change["new"]
    start = text.find(new)
    at = text.find(old)
    while at >= 0:
        if at < start or at + len(old) > start + len(new):
            return False
        at = text.find(old, at + 1)
    return True


def fit(change, state):
    """The state after the change, which must be reversible and recognisable as made."""
    after = move(change, state)
    if not in_place(change, after) or move(change, after, back=True) != state:
        raise Misfit("the new text couldn't be told apart from the rest of the file: give more context")
    return after


def target(change):
    return (change["scope"], change["name"]) if change["kind"] == "mcp" else change["path"]


def pending(changes, state):
    """The changes, all to one target in this live state, that aren't in place yet, oldest first."""
    found = []
    for change in reversed(changes):
        if change["state"] == "planned":
            found.insert(0, change)
        elif in_place(change, state):
            state = move(change, state, back=True)
        elif change["state"] == "begun":
            found.insert(0, change)
    return found


@contextlib.contextmanager
def locked(folder):
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def load(folder):
    path = folder / "local-config/changes.json"
    try:
        return json.loads(path.read_text()) if path.exists() else {"next": 1, "changes": []}
    except (OSError, ValueError):
        raise Refused(f"{path}: can't be read") from None


def save(folder, record):
    path = folder / "local-config/changes.json"
    path.parent.mkdir(exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(json.dumps(record, indent=2) + "\n")
        os.replace(tmp.name, path)
    except BaseException:
        os.unlink(tmp.name)
        raise


def what(change):
    kind = change["kind"]
    if kind == "mcp":
        verb = "add" if change["before"] is None else "remove" if change["after"] is None else "replace"
        return f"{verb} MCP server {change['name']}"
    bit = "make executable" if change.get("executable") else "make not executable"
    if kind == "executable":
        return bit
    return f"{kind} and {bit}" if "executable" in change and kind != "delete" else kind


def where(change):
    return f"~/.claude.json ({change['scope']} scope)" if change["kind"] == "mcp" else change["path"]


def label(change):
    return f"MCP server {change['name']} in {where(change)}" if change["kind"] == "mcp" else where(change)


def how(change, workspace):
    if change["kind"] == "mcp":
        flags = ["--scope", change["scope"], change["name"]]
        steps = [["claude", "mcp", "remove", *flags]] if change["before"] is not None else []
        if change["after"] is not None:
            steps.append(["claude", "mcp", "add-json", *flags, json.dumps(change["after"])])
        if change["scope"] == "local":
            steps.insert(0, ["cd", str(workspace.parent)])
        return "`" + " && ".join(map(shlex.join, steps)) + "`"
    if change["kind"] == "delete":
        return f"`{shlex.join(['rm', change['path']])}`"
    steps = {"edit": ["the Edit tool"], "create": ["the Write tool"]}.get(change["kind"], [])
    if "executable" in change:
        steps.append(f"`{shlex.join(['chmod', '+x' if change['executable'] else '-x', change['path']])}`")
    return ", then ".join(steps)


def diff(old, new):
    """Every line of both texts, marked as in a unified diff."""
    old, new = (re.findall(r"[^\n]*\n|[^\n]+", text or "") for text in (old, new))
    lines = list(difflib.unified_diff(old, new, n=len(old) + len(new)))[3:]
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end\n" for line in lines)


def visible(text):
    """text with characters that could hide or disguise part of it on screen escaped."""
    return "".join(c if c.isprintable() or c in "\n\t" else c.encode("unicode_escape").decode() for c in text)


def render(change, workspace):
    state = "" if change["state"] == "planned" else f" [{change['state']}]"
    head = f"change {change['n']}: {what(change)} at {where(change)} via {how(change, workspace)}{state}\n"
    if change["kind"] == "mcp":
        return head + diff(*(None if e is None else entry_text(e) for e in (change["before"], change["after"])))
    body = diff(change.get("old"), change.get("new"))
    return head + (visible(body) or ("" if change["kind"] == "executable" else "(an empty file)\n"))


def read_change(data):
    """The change on stdin, checked for shape. Messages never quote it: it may hold a secret."""
    try:
        change = json.loads(data)
    except (ValueError, RecursionError):
        raise Refused("stdin: not valid JSON") from None
    kind = change.get("kind") if isinstance(change, dict) else None
    if not isinstance(kind, str) or kind not in FIELDS:
        raise Refused(f"stdin: not an object whose `kind` is one of {', '.join(FIELDS)}")
    required, optional = FIELDS[kind]
    if not set(required) <= set(change) - {"kind"} <= {*required, *optional}:
        also = f", and optionally {', '.join(optional)}" if optional else ""
        raise Refused(f"stdin: this kind of change takes {', '.join(required)}{also}")
    for key in {*change} - {"kind"}:
        if not isinstance(change[key], TYPES.get(key, str)):
            raise Refused(f"stdin: `{key}` has the wrong type")
        if isinstance(change[key], str) and re.search("[\ud800-\udfff]", change[key]):
            raise Refused(f"stdin: `{key}` isn't valid Unicode")
    if kind == "mcp":
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", change["name"]) or SECRETS.search(change["name"]):
            raise Refused("stdin: `name` isn't an MCP server name (letters, digits, - and _)")
        if change["scope"] == "project":
            raise Refused(f"MCP server {change['name']}: project scope writes the repo's .mcp.json: "
                          "put the repo in `repos:`")
        if change["scope"] not in ("local", "user"):
            raise Refused("stdin: `scope` is local or user")
    old, new = ("before", "after") if kind == "mcp" else ("old", "new")
    if kind in ("edit", "mcp") and entry_text(change[old]) == entry_text(change[new]):
        raise Refused(f"stdin: `{old}` and `{new}` are the same")
    return change


def plan(folder, workspace, data):
    change = read_change(data)
    if change["kind"] != "mcp":
        change["path"] = str(locate(change["path"], workspace))
    record = load(folder)
    state = live(change, workspace)
    for earlier in pending([c for c in record["changes"] if target(c) == target(change)], state):
        try:
            state = fit(earlier, state)
        except Misfit as err:
            raise Refused(f"{label(change)}: change {earlier['n']} no longer fits: {err}")
    if change["kind"] == "delete" and state[1]:
        change["executable"] = False  # so that reversing it restores the bit
    try:
        after = fit(change, state)
    except Misfit as err:
        raise Refused(f"{label(change)}: {err}")
    check(change, state)
    check(change, after, " after the change")
    change = {"n": record["next"], "state": "planned", **change}
    save(folder, {"next": record["next"] + 1, "changes": [*record["changes"], change]})
    return f"change {change['n']} planned: {what(change)} at {where(change)}\n"


def show(folder, workspace):
    return "\n".join(render(c, workspace) for c in load(folder)["changes"]) or "no changes planned\n"


def drop(folder, workspace, n):
    record = load(folder)
    change = next((c for c in record["changes"] if c["n"] == n), None)
    if not change:
        raise Refused(f"change {n}: no such change")
    if change["state"] == "made":
        raise Refused(f"change {n}: already made: plan a change that reverses it")
    same = [c for c in record["changes"] if target(c) == target(change)]
    if change["state"] == "begun" or same[-1] is not change:
        state = live(change, workspace)
        waiting = pending(same, state)
        if change not in waiting:
            raise Refused(f"change {n}: already in place")
        for other in (c for c in waiting if c is not change):
            try:
                state = fit(other, state)
            except Misfit:
                raise Refused(f"change {n}: change {other['n']} wouldn't fit without it: drop that first")
    save(folder, {**record, "changes": [c for c in record["changes"] if c is not change]})
    return f"change {n} dropped\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "show", "drop"):
        command = sub.add_parser(name)
        command.add_argument("project")
        command.add_argument("id")
        if name == "drop":
            command.add_argument("n", type=int)
        command.add_argument("--workspace", type=pathlib.Path, default=board.find_workspace())
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    try:
        folder = item_folder(workspace, args.project, args.id)
        data = sys.stdin.buffer.read() if args.cmd == "plan" else None
        with locked(folder):
            print({"plan": lambda: plan(folder, workspace, data), "show": lambda: show(folder, workspace),
                   "drop": lambda: drop(folder, workspace, args.n)}[args.cmd](), end="")
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
