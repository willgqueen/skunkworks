import contextlib
import io
import json
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import review_status  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"


class FakeGh:
    def __init__(self, *stdouts, returncode=0, stderr="", error=None):
        self.outs = [subprocess.CompletedProcess([], 0, o, "") for o in stdouts[:-1]]
        self.outs.append(subprocess.CompletedProcess([], returncode, stdouts[-1] if stdouts else "", stderr))
        self.error = error
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if self.error:
            raise self.error
        return self.outs[min(len(self.calls), len(self.outs)) - 1]


def pr(base="main"):
    return json.dumps({"baseRefName": base})


def rule(*contexts, kind="required_status_checks"):
    return {"type": kind, "parameters": {"required_status_checks": [{"context": c} for c in contexts]}}


def run_main(*args, run):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = review_status.main(list(args), run)
    return code, out.getvalue(), err.getvalue()


class PostRequest(unittest.TestCase):
    def fields(self, verdict, sha=SHA):
        cmd = review_status.post_request("o/r", sha, verdict)
        self.assertEqual(cmd[:5], ["gh", "api", "-X", "POST", f"repos/o/r/statuses/{sha}"])
        return dict(cmd[i + 1].split("=", 1) for i, a in enumerate(cmd) if a == "-f")

    def test_passed_is_success(self):
        f = self.fields(f"review: passed at {SHA[:7]}")
        self.assertEqual(f, {"state": "success", "context": "skunkworks/review",
                             "description": f"review: passed at {SHA[:7]}"})

    def test_other_verdicts_fail(self):
        for verdict in ("review: failed at abc1234", "review: incomplete", "passed"):
            self.assertEqual(self.fields(verdict)["state"], "failure", verdict)

    def test_short_sha(self):
        self.fields("review: passed", sha="abc1234")

    def test_upper_case_sha(self):
        self.fields("review: passed", sha="ABCDEF1")

    def test_description_cut_to_140(self):
        verdict = "review: failed · " + "x" * 200
        self.assertEqual(self.fields(verdict)["description"], verdict[:140])

    def test_rejects_bad_args(self):
        for repo, sha, verdict in (("o/r", "abc123", "v"), ("o/r", "xyz1234", "v"), ("o/r", "a" * 41, "v"),
                                   ("or", SHA, "v"), ("o/r/x", SHA, "v"), ("-o/r", SHA, "v"), ("../r", SHA, "v"),
                                   ("o/r", SHA, "-v"), ("o/r", SHA, " ")):
            with self.assertRaises(review_status.StatusError, msg=(repo, sha, verdict)):
                review_status.post_request(repo, sha, verdict)


class Rules(unittest.TestCase):
    def test_base_request(self):
        self.assertEqual(review_status.base_request("o/r", "12"),
                         ["gh", "pr", "view", "12", "-R", "o/r", "--json", "baseRefName"])
        for number in ("", "-1", "1a", "#1", "١"):
            with self.assertRaises(review_status.StatusError, msg=number):
                review_status.base_request("o/r", number)

    def test_request(self):
        self.assertEqual(review_status.rules_request("o/r", "feat/x"),
                         ["gh", "api", "repos/o/r/rules/branches/feat/x?per_page=100"])
        for branch in ("-x", "a..b", "a b", "a?b"):
            with self.assertRaises(review_status.StatusError, msg=branch):
                review_status.rules_request("o/r", branch)

    def test_request_quotes_branch_keeping_slash(self):
        self.assertEqual(review_status.rules_request("o/r", "feat/a#b%c"),
                         ["gh", "api", "repos/o/r/rules/branches/feat/a%23b%25c?per_page=100"])

    def test_parsing(self):
        cases = [([rule("ci", "skunkworks/review")], True),
                 ([rule("ci"), {"type": "pull_request"}], False),
                 ([rule("skunkworks/review", kind="other")], False),
                 ([{"type": "required_status_checks"}], False),
                 ([], False)]
        for rules, want in cases:
            self.assertIs(review_status.requires_context(rules), want, rules)


class Main(unittest.TestCase):
    def test_post_sends(self):
        gh = FakeGh()
        self.assertEqual(run_main("post", "o/r", SHA, "review: passed", run=gh), (0, "", ""))
        self.assertEqual(gh.calls, [review_status.post_request("o/r", SHA, "review: passed")])

    def test_required_prints(self):
        for rules, want in (([rule("skunkworks/review")], "yes\n"), ([rule("ci")], "no\n")):
            gh = FakeGh(pr("release/1"), json.dumps(rules))
            self.assertEqual(run_main("required", "o/r", "7", run=gh), (0, want, ""))
            self.assertEqual(gh.calls, [review_status.base_request("o/r", "7"),
                                        review_status.rules_request("o/r", "release/1")])

    def test_required_bad_number(self):
        gh = FakeGh()
        code, _, err = run_main("required", "o/r", "main", run=gh)
        self.assertEqual((code, gh.calls), (1, []))
        self.assertIn("bad PR number", err)

    def test_required_rejects_bad_responses(self):
        for reason, calls, responses in (
                ("bad branch", 1, [(pr(base), "[]") for base in ("-x", "a..b", "a b")]),
                ("bad PR response", 1, [(out, "[]") for out in ("not json", "{}", "[1]", '{"baseRefName": 1}')]),
                ("bad rules response", None, [(pr(), out) for out in ("not json", '{"message": "x"}', "[1]")])):
            for stdouts in responses:
                with self.subTest(stdouts=stdouts):
                    gh = FakeGh(*stdouts)
                    code, _, err = run_main("required", "o/r", "7", run=gh)
                    self.assertEqual(code, 1)
                    self.assertIn(reason, err)
                    if calls:
                        self.assertEqual(len(gh.calls), calls)

    def test_rules_failure(self):
        code, out, err = run_main("required", "o/r", "7", run=FakeGh(pr(), "", returncode=1, stderr="HTTP 403\n"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("gh failed: HTTP 403", err)

    def test_gh_failures(self):
        cases = [(FakeGh(returncode=1, stderr="HTTP 404: Not Found\n"), "gh failed: HTTP 404: Not Found"),
                 (FakeGh(returncode=4), "gh failed: exit 4"),
                 (FakeGh(error=FileNotFoundError("no gh")), "can't run gh: no gh")]
        for gh, reason in cases:
            for args in (("post", "o/r", SHA, "review: passed"), ("required", "o/r", "7")):
                code, out, err = run_main(*args, run=gh)
                self.assertEqual((code, out), (1, ""), args)
                self.assertIn(reason, err)

    def test_bad_args_exit_nonzero(self):
        code, _, err = run_main("post", "o/r", "nothex!", "review: passed", run=FakeGh())
        self.assertEqual(code, 1)
        self.assertIn("bad sha", err)


if __name__ == "__main__":
    unittest.main()
