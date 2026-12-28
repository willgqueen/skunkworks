"""Readers the other scripts share: frontmatter, markdown sections and HTML comments. They return raw text; each
caller applies its own rules for values."""
import re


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
