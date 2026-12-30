"""Track a local-config item's changes as exact text before and after: what the user approves, whether it's in place,
and how to undo it without touching anyone else's edits.

Usage:
    python3 -I scripts/local_config.py plan <project> <id> < CHANGE.json
        store one change under the next number, or print `refused: <where>: <why>` on stderr, storing nothing, exit 1
    python3 -I scripts/local_config.py show <project> <id>
        print each change as `change <n>: <what> at <where> via <how>` and its diff
    python3 -I scripts/local_config.py drop <project> <id> <n> [--keep-others]
        remove a change that isn't in place; numbers are never reused. A begun one stops while its target differs from
        what `begin` saw; --keep-others accepts the difference as someone else's
    python3 -I scripts/local_config.py begin <project> <id> <n>
        before making a change: needs item.md's log line `host change approved: change <n>: ...`, checks that the change
        still fits and saves the target's prior state, once per target. Safe to repeat
    python3 -I scripts/local_config.py end <project> <id> <n> [--keep-others]
        after making it: check that it's in place and that nothing else differs from what `begin` saw.
        --keep-others accepts and records another difference
    python3 -I scripts/local_config.py status <project> <id>
        check that every made change is still in place; print the change id, which a review verdict names, and any other
        difference since the last `end`
    python3 -I scripts/local_config.py review <project> <id> --out <folder>
        check like `status`, then write what a review reads to a folder that holds none yet, and print the change id and
        the scope: the changes after the last passed or failed verdict in item.md's log, or all when there's none or
        its id isn't one of this item's. In the folder: manifest.txt (one name per changed target: a file's path, or
        mcp/<scope>/<server>.json), before/<name> and after/<name> (no copy where the target doesn't exist) and
        diff.txt. `before` is the live state without the changes in scope, so others' edits are on both sides
    python3 -I scripts/local_config.py undo <project> <id>
        print each changed target's prior state and the command, run in the item's folder, that removes only the item's
        changes; where there's none, how to restore the prior state, exit 1
    --workspace <path>    use another workspace (tests)

CHANGE.json is one object:
    {"kind": "edit", "path": P, "old": TEXT, "new": TEXT}      also "executable": true or false
    {"kind": "create", "path": P, "new": TEXT}                 also "executable": true
    {"kind": "delete", "path": P, "old": TEXT}
    {"kind": "executable", "path": P, "executable": true or false}
    {"kind": "mcp", "name": N, "scope": "local" or "user", "before": ENTRY or null, "after": ENTRY or null}

A check that fails prints `stopped: <what>: <why>` and the difference, exit 1.

In the item's folder, local-config/ holds changes.json (the changes in the order made, then the planned ones, and each
target's prior and last seen state), before/ (saved copies) and undo/ (what the undo commands read). The script never
writes a local-config file and never copies ~/.claude.json, only the named server's entry.
Which items and paths it takes, and the credentials it refuses, are docs/criteria.md#building-blocks' *Local-config
item* and *Local config*. A refusal never shows a file's content or the change's text.
"""
import argparse
import contextlib
import difflib
import fcntl
import fnmatch
import hashlib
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
DIFF_KEY = "; expected (-), actual (+):"
EMPTY_YAML = re.compile(r"""(?:\{\s*\}|\[\s*\]|null|~|""|'')\s*(?:$|[,}\]])""")
# Inside a flow mapping, a key's value can be on the next line at any indent.
AFTER_EMPTY = re.compile(r"""$|[,}\]]|-(?:\s|$)|(?:"[^"]*"\s*|'[^']*'\s*|[^{\[&*!"'].*?):(?:\s|$)""")


class Refused(Exception):
    pass


class Misfit(Exception):
    pass


class Stopped(Exception):
    """The report of a failed check."""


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
                start = nested.lstrip()
                indent = len(nested) - len(start)
                if (indent < m.start() or indent == m.start() and not start.startswith("-")) and AFTER_EMPTY.match(start):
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
        if new is None:
            if executable and not back:
                raise Misfit("the file is executable")
            executable = False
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
    if in_place(change, state):
        raise Misfit("the new text is already there")
    if not in_place(change, after) or move(change, after, back=True) != state:
        raise Misfit("the new text couldn't be told apart from the rest of the file: give more context")
    return after


def target(change):
    return f"mcp {change['scope']} {change['name']}" if change["kind"] == "mcp" else change["path"]


def same_target(record, change):
    return [c for c in record["changes"] if target(c) == target(change)]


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


def applied(changes, state):
    """Which of the changes, all to one target in this live state, are made, or begun and in place."""
    return [c for c in changes if c["state"] == "made" or c["state"] == "begun" and in_place(c, state)]


def reverse(changes, state):
    """The state without the changes, and None or the first one found not in place, newest first."""
    for change in reversed(changes):
        if not in_place(change, state):
            return state, change
        state = move(change, state, back=True)
    return state, None


def made(record):
    return [c for c in record["changes"] if c["state"] == "made"]


def change_id(changes):
    """40 hex characters that identify these changes, in this order."""
    def identity(change):
        if change["kind"] == "mcp":
            return ["mcp", change["name"], change["scope"], change["before"], change["after"], None]
        path = pathlib.Path(change["path"])
        home = below(path, pathlib.Path.home())
        return [change["kind"], "/".join(("~", *home)) if home else str(path), None, change.get("old"),
                change.get("new"), change.get("executable")]
    return hashlib.sha256(json.dumps([identity(c) for c in changes], sort_keys=True).encode()).hexdigest()[:40]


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
    write(folder / "local-config/changes.json", json.dumps(record, indent=2) + "\n")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(text.encode())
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


def commands(steps):
    return "`" + " && ".join(map(shlex.join, steps)) + "`"


def how(change, workspace):
    if change["kind"] == "mcp":
        flags = ["--scope", change["scope"], change["name"]]
        steps = [["claude", "mcp", "remove", *flags]] if change["before"] is not None else []
        if change["after"] is not None:
            steps.append(["claude", "mcp", "add-json", *flags, json.dumps(change["after"])])
        if change["scope"] == "local":
            steps.insert(0, ["cd", str(workspace.parent)])
        return commands(steps)
    if change["kind"] == "delete":
        return commands([["rm", change["path"]]])
    steps = {"edit": ["the Edit tool"], "create": ["the Write tool"]}.get(change["kind"], [])
    if "executable" in change:
        steps.append(commands([["chmod", "+x" if change["executable"] else "-x", change["path"]]]))
    return ", then ".join(steps)


def diff(old, new, context=None):
    """The hunks of a unified diff, or without `context` every line of both texts, marked the same way."""
    old, new = (re.findall(r"[^\n]*\n|[^\n]+", text or "") for text in (old, new))
    if context is None:
        lines = list(difflib.unified_diff(old, new, n=len(old) + len(new)))[3:]
    else:
        lines = list(difflib.unified_diff(old, new, n=context))[2:]
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end\n" for line in lines)


def visible(text):
    """text with characters that could hide or disguise part of it on screen escaped."""
    return "".join(c if c.isprintable() or c in "\n\t" else c.encode("unicode_escape").decode() for c in text)


def difference(change, old, new):
    if change["kind"] == "mcp":
        return visible(diff(*(None if state is None else entry_text(state) for state in (old, new)), 3))
    was, now = ("no file" if text is None else "executable" if executable else "not executable"
                for text, executable in (old, new))
    return ("" if was == now else f"-({was})\n+({now})\n") + visible(diff(old[0], new[0], 3))


def stopped(change, why, expected, actual):
    return (f"stopped: change {change['n']} at {label(change)}: {why}{DIFF_KEY}\n"
            + difference(change, expected, actual))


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
    for earlier in pending(same_target(record, change), state):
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
    save(folder, {**record, "next": record["next"] + 1, "changes": [*record["changes"], change]})
    return f"change {change['n']} planned: {what(change)} at {where(change)}\n"


def show(folder, workspace):
    changes = sorted(load(folder)["changes"], key=lambda c: c["n"])
    return "\n".join(render(c, workspace) for c in changes) or "no changes planned\n"


def find(record, n):
    change = next((c for c in record["changes"] if c["n"] == n), None)
    if not change:
        raise Refused(f"change {n}: no such change")
    return change


def drop(folder, workspace, n, keep_others):
    record = load(folder)
    change = find(record, n)
    if change["state"] == "made":
        raise Refused(f"change {n}: already made: plan a change that reverses it")
    same = same_target(record, change)
    if change["state"] == "begun" or same[-1] is not change:
        actual = state = live(change, workspace)
        waiting = pending(same, state)
        if change not in waiting:
            raise Refused(f"change {n}: already in place")
        for other in (c for c in waiting if c is not change):
            try:
                state = fit(other, state)
            except Misfit:
                raise Refused(f"change {n}: change {other['n']} wouldn't fit without it: drop that first")
        if change["state"] == "begun" and not keep_others:
            expected = seen(record, change)
            if difference(change, expected, actual):
                raise Stopped(stopped(change, "not in place, but something differs from what `begin` saw: put it back, "
                                              "or, if it's someone else's, accept it with --keep-others",
                                      expected, actual))
    save(folder, {**record, "changes": [c for c in record["changes"] if c is not change]})
    return f"change {n} dropped\n"


def advance(record, change, state):
    """Keep the made changes first, in the order made, then the begun and planned ones."""
    change["state"] = state
    record["changes"].sort(key=lambda c: ("made", "begun", "planned").index(c["state"]))


def seen(record, change):
    state = record["targets"][target(change)]["seen"]
    return state if change["kind"] == "mcp" else tuple(state)


def side_file(folder, change, kind):
    path = change["path"]
    return folder / "local-config" / kind / f"{hashlib.sha256(path.encode()).hexdigest()[:8]}-{pathlib.Path(path).name}"


def save_prior(folder, change, state):
    """What a target was before the item. A copy that a killed run left is kept."""
    if change["kind"] == "mcp":
        return {"entry": state}
    if state[0] is None:
        return {"copy": None, "mode": None}
    copy = side_file(folder, change, "before")
    if not copy.exists():
        write(copy, state[0])
    return {"copy": str(copy.relative_to(folder)), "mode": f"{stat.S_IMODE(os.stat(change['path']).st_mode):o}"}


def prior(record, change):
    was = record["targets"][target(change)]
    if change["kind"] == "mcp":
        return "before the item: " + ("no such server" if was["entry"] is None else json.dumps(was["entry"]))
    return f"saved copy: {was['copy']} (mode {was['mode']})" if was["copy"] else "before the item: no such file"


def begin(folder, workspace, n):
    record = load(folder)
    change = find(record, n)
    if change["state"] == "made":
        raise Refused(f"change {n}: already made")
    approval = f"host change approved: change {n}: "
    if not any(line.startswith(approval) for _, line in board.parse_item(folder / "item.md")[1]):
        raise Refused(f"change {n}: not approved: item.md's log has no `{approval}...` line")
    same = same_target(record, change)
    begun = change["state"] == "begun"
    for other in same:
        if other["state"] == "begun" and other is not change:
            raise Refused(f"change {n}: change {other['n']} to the same target is begun: `end` or `drop` it first")
    state = live(change, workspace)
    if begun and in_place(change, state):
        return f"change {n} is already in place: run `end`\n"
    done = applied(same, state)
    note = ""
    if begun or done:
        expected = seen(record, change)
        if broken := reverse(done, state)[1]:
            raise Stopped(stopped(broken, "no longer in place", expected, state))
        if other := difference(change, expected, state):
            note = f"other differences since the last `{'begin' if begun else 'end'}`:\n{other}"
    elif change["kind"] == "mcp":
        expected = change["before"]
    else:
        expected = (state[0] if change["kind"] == "executable" else change.get("old"),
                    not change["executable"] if "executable" in change else state[1])
    try:
        after = fit(change, state)
    except Misfit as err:
        raise Stopped(stopped(change, err, expected, state))
    check(change, after, " after the change")
    if not begun:
        targets = record.setdefault("targets", {})
        was = targets.get(target(change)) or save_prior(folder, change, state)
        targets[target(change)] = {**was, "seen": state}
        advance(record, change, "begun")
        save(folder, record)
    return f"change {n} begun: {what(change)} at {where(change)} via {how(change, workspace)}\n{note}"


def end(folder, workspace, n, keep_others):
    record = load(folder)
    change = find(record, n)
    if change["state"] == "planned":
        raise Refused(f"change {n}: not begun: run `begin` first")
    try:
        state = live(change, workspace)
    except Refused as err:
        raise Refused(f"{err}; {prior(record, change)}")
    begun = change["state"] == "begun"
    expected = move(change, seen(record, change)) if begun else seen(record, change)
    done = applied(same_target(record, change), state)
    broken = reverse(done, state)[1] if change in done else change
    if broken:
        raise Stopped(stopped(broken, "not in place", expected, state))
    if not begun:
        return f"change {n} already made\n"
    if other := difference(change, expected, state):
        if not keep_others:
            raise Stopped(stopped(change, "in place, but something else differs from what `begin` saw: put it back, or "
                                          "accept it with --keep-others", expected, state))
        change["kept"] = other
    record["targets"][target(change)]["seen"] = state
    advance(record, change, "made")
    save(folder, record)
    return f"change {n} made: {what(change)} at {where(change)}\n"


def by_target(record):
    """The begun and made changes, a list per target."""
    groups = {}
    for change in record["changes"]:
        if change["state"] != "planned":
            groups.setdefault(target(change), []).append(change)
    return groups.values()


def in_place_states(record, workspace):
    """The live state of each target the item changed, by target, and others' differences since the last `end`. Stops
    unless every change begun is made and in place."""
    states, stops, others = {}, [], []
    for changes in by_target(record):
        state, last = live(changes[0], workspace), seen(record, changes[0])
        states[target(changes[0])] = state
        begun = [c for c in changes if c["state"] == "begun"]
        stops += [f"stopped: change {c['n']} at {label(c)}: begun, not made: `end` or `drop` it\n" for c in begun]
        if broken := reverse(applied(changes, state), state)[1]:
            stops.append(stopped(broken, "no longer in place", last, state))
        elif not begun and (other := difference(changes[0], last, state)):
            others.append(f"{label(changes[0])}:\n{other}")
    if stops:
        raise Stopped("\n".join(stops))
    return states, others


def status(folder, workspace):
    record = load(folder)
    _, others = in_place_states(record, workspace)
    changes = made(record)
    if not changes:
        return "no changes made\n"
    return "\n".join([f"change id {change_id(changes)}\nchanges made and in place: {len(changes)}\n",
                      *(["other differences since the last `end`:\n" + "\n".join(others)] if others else [])])


def to_review(folder, workspace):
    """The made changes, how many of them the last passed or failed verdict covers, the id it names or None, and each
    target's live state."""
    record = load(folder)
    states, _ = in_place_states(record, workspace)
    changes = made(record)
    if not changes:
        raise Stopped("stopped: no changes made\n")
    verdicts = [m for _, line in board.parse_item(folder / "item.md")[1] if (m := board.VERDICT.match(line))]
    named = next((m.group(2) for m in reversed(verdicts) if m.group(1) != "incomplete"), None)
    covered = named and next((i for i in range(1, len(changes) + 1) if change_id(changes[:i]).startswith(named)), 0)
    return changes, covered or 0, named, states


def review_name(change):
    return f"mcp/{change['scope']}/{change['name']}.json" if change["kind"] == "mcp" else change["path"]


def review(folder, workspace, out):
    changes, covered, named, states = to_review(folder, workspace)
    scope = changes[covered:]
    if not scope:
        raise Stopped(f"stopped: nothing to review: no change since the verdict @{named}\n")
    if any(os.path.lexists(out / name) for name in ("manifest.txt", "diff.txt", "before", "after")):
        raise Refused(f"{out}: already holds a review: give a new folder")
    files, diffs = {}, {}
    for group in by_target({"changes": scope}):
        change, name = group[0], review_name(group[0])
        after = states[target(change)]
        before, _ = reverse(group, after)
        check(change, before, " before the change")
        for side, state in (("before", before), ("after", after)):
            if change["kind"] == "mcp":
                text = None if state is None else entry_text(state)
            else:
                text = state[0]
            if text is not None:
                files[out / side / name.lstrip("/")] = text
        body = difference(change, before, after) or "(no net change)\n"
        diffs[name] = f"--- before: {name}\n+++ after: {name}\n{body}"
    files[out / "diff.txt"] = "\n".join(diffs[name] for name in sorted(diffs))
    files[out / "manifest.txt"] = "\n".join(sorted(diffs)) + "\n"
    try:
        for path, text in files.items():
            write(path, text)
    except OSError as err:
        raise Refused(f"{out}: can't be written ({err.strerror})")
    if covered:
        why = f"after the verdict @{named}"
    elif named:
        why = f"all, since the last verdict's id {named} isn't one of this item's"
    else:
        why = "all"
    return f"change id {change_id(changes)}\nscope: {why}: {len(scope)} of {len(changes)} changes, {len(diffs)} files\n"


def restore(record, change, exists, workspace):
    """The commands that put a target back as it was before the item, whoever changed it since."""
    was = record["targets"][target(change)]
    if not exists and was.get("copy") is None and was.get("entry") is None:
        return "nothing to do, it's gone"
    if change["kind"] == "mcp":
        return how({**change, "before": {} if exists else None, "after": was["entry"]}, workspace)
    path = change["path"]
    return commands([["cp", was["copy"], path], ["chmod", was["mode"], path]] if was["copy"] else [["rm", path]])


def undo_step(folder, workspace, record, change, state, before):
    """The commands that take a target from its live state to `before`. Writes the file they read, if any."""
    if before == state:
        return "nothing left to undo"
    if change["kind"] == "mcp":
        return how({**change, "before": state, "after": before}, workspace)
    path, was, steps = change["path"], record["targets"][target(change)], []
    if before[0] is None:
        return commands([["rm", path]])
    if before[0] != state[0]:
        source = side_file(folder, change, "undo")
        if before[0] and state[0]:
            source = source.with_name(source.name + ".patch")
            write(source, "--- before\n+++ after\n" + diff(before[0], state[0], 3))
            # By default, patch leaves a backup beside the file when lines nearby have changed.
            steps.append(["patch", "-R", "-u", "--no-backup-if-mismatch", path, str(source.relative_to(folder))])
        else:
            if was["copy"] and (folder / was["copy"]).read_bytes() == before[0].encode():
                source = folder / was["copy"]
            else:
                write(source, before[0])
            steps.append(["cp", str(source.relative_to(folder)), path])
    if state[0] is None or before[1] != state[1]:
        first = int(was["mode"] or "644", 8)
        now = first if state[0] is None else stat.S_IMODE(os.stat(path).st_mode)
        bits = 0o111 if before[1] else 0
        if before[1] and first & 0o100:
            bits &= first
        steps.append(["chmod", f"{now & ~0o111 | bits:o}", path])
    return commands(steps)


def undo(folder, workspace):
    record = load(folder)
    blocks, whole = [], True
    for changes in by_target(record):
        change, exists = changes[-1], True
        try:
            state = live(change, workspace)
            exists = (state if change["kind"] == "mcp" else state[0]) is not None
            done, last = applied(changes, state), seen(record, change)
            before, broken = reverse(done, state)
            if not broken and change not in done and state != last:
                broken = change
            if not broken and not done:
                continue
            if not broken:
                check(change, before, " once undone")
            problem = broken and stopped(broken, "not in place", last, state)
        except Refused as err:
            problem = f"refused: {err}\n"
        if problem:
            whole = False
            step = f"{problem}to restore, dropping everyone's later edits: {restore(record, change, exists, workspace)}"
        else:
            step = f"undo: {undo_step(folder, workspace, record, change, state, before)}"
        blocks.append(f"{label(change)}\n{prior(record, change)}\n{step}\n")
    text = "\n".join(["Run each command from this item's folder.\n", *blocks]) if blocks else "nothing to undo\n"
    if not whole:
        raise Stopped(text)
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "show", "drop", "begin", "end", "status", "review", "undo"):
        command = sub.add_parser(name)
        command.add_argument("project")
        command.add_argument("id")
        if name in ("drop", "begin", "end"):
            command.add_argument("n", type=int)
        if name in ("drop", "end"):
            command.add_argument("--keep-others", action="store_true")
        if name == "review":
            command.add_argument("--out", type=pathlib.Path, required=True)
        command.add_argument("--workspace", type=pathlib.Path, default=board.find_workspace())
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    try:
        folder = item_folder(workspace, args.project, args.id)
        data = sys.stdin.buffer.read() if args.cmd == "plan" else None
        run = {"plan": lambda: plan(folder, workspace, data), "show": lambda: show(folder, workspace),
               "drop": lambda: drop(folder, workspace, args.n, args.keep_others),
               "begin": lambda: begin(folder, workspace, args.n),
               "end": lambda: end(folder, workspace, args.n, args.keep_others),
               "status": lambda: status(folder, workspace), "review": lambda: review(folder, workspace, args.out),
               "undo": lambda: undo(folder, workspace)}[args.cmd]
        with locked(folder):
            print(run(), end="")
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    except Stopped as report:
        print(report, end="")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
