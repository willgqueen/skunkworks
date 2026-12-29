"""Reserve the next item id and create its folder (new-item's id rule, docs/workspace.md#layout).

Usage:
    python3 -I scripts/reserve_id.py <project> <slug> [--workspace PATH]

Creates <workspace>/projects/<project>/items/<NNN>-<slug>/, where NNN is one more than
the highest three-digit prefix among that project's items and archive/<project> folders
(001 when there are none). Prints "<NNN> <path>": the id, one space, the folder path
(split once; the path may contain spaces). Exit 2 with a message on stderr, creating
nothing, when the slug isn't 1-5 kebab-case words or the project has no folder.
The scan and the mkdir run under workspace_lock, so concurrent reservations get
consecutive ids.
"""
import argparse
import contextlib
import fcntl
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import common  # noqa: E402

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){0,4}$")
ITEM_DIR = re.compile(r"^(\d{3})-")


@contextlib.contextmanager
def workspace_lock(workspace, wait=None):
    """Exclusive lock on <workspace>/.lock, held until the block exits.

    wait=None blocks; a number polls for that many seconds (one try if <= 0), then raises TimeoutError.
    """
    with open(pathlib.Path(workspace) / ".lock", "a") as f:
        if wait is None:
            fcntl.flock(f, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError(f"workspace lock busy after {wait}s") from None
                    time.sleep(min(0.02, left))
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def next_id(workspace, project):
    top = 0
    for folder in (common.project_dir(workspace, project) / "items", workspace / "archive" / project):
        if folder.is_dir():
            for d in folder.iterdir():
                m = ITEM_DIR.match(d.name)
                if m and d.is_dir():
                    top = max(top, int(m.group(1)))
    return top + 1


def reserve(workspace, project, slug):
    if not SLUG.match(slug):
        raise ValueError(f"slug '{slug}' isn't 1-5 kebab-case words")
    if project in ("", ".", "..") or "/" in project or "\\" in project:
        raise ValueError(f"bad project name '{project}'")
    root = common.project_dir(workspace, project)
    if not root.is_dir():
        raise ValueError(f"no project folder {root}")
    with workspace_lock(workspace):
        n = common.pad(next_id(workspace, project))
        path = root / "items" / f"{n}-{slug}"
        path.parent.mkdir(exist_ok=True)
        path.mkdir(exist_ok=False)
    return n, path


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("project")
    p.add_argument("slug")
    p.add_argument("--workspace", type=pathlib.Path)
    a = p.parse_args()
    try:
        n, path = reserve(a.workspace or board.find_workspace(), a.project, a.slug)
    except (ValueError, OSError) as err:
        sys.stderr.write(f"reserve_id: {err}\n")
        return 2
    print(n, path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
