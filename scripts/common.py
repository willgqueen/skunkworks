"""What the other scripts share: readers of frontmatter, markdown sections and HTML comments, which return raw text
(each caller applies its own rules for values), item.md files and their logs, criteria.md thresholds, item ids, commit
shas and workspace paths."""
import re

SHA = r"[0-9a-f]{7,40}"
LOG_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.*)$")
PHASE_EVENT = re.compile(r"^(discover|define|develop|deliver) (drafted|revised|reopened|approved|auto-approved|waived)\b")


def frontmatter(text, close=r"\n"):
    """(block or None, body). `close` is a regex for what must follow the closing `---`."""
    m = re.match(rf"---\n(.*?)\n---{close}", text, re.S)
    return (m.group(1), text[m.end():]) if m else (None, text)


def fields(block):
    """(raw key, stripped value) for each line with a `:`, so an indented key keeps its indent."""
    for line in block.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            yield key, value.strip()


def sections(text):
    """(name, body) of each `## <name>` section, in order; names keep trailing spaces."""
    return re.findall(r"^## ([^\n]*)\n(.*?)(?=^## |\Z)", text, re.S | re.M)


def section(text, name):
    """The first `## <name>` section's body, or None."""
    return next((body for n, body in sections(text) if n == name), None)


def strip_comments(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def threshold(criteria_path, pattern):
    m = re.search(pattern, criteria_path.read_text()) if criteria_path.exists() else None
    return int(m.group(1)) if m else None


def read_thresholds(criteria_path, wanted, section, problems=None):
    """The integer or None of each (name, pattern) in `wanted`, in order. Appends each unreadable one to `problems`."""
    values = [threshold(criteria_path, pattern) for _, pattern in wanted]
    if problems is not None:
        problems += [f"can't read the {name} threshold in docs/criteria.md#{section}"
                     for (name, _), value in zip(wanted, values) if value is None]
    return values


def pad(item_id):
    return str(item_id).zfill(3)


def ids(value):
    return [pad(i) for i in re.findall(r"\d+", value or "")]


def project_dir(workspace, project):
    return workspace / "projects" / project


def project_dirs(workspace):
    return sorted(p for p in workspace.glob("projects/*") if p.is_dir())


def archived(path):
    """Whether an item.md is outside projects/<project>/items/."""
    return path.parts[-5:-4] != ("projects",) or path.parts[-3] != "items"


def item_ref(path):
    """(project, id in the folder name) of projects/<project>/items/<id>-<slug>/item.md or
    archive/<project>/<id>-<slug>/item.md."""
    if not archived(path):
        project = path.parts[-4]
    elif path.parts[-4:-3] == ("archive",):
        project = path.parts[-3]
    else:
        raise ValueError(f"not an item path: {path}")
    return project, path.parts[-2].split("-")[0]


def item_paths(workspace, archived=True):
    """Every item.md under projects/, then archive/ unless archived is False."""
    paths = list(workspace.glob("projects/*/items/*/item.md"))
    return paths + list(workspace.glob("archive/*/*/item.md")) if archived else paths


def parse_item(path):
    text = path.read_text()
    block, _ = frontmatter(text)
    if block is None:
        raise ValueError("no frontmatter")
    meta = {}
    for key, value in fields(block):
        quoted = re.match(r'^"([^"]*)"', value)
        meta[key.strip()] = quoted.group(1) if quoted else re.split(r"\s#", value, 1)[0].strip()
    for key in ("id", "title", "kind", "status", "phase", "size"):
        if not meta.get(key):
            raise ValueError(f"missing {key}")
    log = [m.groups() for name, body in sections(text) if name.rstrip() == "Log"
           for line in body.splitlines() if (m := LOG_LINE.match(line))]
    return meta, log


def local_config(meta):
    """Whether this is a local-config item (docs/criteria.md#building-blocks)."""
    return meta["kind"] in ("feature", "task") and bool(re.fullmatch(r"\[\s*\]", meta.get("repos", "")))


def is_done_line(line):
    """A log line that closes the item: `done`, `done (<note>)`, or `<note>; done`."""
    return bool(re.match(r"(?:[^:]*;\s*)?done\b", line))
