"""Static lint for skills and agents: required frontmatter, no model names in
skills, every log line a skill (or process.md's shared phase skill steps) writes is in the log vocabulary
(docs/workspace.md#log-vocabulary), and every skill has a manual test scenario
(tests/scenarios/<skill>.md, docs/testing.md), the fan-out agents' brief outline and report envelope
(docs/agents.md#briefs-and-reports), and the context size budgets read from
docs/criteria.md#context. Files at or above the warning level read there, and not over
their cap, are printed as warnings that don't fail the lint.

Usage: python3 -I scripts/lint_skills.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from agent_log import ENVELOPE  # noqa: E402

MODELS = re.compile(r"\b(opus|sonnet|haiku|fable)\b", re.I)
LOGGED = re.compile(r"`- <date>: ([^`]+)`|\b[Ll]og `([^`]+)`")
PHASES = {
    "<phase>": "(?:discover|define|develop|deliver)",
    "<planning phase>": "(?:discover|define|develop)",
}


def frontmatter(path):
    m = re.match(r"^---\n(.*?)\n---\n", path.read_text(), re.S)
    if not m:
        return {}
    pairs = (line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in pairs if v.strip()}


def pattern(entry):
    """A vocabulary entry as a full-match regex: <phase> is any phase name, <planning phase> a planning one, any other <placeholder> is any text."""
    out = ""
    for i, part in enumerate(re.split(r"(<[^>]+>)", entry)):
        out += PHASES.get(part, ".+") if i % 2 else re.escape(part)
    return re.compile(out)


def vocabulary(root=ROOT):
    table = (root / "docs/workspace.md").read_text().split("## Log vocabulary", 1)[1]
    return [pattern(e) for cell in re.findall(r"^\| (.+?) \|", table, re.M) for e in re.findall(r"`([^`]+)`", cell)]


def in_vocabulary(line, vocab):
    """Placeholders in a skill's line stand for any value: (planning) phases for a phase name, the rest for text."""
    line = re.sub(r"^- <date>: ", "", line).replace("<phase>", "define").replace("<planning phase>", "define")
    line = re.sub(r"<[^<>]*>", "x", line)
    return any(v.fullmatch(line) for v in vocab)


BUDGETS = {
    "claude_lines": r"`CLAUDE\.md` at most \*\*([\d,]+) lines",
    "skill_lines": r"`SKILL\.md` at most \*\*([\d,]+) lines",
    "description_chars": r"skill description at most \*\*([\d,]+) characters",
    "criteria_chars": r"`docs/criteria\.md` at most \*\*([\d,]+) characters",
}
WARN = r"lint warns at \*\*(\d+)%"
UNITS = {"lines": "lines", "chars": "characters"}


def budgets(root=ROOT):
    """docs/criteria.md#context: the size budgets and warning level, as ({name: limit}, [unreadable names], percent or None)."""
    path = root / "docs/criteria.md"
    text = path.read_text() if path.exists() else ""
    found = {k: re.search(p, text) for k, p in BUDGETS.items()}
    level = re.search(WARN, text)
    return ({k: int(m.group(1).replace(",", "")) for k, m in found.items() if m}, [k for k, m in found.items() if not m],
            int(level.group(1)) if level else None)


def sizes(root=ROOT):
    """(budget, file, size) for each file a size budget measures."""
    claude, criteria = root / "CLAUDE.md", root / "docs/criteria.md"
    if claude.is_file():
        yield "claude_lines", "CLAUDE.md", len(claude.read_text().splitlines())
    if criteria.is_file():
        yield "criteria_chars", "docs/criteria.md", len(criteria.read_text())
    for path in sorted((root / ".claude/skills").glob("*/SKILL.md")):
        file = str(path.relative_to(root))
        yield "skill_lines", file, len(path.read_text().splitlines())
        yield "description_chars", f"{file} description", len(frontmatter(path).get("description", ""))


def unit(budget):
    return UNITS[budget.rsplit("_", 1)[1]]


def warnings(root=ROOT):
    limits, _, level = budgets(root)
    if level is None:
        return []
    return [f"warning: {file}: {size}/{limits[k]} {unit(k)}" for k, file, size in sizes(root)
            if k in limits and size * 100 >= level * limits[k] and size <= limits[k]]


FANOUT = ("verifier", "reviewer", "researcher")
OUTLINE = ("Objective", "Inputs", "Plan excerpts", "Boundaries", "Report format")


def section(text, heading):
    m = re.search(rf"^## {heading}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else None


def contract(path):
    """A fan-out agent's `## You receive` names each outline part and its `## Report` each envelope field."""
    text, problems = path.read_text(), []
    receive, report = section(text, "You receive"), section(text, "Report")
    if receive is None:
        problems.append(f"agent {path.stem}: no ## You receive section")
    else:
        problems += [f"agent {path.stem}: ## You receive doesn't name {part}" for part in OUTLINE
                     if not re.search(rf"^- \*\*{part}:\*\*", receive, re.M)]
    if report is None:
        problems.append(f"agent {path.stem}: no ## Report section")
    else:
        problems += [f"agent {path.stem}: ## Report doesn't name the envelope's {field}" for field in ENVELOPE
                     if f"`{field}`" not in report]
    return problems


def lint(root=ROOT):
    problems, vocab = [], vocabulary(root)
    limits, unreadable, level = budgets(root)
    problems += [f"docs/criteria.md#context: can't read the {k} budget" for k in unreadable]
    if level is None:
        problems.append("docs/criteria.md#context: can't read the warning level")
    problems += [f"{file}: over {limits[k]} {unit(k)}" for k, file, size in sizes(root) if k in limits and size > limits[k]]
    for path in sorted((root / ".claude/skills").glob("*/SKILL.md")):
        name = path.parent.name
        if not {"name", "description", "argument-hint"} <= set(frontmatter(path)):
            problems.append(f"{name}: frontmatter needs name, description, argument-hint")
        if not (root / "tests/scenarios" / f"{name}.md").is_file():
            problems.append(f"{name}: no scenario in tests/scenarios/{name}.md")
        text = path.read_text()
        model = MODELS.search(text)
        if model:
            problems.append(f"{name}: names a model ({model.group(0)}); apply the model policy instead")
        for full, short in LOGGED.findall(text):
            line = full or short
            if not in_vocabulary(line, vocab):
                problems.append(f"{name}: log line not in the vocabulary: {line}")
    _, found, shared = (root / "docs/process.md").read_text().partition("\n## Phase skill steps\n")
    if not found:
        problems.append("process.md: no ## Phase skill steps section")
    shared = shared.split("\n## ", 1)[0]
    for full, short in LOGGED.findall(shared):
        if not in_vocabulary(full or short, vocab):
            problems.append(f"process.md#phase-skill-steps: log line not in the vocabulary: {full or short}")
    for path in sorted((root / ".claude/agents").glob("*.md")):
        if not {"name", "description", "model", "effort", "tools"} <= set(frontmatter(path)):
            problems.append(f"agent {path.stem}: frontmatter needs name, description, model, effort, tools")
        if path.stem in FANOUT:
            problems += contract(path)
    return problems


def main(root=ROOT):
    problems = lint(root)
    for line in warnings(root) + problems:
        print(line)
    print(f"lint: {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
