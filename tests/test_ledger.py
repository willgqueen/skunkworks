import contextlib
import io
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import ledger  # noqa: E402
from tests.helpers import GIT, git, patch_git_env  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/workspace"


class Ledger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = {i["id"]: i for i in ledger.entries(FIXTURE)}

    def test_one_entry_per_task_and_merge(self):
        self.assertEqual(self.items["040"]["changes"], [
            ("Add backoff helper", [("2026-10-02", "aaa1111")]),
            ("Retry webhook sends", [("2026-10-02", "bbb2222")]),
            ("Merged", [("2026-10-03", "ccc3333")])])

    def test_decisions_and_notes(self):
        self.assertEqual(self.items["040"]["decisions"], ["Backoff library"])
        self.assertEqual(self.items["040"]["notes"], ["first use of backoff helper"])

    def test_done_item_without_commits_falls_back(self):
        self.assertEqual(self.items["034"]["changes"], [("Done", [("2026-10-23", "")])])

    def test_bootstrap_item_uses_outcome_and_done_suffix(self):
        self.assertEqual(self.items["041"]["changes"], [("Shipped in PR 9.", [("2026-10-05", "")])])

    def test_task_sha_not_doubled(self):
        # Task 1 is ticked as "Add backoff helper (aaa1111)" in the fixture.
        self.assertIn("- 2026-10-02 Add backoff helper (aaa1111)\n", ledger.render([self.items["040"]]))
        self.assertNotIn("(aaa1111) (aaa1111)", ledger.render([self.items["040"]]))

    def test_story_suffix_dropped_in_either_order(self):
        for line in ["- [x] 1. T (story: X) (abc1234)", "- [x] 1. T (abc1234) (story: X)"]:
            with self.subTest(line), tempfile.TemporaryDirectory() as tmp:
                folder = pathlib.Path(tmp) / "projects/p/items/001-x"
                folder.mkdir(parents=True)
                (folder / "item.md").write_text(item_md("001", "active", ["task 1 committed abc1234"]))
                (folder / "deliver.md").write_text(f"# Deliver: T001\n\n## Tasks\n{line}\n")
                out = ledger.render(ledger.entries(pathlib.Path(tmp)))
                self.assertIn("- 2026-10-02 T (abc1234)\n", out)
                self.assertNotIn("story:", out)

    def changes(self, deliver, status="active", log=("task 1 committed abc1234",)):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / "projects/p/items/001-x"
            folder.mkdir(parents=True)
            (folder / "item.md").write_text(item_md("001", status, log))
            (folder / "deliver.md").write_text(deliver)
            return [summary for summary, _ in ledger.entries(pathlib.Path(tmp))[0]["changes"]]

    def test_tasks_read_from_the_first_exact_heading(self):
        for deliver, summary in (("## Tasks\n- [x] 1. A\n## Tasks\n- [x] 1. B\n", "A"),
                                 ("## Tasks \n- [x] 1. A\n## Tasks\n- [x] 1. B\n", "B"),
                                 ("<!--\n## Tasks\n- [x] 1. A\n-->\n", "A"),
                                 ("## Tasks\n\n  - [x] 1. A\n", "A"),
                                 ("## Tasks", "Task 1")):
            with self.subTest(deliver=deliver):
                self.assertEqual(self.changes(deliver), [summary])

    def test_outcome_read_from_the_first_exact_heading(self):
        for deliver, summary in (("## Outcome\nA.\n## Outcome\nB.\n", "A."), ("## Outcome \nA.\n## Outcome\nB.\n", "B."),
                                 ("## Outcome\n\n  A.\n", "A."), ("## Outcome\n<!-- c -->\nA.\n", "A."),
                                 ("## Outcome\n", "Done")):
            with self.subTest(deliver=deliver):
                self.assertEqual(self.changes(deliver, "done", ("done",)), [summary])

    def test_only_a_lower_case_sha_is_dropped_from_a_task(self):
        self.assertEqual(self.changes("## Tasks\n- [x] 1. A (`abc1234`)\n"), ["A"])
        self.assertEqual(self.changes("## Tasks\n- [x] 1. A (ABC1234)\n"), ["A (ABC1234)"])

    def test_recommitted_task_is_one_entry(self):
        # The fixture logs 52bc91d twice.
        self.assertEqual(self.items["045"]["changes"], [
            ("Fix the thing", [("2026-10-04", "edc95bf"), ("2026-10-07", "52bc91d")]),
            ("Other thing", [("2026-10-05", "1111111")])])
        self.assertEqual(self.items["045"]["date"], "2026-10-07")
        out = ledger.render([self.items["045"]])
        self.assertIn("- 2026-10-07 Fix the thing (edc95bf, 52bc91d)", out)
        self.assertEqual(out.count("52bc91d"), 1)

    def test_recommitted_task_range_sees_each_commit(self):
        out = ledger.render([self.items["045"]], until="2026-10-05")
        self.assertIn("- 2026-10-04 Fix the thing (edc95bf)", out)
        self.assertNotIn("52bc91d", out)
        out = ledger.render([self.items["045"]], since="2026-10-06")
        self.assertIn("- 2026-10-07 Fix the thing (52bc91d)", out)
        self.assertNotIn("edc95bf", out)
        self.assertNotIn("Other thing", out)

    def test_outcome_skips_headings_and_tables(self):
        self.assertEqual(self.items["046"]["changes"], [("Shipped without task commits.", [("2026-10-08", "")])])

    def test_sensitive_patterns(self):
        for line in ["sk-ant-api03-abcdefghijklmnopqrst", "github_pat_11ABCDEFGHIJKLMNOPQRSTU", "ghs_abcdefghijklmnopqrstuv",
                     "glpat-abcdefghijklmnopqrstu", "password=hunter2", "Bearer abcdefghijklmnop", "~/notes",
                     "/var/folders/x", "host devbox.local", "https://wiki.corp.internal/x", "a@b.com",
                     "-----BEGIN RSA PRIVATE KEY", "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.sig"]:
            with self.subTest(line=line):
                self.assertTrue(ledger.SENSITIVE.search(line))
        for line in ["Add retry to webhook sender", "Raise limit to 1000000", "PR 7 merged (ccc3333)",
                     "loading .env.local per server", ".claude/settings.local.json", "actions/checkout@4.1.0"]:
            with self.subTest(line=line):
                self.assertFalse(ledger.SENSITIVE.search(line))

    def test_each_secret_pattern(self):
        # Made up, and joined at run time so secret scanners stay quiet.
        run = "x7" * 20
        for prefix, rest in (*((p, run) for p in ("sk-", "sk_", "pk_", "rk_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_",
                                                  "github_pat_", "glpat-", "hf_", "npm_", "AIza", "Bearer ")),
                             *((f"xox{c}-", run) for c in "abprs"), ("AKIA", "X7" * 8), ("eyJ", f"{run}.{run}.{run}"),
                             ("-----BEGIN ", "PRIVATE KEY-----"), ("-----BEGIN OPENSSH ", "PRIVATE KEY-----"),
                             ("postgres://me", ":pw@db.example/x")):
            with self.subTest(prefix=prefix):
                self.assertTrue(ledger.SECRETS.search(prefix + rest))
        for key in ("password", "passwd", "secret", "token", "api_key", "api-key", "apikey", "access_key", "private_key",
                    "client_secret", "SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "PGPASSWORD", "authToken", "clientSecret",
                    "apiKey", "privateKey"):
            for form in ("{}=x", "{} = x", "{}: x", '{{"{}": "x"}}', "{{'{}': 'x'}}", '"{{\\"{}\\": \\"x\\"}}"'):
                with self.subTest(key=key, form=form):
                    self.assertTrue(ledger.SECRETS.search(form.format(key)))

    def test_ordinary_text_is_not_a_secret(self):
        for line in ("max_tokens: 5", '"max_tokens": 5', "tokens = 3", "tokenizer = x", "secretary: Bob", "monkey = 1",
                     "keyboard: us", "primary_key = id", "sort_key=name", "key: x", "apiKeyHelper: x", "secrets: inherit",
                     "rotate the token", "the `token` field: a string", "https://db.example:5432/x", "Bearer auth",
                     "PRIVATE KEY", "task-runner-with-a-long-name", "see https://a.example/@me"):
            with self.subTest(line=line):
                self.assertIsNone(ledger.SECRETS.search(line))

    def test_heading_shows_repos(self):
        self.assertIn("· api, web · 041 Bootstrap item", ledger.render(list(self.items.values())))

    def test_changelog_filters_project_and_refuses_sensitive(self):
        import tempfile, pathlib as pl
        with tempfile.TemporaryDirectory() as d:
            out = pl.Path(d, "CHANGELOG.md")
            items = [dict(self.items["040"], project="skunkworks"), self.items["041"]]
            self.assertEqual(ledger.write_changelog(items, out), [])
            text = out.read_text()
            self.assertIn("040 Add retry", text)
            self.assertNotIn("041", text)
            leaky = [dict(self.items["040"], project="skunkworks", notes=["see /Users/someone/notes"])]
            out.unlink()
            self.assertTrue(ledger.write_changelog(leaky, out))
            self.assertTrue(ledger.write_changelog([self.items["041"]], out))  # no skunkworks entries
            self.assertFalse(out.exists())

    def test_range_and_project_filters(self):
        out = ledger.render(list(self.items.values()), since="2026-10-03", project="p")
        self.assertIn("Merged (ccc3333)", out)
        self.assertNotIn("aaa1111", out)
        self.assertEqual(ledger.render(list(self.items.values()), project="other"), "No changes in range.")


class Grants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()
        for stem, start, projects, ended in [
                ("2026-12-10-a", "2026-12-10 09:00", ["p"], "ended: 2026-12-10 13:00: 3 items parked"),
                ("2026-12-15-b", "2026-12-15 10:00", ["p", "q"], ""),
                ("2026-12-12-c", "2026-12-12 08:00", ["q"], "ended: 2026-12-12 09:00: user")]:
            (self.ws / f"grants/{stem}.md").write_text(
                f"# Grant\n\n## Words\nsecret plans\n\n## Start\n{start}\n\n## Projects\n"
                + "".join(f"- {p}\n" for p in projects) + f"\n## Ended\n<!-- ended: <date time>: <reason> -->\n{ended}\n")
        (self.ws / "projects/p/items/001-x").mkdir(parents=True)
        (self.ws / "projects/p/items/001-x/item.md").write_text(
            item_md("001", "active", ["merged abc1234 (autonomous)"]).replace("2026-10-02", "2026-12-11"))
        self.grants = ledger.board.grants(self.ws, include_ended=True)

    def render(self, **kw):
        return ledger.render(ledger.entries(self.ws), grants=self.grants, **kw)

    def test_active_and_ended_dated_by_start(self):
        self.assertEqual(self.render(), "## 2026-12-15 · p, q · Grant\n- 2026-12-15 10:00, active\n\n"
                         "## 2026-12-12 · q · Grant\n- 2026-12-12 08:00, ended 2026-12-12 09:00: user\n\n"
                         "## 2026-12-11 · p · r · 001 T001 (feature, M)\n- 2026-12-11 Merged (autonomous) (abc1234)\n\n"
                         "## 2026-12-10 · p · Grant\n- 2026-12-10 09:00, ended 2026-12-10 13:00: 3 items parked\n")

    def test_range_and_project(self):
        out = self.render(since="2026-12-11", until="2026-12-14", project="q")
        self.assertEqual(out, "## 2026-12-12 · q · Grant\n- 2026-12-12 08:00, ended 2026-12-12 09:00: user\n")
        self.assertEqual(self.render(since="2026-12-16"), "No changes in range.")
        self.assertNotIn("Grant", self.render(project="r"))

    def test_words_never_shown(self):
        self.assertNotIn("secret plans", self.render())

    def test_autonomous_merge_counts_as_merged(self):
        self.assertTrue(ledger.entries(self.ws)[0]["merged"])


def item_md(id_, status, log):
    return (f"---\nid: \"{id_}\"\ntitle: T{id_}\nkind: feature\nstatus: {status}\nphase: deliver\nsize: M\n"
            f"repos: [r]\ncreated: 2026-10-01\nupdated: 2026-10-03\n---\n\n## Log\n" + "".join(f"- 2026-10-02: {l}\n" for l in log))


class LocalConfigItems(unittest.TestCase):
    CHANGE_ID = "0123456789abcdef0123456789abcdef01234567"
    APPLIED = f"task 1 applied {CHANGE_ID} · 1 files, +2/-0"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)

    def entries(self, status, *log):
        folder = self.ws / "archive/skunkworks/001-x"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "item.md").write_text(item_md("001", status, log).replace("repos: [r]", "repos: []")
                                        .replace("2026-10-02: done", "2026-10-04: done"))
        (folder / "deliver.md").write_text("## Tasks\n- [x] 1. Edit /Users/someone/.claude/settings.json for Acmecorp\n\n"
                                           "## Outcome\n/Users/someone/.claude/agents/acmecorp.md: created for Acmecorp\n")
        (folder / "develop.md").write_text("### D1: Acmecorp's agent in /Users/someone/.claude\n- **Kind:** significant\n")
        return ledger.entries(self.ws)

    def test_closed_item_has_one_fixed_line_the_changelog_accepts(self):
        entry = "## 2026-10-04 · skunkworks · no repo · 001 T001 (feature, M)\n- 2026-10-04 Local config changed\n"
        for lines in ((self.APPLIED,), (), (self.APPLIED, "task 2 committed abc1234 · 1 files, +1/-0")):
            with self.subTest(lines=lines):
                self.entries("done", *lines, "ledger: Acmecorp's agent in /Users/someone/.claude", "done")
                with mock.patch.object(ledger, "ROOT", self.ws), contextlib.redirect_stdout(io.StringIO()), \
                        mock.patch.object(sys, "argv", ["ledger.py", "--workspace", str(self.ws), "--changelog"]):
                    self.assertEqual(ledger.main(), 0)
                self.assertEqual((self.ws / "CHANGELOG.md").read_text().split("\n\n", 2)[2], entry + "\n")

    def test_applied_changes_of_an_open_item_are_not_listed(self):
        self.assertEqual(self.entries("active", self.APPLIED), [])

    def test_closed_item_with_commits_or_a_merge_keeps_them(self):
        for line, change in (("task 2 committed abc1234", ("Task 2", [("2026-10-02", "abc1234")])),
                             ("merged abc1234", ("Merged", [("2026-10-02", "abc1234")]))):
            with self.subTest(line=line):
                [item] = self.entries("done", line, "ledger: a note", "done")
                self.assertEqual((item["changes"], item["notes"]), ([change], ["a note"]))


class Changelog(unittest.TestCase):
    def setUp(self):
        patch_git_env(self, **GIT)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        ws = self.root / "workspace"
        self.repo = ws / "worktrees/skunkworks/feat/x"
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "docs/criteria.md").write_text("- **Generated files** (written only by scripts): `CHANGELOG.md`.\n")
        git(self.repo, "init", "-q")
        base = self.commit("docs/criteria.md", "base")
        task = self.commit("a.py", "add a")
        for folder, id_, status, log in [
                ("projects/skunkworks/items/085-open", "085", "active", [f"task 1 committed {task} · 1 files, +1/-0"]),
                ("projects/skunkworks/items/086-other", "086", "active", ["task 1 committed bbb2222"]),
                ("projects/skunkworks/items/087-merged", "087", "active", ["task 1 committed ccc3333", "merged ddd4444"]),
                ("archive/skunkworks/088-done", "088", "done", ["task 1 committed eee5555", "done"]),
                ("projects/skunkworks/items/089-empty", "089", "active", ["started"]),
                ("projects/p/items/090-elsewhere", "090", "active", ["task 1 committed fff6666"])]:
            (ws / folder).mkdir(parents=True)
            (ws / folder / "item.md").write_text(item_md(id_, status, log))
        self.deliver = ws / "projects/skunkworks/items/085-open/deliver.md"
        self.plan(f"feat/x, from main @ {base}")
        self.ws = ws
        self.out = self.repo / "CHANGELOG.md"

    def commit(self, name, subject):
        path = self.repo / name
        path.write_text(path.read_text() + "x" if path.exists() else "x")
        git(self.repo, "add", name)
        git(self.repo, "commit", "-qm", subject)
        return git(self.repo, "rev-parse", "--short", "HEAD")

    def plan(self, branch):
        self.deliver.write_text(f"# Deliver: T085\n\n## Plan\n- **Worktree:** workspace/worktrees/skunkworks/feat/x\n"
                                f"- **Branch:** {branch}\n\n## Tasks\n- [x] 1. Add a\n")

    def run_main(self, *args, root=None):
        err = io.StringIO()
        with mock.patch.object(ledger, "ROOT", root or self.repo), \
                mock.patch.object(sys, "argv", ["ledger.py", "--workspace", str(self.ws), *args]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            try:
                code = ledger.main()
            except SystemExit as e:
                code = e.code
        return code, err.getvalue()

    def assertNotWritten(self, expected, *args, **kw):
        code, err = self.run_main("--changelog", "--item", "85", *args, **kw)
        self.assertEqual(code, 1)
        self.assertIn(expected, err)
        self.assertFalse(self.out.exists())

    def test_changelog_lists_done_or_merged_items_and_the_named_one(self):
        for args, listed, left_out in ((("--item", "85"), ("085", "087", "088"), ("086", "089", "090")),
                                       ((), ("087", "088"), ("085", "086"))):
            with self.subTest(args=args):
                self.out.unlink(missing_ok=True)
                self.assertEqual(self.run_main("--changelog", *args)[0], 0)
                text = self.out.read_text()
                for id_ in listed:
                    self.assertIn(f"{id_} T{id_}", text)
                for id_ in left_out:
                    self.assertNotIn(f"{id_} T{id_}", text)

    def test_padded_and_unpadded_item_match(self):
        self.run_main("--changelog", "--item", "85")
        first = self.out.read_text()
        self.run_main("--changelog", "--item", "085")
        self.assertEqual(self.out.read_text(), first)

    def test_changelog_leaves_grants_out(self):
        (self.ws / "grants").mkdir()
        (self.ws / "grants/2026-10-02-run.md").write_text(
            "# Grant\n\n## Words\nkeep going\n\n## Start\n2026-10-02 10:00\n\n## Projects\n- skunkworks\n\n## Ended\n")
        self.assertEqual(self.run_main("--changelog")[0], 0)
        self.assertNotIn("Grant", self.out.read_text())
        with mock.patch.object(sys, "argv", ["ledger.py", "--workspace", str(self.ws)]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            ledger.main()
        self.assertIn("## 2026-10-02 · skunkworks · Grant\n- 2026-10-02 10:00, active", out.getvalue())

    def test_unknown_item_writes_nothing(self):
        for item in ("99", "090", "abc"):
            with self.subTest(item=item):
                code, err = self.run_main("--changelog", "--item", item)
                self.assertEqual(code, 1)
                self.assertIn("no skunkworks item", err)
                self.assertFalse(self.out.exists())

    def test_unlogged_commit_writes_nothing(self):
        sha = self.commit("b.py", "add b")
        self.assertNotWritten(f"- {sha[:7]} add b")

    def test_mixed_generated_commit_writes_nothing(self):
        (self.repo / "CHANGELOG.md").write_text("x")
        (self.repo / "c.py").write_text("x")
        git(self.repo, "add", "CHANGELOG.md", "c.py")
        git(self.repo, "commit", "-qm", "add c")
        self.out.unlink()
        self.assertNotWritten(f"- {git(self.repo, 'rev-parse', '--short', 'HEAD')} add c")

    def test_generated_only_commit_needs_no_task_line(self):
        self.commit("CHANGELOG.md", "regenerate the changelog")
        self.assertEqual(self.run_main("--changelog", "--item", "85")[0], 0)
        self.assertIn("085 T085", self.out.read_text())

    def test_no_base_sha_writes_nothing(self):
        self.plan("feat/x")
        self.assertNotWritten("can't check: no base sha")

    def test_root_not_the_items_worktree_writes_nothing(self):
        self.assertNotWritten("can't check: not run from the item's worktree", root=self.root)
        self.assertFalse((self.root / "CHANGELOG.md").exists())

    def test_no_git_writes_nothing(self):
        with mock.patch.dict(os.environ, {"PATH": str(self.root / "empty")}):
            self.assertNotWritten("can't check: git unavailable")
        shutil.rmtree(self.repo / ".git")
        self.assertNotWritten("can't check: git log failed")

    def test_item_without_changelog_is_an_argument_error(self):
        code, err = self.run_main("--item", "85")
        self.assertEqual(code, 2)
        self.assertIn("--item requires --changelog", err)

    def test_plain_ledger_lists_every_item(self):
        items = ledger.entries(self.ws)
        out = ledger.render(items)
        for id_ in ("085", "086", "087", "088", "090"):
            self.assertIn(f"{id_} T{id_}", out)

    def test_sensitive_and_empty_checks_still_apply(self):
        items = ledger.entries(self.ws)
        leaky = [dict(i, notes=["see /Users/someone/notes"]) for i in items]
        self.assertTrue(ledger.write_changelog(leaky, self.out, "85"))
        self.assertTrue(ledger.write_changelog([i for i in items if i["project"] != "skunkworks"], self.out, "85"))
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
