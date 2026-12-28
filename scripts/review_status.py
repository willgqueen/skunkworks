"""Post the review verdict as the skunkworks/review commit status, or report whether a PR's base requires it.

Usage:
    python3 -I scripts/review_status.py post <owner/repo> <sha> <verdict line>
    python3 -I scripts/review_status.py required <owner/repo> <pr number>

post sets the status on <sha>: success for a line starting `review: passed`, else failure, with the line
(cut to 140 characters) as its description. required reads the PR's base branch and prints yes if its rules
require the status, else no. Any failure exits 1 with its reason on stderr.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common  # noqa: E402

CONTEXT = "skunkworks/review"
DESCRIPTION_MAX = 140


class StatusError(Exception):
    pass


def check_repo(repo):
    parts = repo.split("/")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.A) or repo.startswith("-") or {".", ".."} & set(parts):
        raise StatusError(f"bad owner/repo {repo}")


def check_sha(sha):
    if not re.fullmatch(common.SHA, sha, re.I):
        raise StatusError(f"bad sha {sha}")


def check_branch(branch):
    if branch.startswith("-") or ".." in branch or not re.fullmatch(r"[^\s~^:?*\[\\]+", branch):
        raise StatusError(f"bad branch {branch}")


def post_request(repo, sha, verdict):
    check_repo(repo)
    check_sha(sha)
    verdict = verdict.strip()
    if not verdict or verdict.startswith("-"):
        raise StatusError(f"bad verdict line {verdict!r}")
    state = "success" if verdict.startswith("review: passed") else "failure"
    return ["gh", "api", "-X", "POST", f"repos/{repo}/statuses/{sha}", "-f", f"state={state}",
            "-f", f"context={CONTEXT}", "-f", f"description={verdict[:DESCRIPTION_MAX]}"]


def base_request(repo, number):
    check_repo(repo)
    if not re.fullmatch(r"[0-9]+", number, re.A):
        raise StatusError(f"bad PR number {number}")
    return ["gh", "pr", "view", number, "-R", repo, "--json", "baseRefName"]


def rules_request(repo, branch):
    check_repo(repo)
    check_branch(branch)
    return ["gh", "api", f"repos/{repo}/rules/branches/{urllib.parse.quote(branch, safe='/')}?per_page=100"]


def requires_context(rules):
    return any(c.get("context") == CONTEXT
               for r in rules if r.get("type") == "required_status_checks"
               for c in (r.get("parameters") or {}).get("required_status_checks", []))


def gh(cmd, run=subprocess.run):
    try:
        out = run(cmd, capture_output=True, text=True)
    except OSError as err:
        raise StatusError(f"can't run gh: {err}")
    if out.returncode:
        raise StatusError(f"gh failed: {(out.stderr or out.stdout).strip() or f'exit {out.returncode}'}")
    return out.stdout


def post(repo, sha, verdict, run=subprocess.run):
    gh(post_request(repo, sha, verdict), run)


def required(repo, number, run=subprocess.run):
    try:
        base = json.loads(gh(base_request(repo, number), run))["baseRefName"]
    except (ValueError, KeyError, TypeError) as err:
        raise StatusError(f"bad PR response: {err}")
    if not isinstance(base, str):
        raise StatusError(f"bad PR response: base {base!r}")
    try:
        return requires_context(json.loads(gh(rules_request(repo, base), run)))
    except (ValueError, AttributeError, TypeError) as err:
        raise StatusError(f"bad rules response: {err}")


def main(argv=None, run=subprocess.run):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post")
    p.add_argument("repo", metavar="owner/repo")
    p.add_argument("sha")
    p.add_argument("verdict", metavar="verdict line")
    r = sub.add_parser("required")
    r.add_argument("repo", metavar="owner/repo")
    r.add_argument("number", metavar="pr number")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "post":
            post(args.repo, args.sha, args.verdict, run)
        else:
            print("yes" if required(args.repo, args.number, run) else "no")
    except StatusError as err:
        print(f"review_status: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
