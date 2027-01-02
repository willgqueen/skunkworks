"""Print the review plan: the review scaling and model policy in docs/criteria.md#agents-and-parallelism.

Usage:
    python3 -I scripts/review_plan.py [<project> <id>] [--range BASE..HEAD] [--repo PATH] [--risk yes|no]

With an item, the diff runs from the last passed or failed verdict's sha, else deliver.md's base sha, to HEAD
in --repo (default: the current folder); --range overrides it. Without one, --risk says whether the diff
touches a risk area. A local-config item has no repo: its made changes, by change id, stand for the commits, and
--range and --repo don't apply. Prints `review plan: <case> · <n> finders (<groups>) · <model>`, or
`review plan: unchanged head · 0 finders` when the last passed or failed verdict names HEAD's sha or the change id,
or exits 1 with `can't plan: <why>`.
"""
import argparse
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import board  # noqa: E402
import common  # noqa: E402
import local_config  # noqa: E402

class PlanError(Exception):
    pass


def rules(docs):
    """The S file cap, finder groups per size, generated files and upgrade model, read from docs."""
    try:
        criteria = (docs / "criteria.md").read_text()
        rubric = (docs / "review-rubric.md").read_text()
    except OSError as err:
        raise PlanError(f"can't read {err.filename}")
    cap = re.search(r"≤(\d+) files in one module", criteria)
    m_line = re.search(r"^\s*- M: \w+ finders: (.+)$", criteria, re.M)
    model = re.search(r"\*\*Model policy:\*\*.*?passes `model: (\w+)`", criteria)
    generated = board.generated_files(docs / "criteria.md")
    dims = re.findall(r"^### (.+)$", common.section(rubric, "Dimensions") or "", re.M)
    missing = [name for name, v in (("the S file cap", cap), ("the M finder groups", m_line),
                                    ("the model policy", model), ("the generated files", generated)) if not v]
    if missing:
        raise PlanError(f"can't read {', '.join(missing)} in docs/criteria.md")
    if not dims:
        raise PlanError("can't read the dimensions in docs/review-rubric.md")
    groups = {"S": ["all dimensions"], "M": m_line.group(1).strip().split("; "), "L": [d.lower() for d in dims]}
    return int(cap.group(1)), groups, generated, model.group(1)


def diff_files(repo, rng):
    if rng.startswith("-"):
        raise PlanError(f"bad range {rng}")
    out = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", "-z", rng], capture_output=True)
    if out.returncode:
        raise PlanError(f"git diff {rng} failed: {out.stderr.decode(errors='replace').strip()}")
    return [p.decode() for p in out.stdout.split(b"\0") if p]


def is_head(repo, sha):
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", f"{sha}^{{commit}}", "HEAD"], capture_output=True, text=True)
    shas = out.stdout.split()
    return not out.returncode and shas[0] == shas[1]


def base_sha(folder):
    sha = board.deliver_plan(folder)[0]
    if not sha:
        raise PlanError("no base sha in deliver.md's Plan")
    return sha


def config_scope(folder, workspace):
    """The targets changed since the last passed or failed verdict of a local-config item, and whether there is one."""
    try:
        changes, covered, _, _ = local_config.to_review(folder, workspace.resolve())
    except (local_config.Refused, local_config.Stopped) as err:
        why = str(err).split("\n", 1)[0]
        raise PlanError(why.removeprefix("stopped: ").removesuffix(local_config.DIFF_KEY))
    return {local_config.target(c) for c in changes[covered:]}, covered > 0


def plan(docs, workspace=None, project=None, item_id=None, repo=".", rng=None, risk=False):
    """Return (case, finder groups, model)."""
    cap, groups, generated, upgrade = rules(docs)
    if not item_id:
        return ("no item, risk area", groups["L"], upgrade) if risk else ("no item", groups["M"], "default")
    if not (re.fullmatch(r"[\w.-]+", project) and item_id.isdigit()):
        raise PlanError(f"bad item {project}/{item_id}")
    paths = sorted(common.project_dir(workspace, project).glob(f"items/{common.pad(item_id)}-*/item.md"))
    if not paths:
        raise PlanError(f"no item.md for {project}/{item_id}")
    try:
        meta, log = board.parse_item(paths[0])
    except (ValueError, OSError) as err:
        raise PlanError(f"{project}/{item_id} item.md: {err}")
    if meta["size"] not in groups:
        raise PlanError(f"bad size {meta['size']} in item.md")
    risky = bool(board.item_risk(meta))
    model = upgrade if risky or meta["size"] == "L" else "default"
    reviews = [line for _, line in log if line.startswith("review:")]
    verdict = board.VERDICT.match(reviews[-1]) if reviews else None
    if reviews and not verdict:
        raise PlanError(f"malformed review line: {reviews[-1]}")
    rereview = bool(verdict) and verdict.group(1) != "incomplete"
    if board.local_config(meta):
        own, reviewed = config_scope(paths[0].parent, workspace)
        if not own:
            return "unchanged head", [], model
        rereview = rereview and reviewed
    else:
        if rereview and is_head(repo, verdict.group(2)):
            return "unchanged head", [], model
        files = diff_files(repo, rng or f"{verdict.group(2) if rereview else base_sha(paths[0].parent)}..HEAD")
        own = [f for f in files if f not in generated]
        if files and not own:
            return "generated-only", groups["S"], model
    if rereview:
        return "re-review", groups["M" if risky or len(own) > cap else "S"], model
    if risky:
        return "risk area", groups["L"], model
    return f"size {meta['size']}", groups[meta["size"]], model


def line(case, groups, model):
    if not groups:
        return f"review plan: {case} · 0 finders"
    return f"review plan: {case} · {len(groups)} finder{'s' * (len(groups) != 1)} ({'; '.join(groups)}) · {model}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("item", nargs="*", metavar="<project> <id>")
    parser.add_argument("--range", dest="rng", metavar="BASE..HEAD")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--risk", choices=["yes", "no"], default="no")
    parser.add_argument("--workspace", type=pathlib.Path, default=board.find_workspace())
    args = parser.parse_args(argv)
    if len(args.item) not in (0, 2):
        parser.error("give both <project> and <id>, or neither")
    try:
        print(line(*plan(board.ROOT / "docs", args.workspace, *(args.item or [None, None]), repo=args.repo,
                         rng=args.rng, risk=args.risk == "yes")))
    except PlanError as err:
        print(f"can't plan: {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
