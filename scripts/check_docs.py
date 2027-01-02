"""Check the repo's docs: every relative link and #anchor resolves, and every
skill, agent and template has an entry in its reference doc, each custom agent's
roster row matches its frontmatter, each skill's Calls row in docs/skills.md lists
exactly the skills its body calls, and README.md's Where next lists every page under
docs/ under one of docs/contributing.md's kinds (docs/architecture/'s other pages are listed in its README.md).

Usage: python3 -I scripts/check_docs.py
See docs/contributing.md#testing.
"""
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
LISTING = r"- \[[^\]]*\]\(([^)\s#]+)"


def slug(heading):
    heading = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return heading.replace(" ", "-")


def anchors(path):
    return {slug(h) for h in re.findall(r"^#+\s+(.*)$", path.read_text(), re.M)}


def tracked_markdown(root=ROOT):
    """Tracked and new markdown, excluding test fixtures (which may break links on purpose)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others",
                          "--exclude-standard", "*.md"], capture_output=True, text=True, check=True)
    return [root / p for p in out.stdout.split() if not p.startswith("tests/fixtures/")]


def check_links(files, root=ROOT):
    problems = []
    for f in files:
        for target in re.findall(r"\]\(([^)\s]+)\)", f.read_text()):
            if re.match(r"[a-z]+:", target):
                continue
            path, _, anchor = target.partition("#")
            dest = (f.parent / path).resolve() if path else f
            rel = f.relative_to(root)
            if not dest.exists():
                problems.append(f"missing link: {rel} -> {target}")
            elif anchor and dest.suffix == ".md" and anchor not in anchors(dest):
                problems.append(f"missing anchor: {rel} -> {target}")
    return problems


def check_coverage(root=ROOT):
    problems = []
    skills_doc = (root / "docs/skills.md").read_text()
    for skill in sorted((root / ".claude/skills").glob("*/SKILL.md")):
        name = skill.parent.name
        if not re.search(rf"^## {re.escape(name)}$", skills_doc, re.M):
            problems.append(f"skill not in docs/skills.md: {name}")
    agents_doc = (root / "docs/agents.md").read_text()
    for agent in sorted((root / ".claude/agents").glob("*.md")):
        if f"[{agent.stem}]" not in agents_doc:
            problems.append(f"agent not in docs/agents.md: {agent.stem}")
    templates_doc = (root / "docs/templates.md").read_text()
    for tpl in sorted((root / "templates").rglob("*.md")):
        if f"[{tpl.name}]" not in templates_doc:
            problems.append(f"template not in docs/templates.md: {tpl.relative_to(root)}")
    return problems


def frontmatter(path):
    block, _ = common.frontmatter(path.read_text(), close="")
    return dict(re.findall(r"^(\w+):\s*(.*?)\s*$", block or "", re.M))


def check_roster(root=ROOT):
    problems = []
    rows = re.findall(r"^\| \[([\w-]+)\]\(\.\./\.claude/agents/[\w-]+\.md\) \| custom \|(.*)$",
                      (root / "docs/agents.md").read_text(), re.M)
    for name, rest in rows:
        path = root / f".claude/agents/{name}.md"
        if not path.exists():
            continue
        cells = [c.strip() for c in rest.split("|")]
        if len(cells) < 3:
            problems.append(f"roster row for {name} in docs/agents.md has too few cells")
            continue
        model, _, effort = (s.strip() for s in cells[1].partition("·"))
        meta = frontmatter(path)
        for field, value in {"model": model, "effort": effort, "tools": cells[2]}.items():
            fm = meta.get(field, "")
            norm = (lambda v: {t.strip() for t in v.split(",")}) if field == "tools" else str
            if norm(value) != norm(fm):
                problems.append(f"roster mismatch: {name} {field}: docs/agents.md '{value}', frontmatter '{fm}'")
    return problems


NAME = r"\*\*[\w-]+\*\*"
CALL = rf"\bthe ({NAME}) skill|\bthrough ({NAME}(?:(?:, or |, | or | and ){NAME})*)|\bwith ({NAME})"


def check_calls(root=ROOT):
    problems = []
    sections = dict(common.sections((root / "docs/skills.md").read_text()))
    skills = {p.parent.name: p for p in (root / ".claude/skills").glob("*/SKILL.md")}
    for name, path in sorted(skills.items()):
        _, body = common.frontmatter(path.read_text())
        found = {n for m in re.findall(CALL, body) for n in re.findall(r"\*\*([\w-]+)\*\*", "".join(m))}
        calls = {n for n in found if n in skills and n != name}
        row = re.search(r"^\| \*\*Calls\*\* \|(.*)\|$", sections.get(name, ""), re.M)
        if not row:
            if calls:
                problems.append(f"no Calls row in docs/skills.md for {name}, which calls {', '.join(sorted(calls))}")
            continue
        listed = {n.strip() for n in row[1].split(",")} - {""}
        problems += [f"call missing from {name}'s Calls row: {n}" for n in sorted(calls - listed)]
        problems += [f"{name}'s Calls row names a skill its body doesn't call: {n}" for n in sorted(listed - calls)]
    return problems


def check_index(root=ROOT):
    readme, guide = root / "README.md", root / "docs/contributing.md"
    index = common.section(readme.read_text(), "Where next") if readme.exists() else None
    if index is None:
        return ["no ## Where next section in README.md"]
    standard = common.section(guide.read_text(), "Adding or changing a doc") if guide.exists() else None
    kinds = re.findall(r"^\| ([^|]+?) \|", standard or "", re.M)[1:]
    if not kinds:
        return ["no table of kinds under ## Adding or changing a doc in docs/contributing.md"]
    listed, kind = {}, ""
    for line in index.splitlines():
        if line.startswith("- "):
            kind = re.sub(r"^- \*\*(.+?):?\*\*.*", r"\1", line)
        elif entry := re.match(r"\s+" + LISTING, line):
            page = (root / entry[1]).resolve()
            listed.setdefault(page / "README.md" if page.is_dir() else page, []).append(kind)
    arch = root / "docs/architecture"
    text = (arch / "README.md").read_text() if (arch / "README.md").exists() else ""
    in_arch = {(arch / t).resolve() for t in re.findall(r"^\s*" + LISTING, text, re.M)}
    problems = []
    for path in sorted((root / "docs").rglob("*.md")):
        name = path.relative_to(root).as_posix()
        under = direct = listed.get(path.resolve(), [])
        if path.parent == arch and path.name != "README.md":
            if path.resolve() not in in_arch:
                problems.append(f"page not in docs/architecture/README.md: {name}")
            if not direct:
                continue
            under = listed.get((arch / "README.md").resolve(), []) + direct
        if not under:
            problems.append(f"page not in README.md's Where next: {name}")
        elif len(under) > 1:
            problems.append(f"page listed more than once in README.md's Where next: {name} ({', '.join(under)})")
        problems += [f"page under a kind docs/contributing.md doesn't define: {name} ({k})" for k in direct if k not in kinds]
    return problems


def main():
    files = tracked_markdown()
    problems = check_links(files) + check_coverage() + check_roster() + check_calls() + check_index()
    for p in problems:
        print(p)
    print(f"{len(files)} markdown files checked, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
