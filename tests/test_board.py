import contextlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import staleness  # noqa: E402
from tests.helpers import GIT, git, patch_git_env  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/workspace"


def setUpModule():
    tmp = tempfile.TemporaryDirectory()
    patch = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
    patch.start()
    unittest.addModuleCleanup(patch.stop)
    unittest.addModuleCleanup(tmp.cleanup)


class ItemFile(unittest.TestCase):
    FIELDS = 'id: "001"\ntitle: T\nkind: task\nstatus: active\nphase: deliver\nsize: S'

    def parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "item.md"
            path.write_text(text)
            return board.parse_item(path)

    def test_closing_line_must_end_with_a_newline(self):
        self.assertEqual(self.parse(f"---\n{self.FIELDS}\n---\n")[0]["id"], "001")
        for close in ("---", "--- x\n"):
            with self.subTest(close=close), self.assertRaisesRegex(ValueError, "no frontmatter"):
                self.parse(f"---\n{self.FIELDS}\n{close}")

    def test_quotes_comments_and_empty_values(self):
        meta = self.parse(f"---\n{self.FIELDS}\na: \"x # y\" # z\nb: x # y\nc: x#y\nd:\ne: # y\nf: 'x'\n"
                          "g: h: i\n  j-k : l\nno colon\n---\n")[0]
        self.assertEqual({k: meta[k] for k in meta if k not in ("id", "title", "kind", "status", "phase", "size")},
                         {"a": "x # y", "b": "x", "c": "x#y", "d": "", "e": "# y", "f": "'x'", "g": "h: i", "j-k": "l"})

    def test_log_joins_repeated_and_trailing_space_headings(self):
        log = self.parse(f"---\n{self.FIELDS}\n---\n- 2026-01-01: before\n## Log\n- 2026-01-02: a\n## Other\n"
                         "- 2026-01-03: other\n## Log  \n- 2026-01-04: b\n### Log\n- 2026-01-05: c\n"
                         "## Logs\n- 2026-01-06: logs\n")[1]
        self.assertEqual(log, [("2026-01-02", "a"), ("2026-01-04", "b"), ("2026-01-05", "c")])

    def test_log_reads_through_comments(self):
        log = self.parse(f"---\n{self.FIELDS}\n---\n<!--\n## Log\n- 2026-01-01: a\n-->\n- 2026-01-02: b\n")[1]
        self.assertEqual(log, [("2026-01-01", "a"), ("2026-01-02", "b")])


class NextActionTable(unittest.TestCase):
    """One case per row of docs/process.md#next-action, plus edge cases."""

    TODAY = board.datetime.date(2026, 10, 23)
    CRITERIA = ROOT / "tests/fixtures/criteria-stale.md"

    @classmethod
    def setUpClass(cls):
        items, cls.problems = board.collect(FIXTURE, cls.TODAY, cls.CRITERIA)
        cls.items = {i["id"]: i for i in items}

    def expect(self, item_id, action, waiting):
        item = self.items[item_id]
        self.assertEqual((item["next"], item["waiting_on"]), (action, waiting))

    def test_blocked(self):
        self.expect("001", "Resolve the block (tests fail), then resume", "you")

    def test_declined_approval_names_skill(self):
        self.expect("066", "Re-approve or revise (/define)", "you")
        self.expect("067", "Re-approve (/deliver)", "you")
        meta = {"status": "blocked", "phase": "define", "kind": "feature", "size": "M"}
        log = [("2026-10-23", "blocked: define approval declined: no"), ("2026-10-24", "blocked: tests fail")]
        self.assertEqual(board.next_action(meta, log), ("Resolve the block (tests fail), then resume", "you"))
        for phase in ("discover", "develop"):
            log = [("2026-10-23", f"blocked: {phase} approval declined: no")]
            self.assertEqual(board.next_action({**meta, "phase": phase}, log), (f"Re-approve or revise (/{phase})", "you"))

    def test_not_drafted(self):
        self.expect("002", "Run /define", "claude")

    def test_reopened(self):
        self.expect("003", "Revise define.md (/define)", "claude")

    def test_drafted_waits_on_user(self):
        self.expect("004", "Answer and approve the discover gate", "you")

    def test_approved_routes_by_size(self):
        self.expect("005", "Run /develop", "claude")

    def test_deliver_unauthorized(self):
        self.expect("006", "Run /deliver: plan, then one approval", "claude")

    def test_review_waits_for_merge(self):
        self.expect("007", "Merge, or resume /deliver", "you")

    def test_deliver_resume(self):
        self.expect("008", "Resume /deliver", "claude")

    def test_waived_counts_as_approved(self):
        self.expect("009", "Run /deliver", "claude")

    def test_waiting_on_you(self):
        self.expect("012", "AC3 pending (needs a GPU)", "you")

    def test_parked_in_planning_phase(self):
        self.expect("060", "which store, A or B?", "you")

    def test_later_line_clears_parked(self):
        self.expect("061", "Answer and approve the define gate", "you")
        meta = {"status": "proposed", "phase": "define", "kind": "feature", "size": "M"}
        parked = [("2026-10-23", "define drafted"), ("2026-10-23", "waiting on you: ")]
        self.assertEqual(board.next_action(meta, parked), ("See the log", "you"))
        self.assertEqual(board.next_action(meta, parked + [("2026-10-24", "define approved")]),
                         ("Run /deliver", "claude"))

    def test_deliver_parked_rule_unchanged(self):
        self.expect("062", "AC2 pending", "you")
        self.expect("063", "merge once AC2 is checked · review auto-decisions in the merge report", "you")

    def test_answered_returns_to_claude(self):
        self.expect("064", "Apply the answers (/define)", "claude")
        self.expect("065", "Resume /deliver", "claude")
        meta = {"status": "active", "phase": "deliver", "kind": "feature", "size": "M"}
        parked = [("2026-10-23", "waiting on you: approve the plan")]
        self.assertEqual(board.next_action(meta, parked), ("approve the plan", "you"))
        self.assertEqual(board.next_action(meta, parked + [("2026-10-23", "answered: approve the plan → authorize")]),
                         ("Run /deliver: plan, then one approval", "claude"))

    def test_parked_item_stays_parked_until_unparked(self):
        meta = {"status": "active", "phase": "define", "kind": "feature", "size": "M"}
        parked = [("2026-10-23", "define drafted"), ("2026-10-23", "waiting on you: which store?")]
        answered = ("2026-10-24", "answered: which store? → A")
        self.assertEqual(board.next_action(meta, parked), ("which store?", "you"))
        self.assertEqual(board.next_action(meta, parked + [answered]), ("Apply the answers (/define)", "claude"))
        meta = {**meta, "phase": "deliver"}
        parked = [("2026-10-23", "deliver authorized: plan"), ("2026-10-23", "waiting on you: which store?")]
        self.assertEqual(board.next_action(meta, parked), ("which store?", "you"))
        self.assertEqual(board.next_action(meta, parked + [answered]), ("Resume /deliver", "claude"))
        self.assertEqual(board.next_action(meta, parked + [("2026-10-24", "note: x")]), ("which store?", "you"))

    def test_go_line_keeps_next_action(self):
        self.expect("070", "Apply the answers (/define)", "claude")
        parked = ("2026-10-23", "waiting on you: which store?")
        answered = ("2026-10-24", "answered: which store? → A")
        cases = (("define", ("2026-10-23", "define drafted"), "Apply the answers (/define)"),
                 ("deliver", ("2026-10-23", "deliver authorized: plan"), "Resume /deliver"))
        for go in ("go: told ABC-1, ABC-2", "go: start it anyway"):
            for phase, before, resume in cases:
                with self.subTest(go=go, phase=phase):
                    meta = {"status": "active", "phase": phase, "kind": "feature", "size": "M"}
                    log = [before, parked, ("2026-10-24", go)]
                    self.assertEqual(board.next_action(meta, log), ("which store?", "you"))
                    log = [before, parked, answered, ("2026-10-24", go)]
                    self.assertEqual(board.next_action(meta, log), (resume, "claude"))

    def test_grant_waiver_flags_auto_decisions(self):
        meta = {"status": "active", "phase": "deliver", "kind": "feature", "size": "M"}
        log = [("2026-10-23", "deliver authorized: x"), ("2026-10-23", "review: passed @abc1234")]
        self.assertEqual(board.next_action(meta, log), ("Merge, or resume /deliver", "you"))
        self.assertEqual(board.next_action(meta, [("2026-10-23", "define waived: grant: keep going")] + log),
                         ("Merge, or resume /deliver · review auto-decisions in the merge report", "you"))
        self.assertEqual(board.next_action(meta, [("2026-10-23", "define waived: user said skip")] + log),
                         ("Merge, or resume /deliver", "you"))

    def test_waiting_on_items(self):
        self.expect("013", "Wait for items 014, 015", "items")

    def test_deliver_waiver_ignored(self):
        self.expect("014", "Run /deliver: plan, then one approval", "claude")

    def test_revised_after_approval_stays_approved(self):
        self.expect("015", "Run /deliver", "claude")

    def test_unblocked_resumes(self):
        self.expect("018", "Resume /deliver", "claude")

    def test_merged_resumes_to_close(self):
        self.expect("019", "Resume /deliver", "claude")

    def test_revised_waits_on_user(self):
        self.expect("020", "Answer and approve the define gate", "you")

    def test_off_path_phase_routes_to_deliver(self):
        self.expect("022", "Run /deliver", "claude")

    def test_unfinished_dependency_keeps_own_action(self):
        self.expect("032", "Run /define · after 031", "claude")
        self.expect("054", "Revise define.md (/define) · after 031", "claude")
        self.expect("055", "Run /develop · after 031", "claude")

    def test_unfinished_dependency_keeps_gate_on_user(self):
        self.expect("053", "Answer and approve the define gate · after 031", "you")

    def test_unfinished_dependency_waits_at_deliver(self):
        self.expect("056", "Wait for items 031", "items")
        self.expect("057", "Wait for items 031", "items")
        self.expect("058", "Wait for items 031", "items")

    def test_blocked_beats_dependency(self):
        self.expect("059", "Resolve the block (tests fail), then resume", "you")

    def test_done_dependency_is_met(self):
        self.expect("033", "Run /define", "claude")

    def test_children_nested_with_progress(self):
        order = [i["id"] for i in board.collect(FIXTURE, self.TODAY, self.CRITERIA)[0]]
        self.assertEqual(order[order.index("030"):order.index("030") + 5], ["030", "031", "036", "032", "033"])
        self.assertEqual(self.items["036"]["depth"], 2)
        self.assertEqual(self.items["037"]["depth"], 0)
        self.assertTrue(self.items["030"]["next"].endswith("children: 1/4"))
        self.assertEqual(self.items["031"]["depth"], 1)

    def test_archived_dependency_is_met(self):
        self.expect("035", "Run /define", "claude")

    def test_incomplete_review_is_finished_first(self):
        self.expect("044", "Finish the review (/review)", "claude")

    def test_failed_review_asks_to_fix(self):
        self.expect("038", "Fix the findings (/deliver), or accept them", "you")

    def test_auto_approved_counts_as_approved(self):
        self.expect("045", "Run /develop", "claude")

    def test_reopened_after_auto_approval(self):
        self.expect("046", "Revise define.md (/define)", "claude")

    def test_standing_authorization_counts(self):
        self.expect("047", "Resume /deliver", "claude")

    def test_auto_decisions_flagged_at_merge(self):
        self.expect("048", "Merge, or resume /deliver · review auto-decisions in the PR", "you")
        self.expect("049", "merge PR u · review auto-decisions in the PR", "you")
        self.expect("050", "merge PR v · review auto-decisions in the PR", "you")
        self.expect("052", "merge branch b · review auto-decisions in the merge report", "you")
        self.expect("007", "Merge, or resume /deliver", "you")
        self.expect("012", "AC3 pending (needs a GPU)", "you")

    def test_auto_flag_only_on_merge_waits(self):
        self.expect("051", "answer the host question", "you")

    def test_render_and_json_fields(self):
        items, problems = board.collect(FIXTURE, self.TODAY, self.CRITERIA)
        self.assertIn("| ↳ ↳ 036 |", board.render(items, problems, 0, []))
        self.assertEqual((self.items["032"]["parent"], self.items["032"]["depends_on"]), ("030", ["031"]))

    def test_items_without_tickets_field(self):
        self.assertEqual({i for i, item in self.items.items() if item["tickets"] != []}, set())
        self.assertFalse([p for p in self.problems if "tickets" in p])

    def test_stale_items(self):
        at_30 = {i["id"] for i in board.collect(FIXTURE, self.TODAY + board.datetime.timedelta(days=30), self.CRITERIA)[0] if i["stale"]}
        self.assertNotIn("002", at_30)
        later = board.collect(FIXTURE, self.TODAY + board.datetime.timedelta(days=31), self.CRITERIA)[0]
        stale = {i["id"] for i in later if i["stale"]}
        self.assertIn("002", stale)  # its only recent line is a handoff line
        self.assertIn("043", stale)  # no log lines: falls back to created
        self.assertIn("004", stale)  # active items count too
        self.assertNotIn("001", stale)  # blocked items aren't stale
        self.assertEqual({i for i, item in self.items.items() if item["stale"]}, {"043"})

    def test_done_lines(self):
        for line in ["done", "done (note)", "delivered; done"]:
            self.assertTrue(board.is_done_line(line), line)
        for line in ["waiting on you: confirm task 2 is done", "child 018 done", "define waived: done in 012"]:
            self.assertFalse(board.is_done_line(line), line)

    def test_find_workspace_from_worktree(self):
        nested = FIXTURE.parent / "workspace/worktrees/repo/branch"
        self.assertEqual(board.find_workspace(nested), FIXTURE)

    def test_titles_keep_hash(self):
        self.assertEqual(self.items["016"]["title"], "Add C# bindings")
        self.assertEqual(self.items["017"]["title"], "Fix crash in #42")

    def test_done_hidden_and_unreadable_reported(self):
        self.assertNotIn("010", self.items)
        self.assertNotIn("021", self.items)
        self.assertTrue(any("011-k" in p for p in self.problems))

    def test_bad_date_reported_not_fatal(self):
        self.assertIn("042", self.items)
        self.assertTrue(any("bad date" in p for p in self.problems))

    def test_stale_line_rendered(self):
        later = self.TODAY + board.datetime.timedelta(days=31)
        items, problems = board.collect(FIXTURE, later, self.CRITERIA)
        stale_line = next(l for l in board.render(items, problems, 0, []).splitlines() if l.startswith("Stale: "))
        self.assertIn("p/002", stale_line)

    def test_waiting_only_rows_waiting_on_you(self):
        items = board.collect(FIXTURE, self.TODAY, self.CRITERIA)[0]
        out = board.render_waiting(items)
        self.assertIn("| ID | Title |", out)
        self.assertIn("| 001 |", out)
        self.assertNotIn("| 002 |", out)
        self.assertEqual(sum(l.startswith("| ") for l in out.splitlines()) - 1,
                         sum(i["waiting_on"] == "you" for i in items))
        self.assertEqual(board.render_waiting([i for i in items if i["waiting_on"] != "you"]),
                         "Nothing is waiting on you.")

    def test_waiting_lists_problems_and_flat_rows(self):
        items, problems = board.collect(FIXTURE, self.TODAY, self.CRITERIA)
        out = board.render_waiting(items, problems).splitlines()
        self.assertEqual([l for l in out if l.startswith("Problem: ")], [f"Problem: {p}" for p in problems])
        self.assertTrue(problems and out[-1].startswith("Problem: "))
        self.assertNotIn("↳", "\n".join(out))
        nested = {**items[0], "waiting_on": "you", "depth": 2}
        self.assertNotIn("↳", board.render_waiting([nested]))
        self.assertEqual(board.render_waiting([], ["x: bad"]), "Nothing is waiting on you.\nProblem: x: bad")

    def test_waiting_output_unchanged(self):
        items, problems = board.collect(FIXTURE, self.TODAY, self.CRITERIA)
        self.assertEqual(board.render_waiting(items, problems) + "\n",
                         (ROOT / "tests/fixtures/waiting.txt").read_text(encoding="utf-8"))

    def test_waiting_selects_items_waiting_on_you(self):
        items = board.collect(FIXTURE, self.TODAY, self.CRITERIA)[0]
        self.assertEqual([i["id"] for i in board.waiting(items)],
                         ["001", "059", "066", "067", "004", "007", "012", "020", "038", "048", "049", "050", "051",
                          "052", "053", "060", "061", "062", "063"])

    def test_order_within_project(self):
        groups = [i["group"] for i in board.collect(FIXTURE, self.TODAY, self.CRITERIA)[0] if i["depth"] == 0]
        self.assertEqual(groups, sorted(groups, key=board.ORDER.get))


class StaleProjects(unittest.TestCase):
    TODAY = board.datetime.date(2026, 10, 23)
    CRITERIA = ROOT / "tests/fixtures/criteria-stale.md"
    FLAGGED = [("p", "2026-09-22"), ("pbaddate", None), ("pcomment", "2026-01-01"), ("pmissing", "missing"),
               ("pnodate", None)]

    def run_main(self, root, *args):
        out = io.StringIO()
        with mock.patch.object(board, "ROOT", root), mock.patch.object(sys, "argv", ["board.py", "--workspace", str(FIXTURE), *args]), \
                contextlib.redirect_stdout(out):
            board.main()
        return out.getvalue()

    def test_flagged_sorted_by_name(self):
        self.assertEqual(board.stale_projects(FIXTURE, self.TODAY, self.CRITERIA), self.FLAGGED)

    def test_exactly_n_days_not_flagged(self):
        names = [n for n, _ in board.stale_projects(FIXTURE, self.TODAY, self.CRITERIA)]
        self.assertNotIn("pexact", names)
        later = board.stale_projects(FIXTURE, self.TODAY + board.datetime.timedelta(days=1), self.CRITERIA)
        self.assertIn(("pexact", "2026-09-23"), later)

    def test_none_yet_repos_never_flagged(self):
        self.assertNotIn("pnone", [n for n, _ in board.stale_projects(FIXTURE, board.datetime.date(2030, 1, 1), self.CRITERIA)])

    def test_unreadable_threshold_flags_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(board.stale_projects(FIXTURE, self.TODAY, pathlib.Path(tmp) / "missing.md"), [])

    def test_zero_threshold_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "criteria.md").write_text("last refreshed more than 0 days ago\n")
            for name, date in (("today", "2026-10-23"), ("yesterday", "2026-10-22")):
                (root / "projects" / name).mkdir(parents=True)
                (root / "projects" / name / "project.md").write_text(f"_Last refreshed: {date}_\n")
            problems = []
            self.assertEqual(board.stale_projects(root, self.TODAY, root / "criteria.md", problems),
                             [("yesterday", "2026-10-22")])
            self.assertEqual(problems, [])

    def test_unreadable_project_md_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = pathlib.Path(tmp)
            (workspace / "projects/bad").mkdir(parents=True)
            (workspace / "projects/bad/project.md").write_bytes(b"\xff\xfe\x00")
            problems = []
            self.assertEqual(board.stale_projects(workspace, self.TODAY, self.CRITERIA, problems), [])
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith("projects/bad/project.md: "))
            self.assertIn("Problem: projects/bad/project.md: ", board.render([], problems, 0, []))

    def test_none_yet_read_from_the_first_repos_section_before_comments_go(self):
        for body, flagged in (("## Repos\nNone yet\n<!-- a\nb -->\n## Repos\n- r: /r\n", False),
                              ("## Repos\n- r: /r\n## Repos\nnone yet\n", True),
                              ("## Repos \nnone yet\n", True),
                              ("## Repos\n", True),
                              ("## Repos\nnone yet\n<!--\n## Old\n-->\n", True)):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                folder = pathlib.Path(tmp) / "projects/q"
                folder.mkdir(parents=True)
                (folder / "project.md").write_text(body)
                self.assertEqual(board.stale_projects(pathlib.Path(tmp), self.TODAY, self.CRITERIA),
                                 [("q", None)] if flagged else [])

    def test_line_rendered_after_stale_items(self):
        later = self.TODAY + board.datetime.timedelta(days=31)
        items, problems = board.collect(FIXTURE, later, self.CRITERIA)
        projects = board.stale_projects(FIXTURE, later, self.CRITERIA)
        lines = board.render(items, problems, 0, [], projects).splitlines()
        self.assertEqual(lines[1 + next(i for i, l in enumerate(lines) if l.startswith("Stale: "))],
                         "Stale project.md (refresh with /repo-context): p (2026-09-22), pbaddate (no refresh date), "
                         "pcomment (2026-01-01), pexact (2026-09-23), pmissing (missing), pnodate (no refresh date)")

    def test_no_line_when_nothing_flagged(self):
        self.assertNotIn("Stale project.md", board.render([], [], 0, []))

    def test_json_and_missing_threshold_problem(self):
        data = json.loads(self.run_main(ROOT, "--json"))
        flagged = {e["project"]: e["refreshed"] for e in data["stale_projects"]}
        self.assertEqual((flagged["p"], flagged["pmissing"], flagged["pnodate"], "pnone" in flagged),
                         ("2026-09-22", "missing", None, False))
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "docs").mkdir()
            (pathlib.Path(tmp) / "docs/criteria.md").write_text("no thresholds\n")
            text = self.run_main(pathlib.Path(tmp))
            self.assertIn("Problem: can't read the stale project.md threshold in docs/criteria.md#context", text)
            self.assertNotIn("Stale project.md", text)
            self.assertEqual(json.loads(self.run_main(pathlib.Path(tmp), "--json"))["stale_projects"], [])


class CalibrationDue(unittest.TestCase):
    CRITERIA = ("**When:** after 2 items have reached `done` since the last calibration and at least 5 days have passed, "
                "or whenever the same re-size trigger has fired 3 times.\n\n"
                "| Date | Change | Evidence |\n|---|---|---|\n"
                "| 2026-10-01 | Initial | none |\n| 2026-10-20 | Kept | none |\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.criteria = self.root / "criteria.md"
        self.criteria.write_text(self.CRITERIA)
        self.count = 0
        self.today = board.datetime.date(2026, 10, 30)

    def item(self, *log):
        self.count += 1
        folder = self.root / f"projects/p/items/{self.count:03d}-x"
        folder.mkdir(parents=True)
        lines = "\n".join(f"- {d}: {e}" for d, e in log)
        (folder / "item.md").write_text(
            f'---\nid: "{self.count:03d}"\ntitle: t\nkind: feature\nstatus: active\nphase: deliver\nsize: M\n---\n\n## Log\n{lines}\n')

    def due(self):
        return board.calibration_due(self.root, self.criteria, self.today)

    def problems(self, criteria=None):
        problems = []
        self.assertEqual(board.calibration_due(self.root, criteria or self.criteria, self.today, problems), [])
        return problems

    def test_due_by_done_count_since_latest_calibration(self):
        self.item(("2026-10-05", "done"))
        self.item(("2026-10-20", "done (note)"))
        self.assertEqual(self.due(), [])
        self.item(("2026-10-22", "delivered; done"))
        self.assertEqual(self.due(), ["2 items done since 2026-10-20"])

    def test_done_count_waits_for_the_days(self):
        self.item(("2026-10-21", "done"))
        self.item(("2026-10-22", "done"))
        self.today = board.datetime.date(2026, 10, 24)  # a day short of the 5-day minimum
        self.assertEqual(self.due(), [])
        self.today = board.datetime.date(2026, 10, 25)
        self.assertEqual(self.due(), ["2 items done since 2026-10-20"])

    def test_due_by_repeated_resize_trigger(self):
        for _ in range(2):
            self.item(("2026-10-21", "re-sized M→L: more than one module"))
        self.assertEqual(self.due(), [])
        self.item(("2026-10-22", "re-sized M→L: more than one module"), ("2026-10-22", "re-sized L→M: other"))
        self.assertEqual(self.due(), ["re-size trigger 'more than one module' logged 3 times"])

    def test_not_due_below_both_thresholds(self):
        self.item(("2026-10-21", "done"), ("2026-10-21", "re-sized M→L: a"))
        self.item(("2026-10-21", "re-sized M→L: a"), ("2026-10-05", "re-sized M→L: a"))
        self.assertEqual(self.due(), [])

    def test_no_history_rows(self):
        self.criteria.write_text(self.CRITERIA.split("\n\n")[0] + "\n")
        self.item(("2026-10-21", "done"))
        self.item(("2026-10-22", "done"))
        self.assertEqual(self.due(), ["2 items done since 0000-00-00"])

    def test_size_budget_row_does_not_restart_the_clock(self):
        self.criteria.write_text(self.CRITERIA + "| 2026-10-29 | criteria.md size budget 1 → 2 characters | none |\n")
        self.item(("2026-10-21", "done"))
        self.item(("2026-10-22", "done"))
        self.assertEqual(self.due(), ["2 items done since 2026-10-20"])

    def test_size_budget_row_on_the_date_of_another_row_still_restarts_the_clock(self):
        self.criteria.write_text(self.CRITERIA + "| 2026-10-29 | Kept | none |\n| 2026-10-29 | criteria.md size budget 1 → 2 characters | none |\n")
        self.item(("2026-10-28", "done"))
        self.item(("2026-10-29", "done"))
        self.assertEqual(self.due(), [])

    def test_only_size_budget_rows_behave_like_no_history(self):
        self.criteria.write_text(self.CRITERIA.split("\n\n")[0] + "\n\n| 2026-10-29 | criteria.md size budget 1 → 2 characters | none |\n")
        self.item(("2026-10-01", "done"))
        self.item(("2026-10-22", "done"))
        self.assertEqual(self.due(), ["2 items done since 0000-00-00"])

    def test_invalid_history_date(self):
        self.criteria.write_text(self.CRITERIA + "| 2026-12-32 | Bad | none |\n")
        self.assertEqual(self.problems(), ["bad calibration date '2026-12-32' in docs/criteria.md#calibration"])

    def test_unreadable_thresholds(self):
        msg = ["can't read the calibration thresholds in docs/criteria.md#calibration"]
        self.criteria.write_text("| 2026-10-01 | Initial | none |\n")
        self.assertEqual(self.problems(), msg)
        self.assertEqual(self.problems(self.root / "missing.md"), msg)

    def test_one_unreadable_threshold(self):
        msg = ["can't read the calibration thresholds in docs/criteria.md#calibration"]
        self.criteria.write_text("after 2 items have reached `done`\n")
        self.assertEqual(self.problems(), msg)
        self.criteria.write_text("trigger has fired 3 times\n")
        self.assertEqual(self.problems(), msg)
        self.criteria.write_text("after 2 items have reached `done`\ntrigger has fired 3 times\n")
        self.assertEqual(self.problems(), msg)  # no days threshold

    def test_zero_thresholds_are_used(self):
        self.item(("2026-10-20", "re-sized M→L: a"))
        self.today = board.datetime.date(2026, 10, 20)
        for old, new, due in (("after 2 items", "after 0 items", []),
                              ("at least 5 days", "at least 0 days", ["0 items done since 2026-10-20"]),
                              ("fired 3 times", "fired 0 times", ["0 items done since 2026-10-20",
                                                                  "re-size trigger 'a' logged 1 times"])):
            self.criteria.write_text(self.criteria.read_text().replace(old, new))
            with self.subTest(new=new):
                self.assertEqual(self.due(), due)

    def test_item_with_two_done_lines_counts_once(self):
        self.item(("2026-10-21", "done"), ("2026-10-22", "done"))
        self.assertEqual(self.due(), [])
        self.item(("2026-10-22", "done"))
        self.assertEqual(self.due(), ["2 items done since 2026-10-20"])

    def test_archived_items_count(self):
        self.item(("2026-10-21", "done"))
        folder = self.root / "archive/p/002"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(
            '---\nid: "002"\ntitle: t\nkind: feature\nstatus: done\nphase: deliver\nsize: M\n---\n\n## Log\n- 2026-10-22: done\n')
        self.assertEqual(self.due(), ["2 items done since 2026-10-20"])


class ConsolidationDue(unittest.TestCase):
    TODAY = board.datetime.date(2026, 12, 13)
    CRITERIA = (
        "- **Consolidation due:** a project's open top-level items (`status: proposed`, no `parent`) reach **3**, "
        "and the last tidy was at least **7** days ago; or the last tidy was at least **30** days ago and the "
        "project has at least one such item.\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.criteria = self.root / "criteria.md"
        self.criteria.write_text(self.CRITERIA)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def item(self, folder, title="t", status="proposed", created="2026-12-01", extra=""):
        path = self.workspace / folder
        path.mkdir(parents=True)
        (path / "item.md").write_text(
            f'---\nid: "001"\ntitle: {title}\nkind: feature\nstatus: {status}\nphase: define\nsize: M\n'
            f"created: {created}\n{extra}---\n\n## Log\n- {created}: created\n")

    def items(self, n, project="p", **kw):
        for i in range(n):
            self.item(f"projects/{project}/items/{i + 1:03d}-x", **kw)

    def tidy(self, days_ago, folder="archive/p/099"):
        created = self.TODAY - board.datetime.timedelta(days=days_ago)
        self.item(folder, title=f"Tidy {created}", status="done", created=str(created))

    def due(self, calibration=(), criteria=None):
        problems = []
        found = board.consolidation_due(self.workspace, criteria or self.criteria, self.TODAY, problems, calibration)
        return found, problems

    def test_count_with_floor_not_passed(self):
        self.items(3)
        self.tidy(6)
        self.assertEqual(self.due(), ({}, []))

    def test_count_with_floor_exactly_passed(self):
        self.items(3)
        self.tidy(7)
        self.assertEqual(self.due(), ({"p": ["3 open items"]}, []))

    def test_count_threshold(self):
        self.items(2)
        self.assertEqual(self.due(), ({}, []))
        self.item("projects/p/items/003-x")
        self.assertEqual(self.due()[0], {"p": ["3 open items"]})

    def test_children_and_active_items_not_counted(self):
        self.items(2)
        self.item("projects/p/items/003-x", extra="parent: 001\n")
        self.item("projects/p/items/004-x", status="active")
        self.item("projects/p/items/005-x", status="blocked")
        self.assertEqual(self.due(), ({}, []))

    def test_archived_items_not_counted(self):
        self.items(2)
        self.item("archive/p/003-x")
        self.assertEqual(self.due(), ({}, []))

    def test_projects_counted_separately(self):
        self.items(3, "p")
        self.items(2, "q")
        self.assertEqual(self.due()[0], {"p": ["3 open items"]})

    def test_interval_needs_an_item(self):
        self.tidy(30)
        self.assertEqual(self.due(), ({}, []))
        self.item("projects/p/items/001-x")
        self.assertEqual(self.due()[0], {"p": [f"last tidy {self.TODAY - board.datetime.timedelta(days=30)} (30 days ago)"]})

    def test_interval_edge(self):
        self.item("projects/p/items/001-x")
        self.tidy(29)
        self.assertEqual(self.due(), ({}, []))

    def test_both_reasons(self):
        self.items(3)
        self.tidy(40)
        self.assertEqual(self.due()[0]["p"], [
            "3 open items", f"last tidy {self.TODAY - board.datetime.timedelta(days=40)} (40 days ago)"])

    def test_newest_tidy_from_any_project_and_open_or_archived(self):
        self.items(3)
        self.tidy(40)
        self.tidy(2, "projects/q/items/001-tidy")
        self.assertEqual(self.due(), ({}, []))

    def test_open_tidy_item_not_counted(self):
        self.items(2)
        created = self.TODAY - board.datetime.timedelta(days=10)
        self.item("projects/p/items/003-tidy", title=f"Tidy {created}", created=str(created))
        self.assertEqual(self.due(), ({}, []))
        self.item("projects/p/items/004-x")
        self.assertEqual(self.due()[0], {"p": ["3 open items"]})

    def test_no_tidy_count_fires_interval_never(self):
        self.items(2)
        self.assertEqual(self.due(), ({}, []))
        self.item("projects/p/items/003-x", created="2020-01-01")
        self.assertEqual(self.due(), ({"p": ["3 open items"]}, []))

    def test_calibration_due_suppresses(self):
        self.items(3)
        self.assertEqual(self.due(["2 items done since 2026-12-01"]), ({}, []))
        self.assertEqual(self.due(["re-size trigger 'x' logged 3 times"])[0], {})

    def test_unreadable_calibration_threshold_does_not_suppress(self):
        self.items(3)
        for text in ("", "after 2 items have reached `done`, at least 5 days have passed, trigger has fired 3 times\n"
                         "| 2026-12-32 | Bad | none |\n"):
            self.criteria.write_text(text + self.CRITERIA)
            problems = []
            calibration = board.calibration_due(self.workspace, self.criteria, self.TODAY, problems)
            self.assertEqual((calibration, len(problems)), ([], 1))
            self.assertEqual(self.due(calibration), ({"p": ["3 open items"]}, []))

    def test_projects_joined_in_render(self):
        self.items(3, "p")
        self.items(3, "q")
        self.tidy(40)
        last = f"last tidy {self.TODAY - board.datetime.timedelta(days=40)} (40 days ago)"
        self.assertIn(f"Consolidation due (run /hq tidy backlog): p: 3 open items, {last}; q: 3 open items, {last}",
                      board.render([], [], 0, [], consolidation=self.due()[0]).splitlines())

    def test_missing_threshold_is_a_problem(self):
        names = {"consolidation count": "reach **3**", "consolidation floor": "and the last tidy was at least **7** days ago",
                 "consolidation interval": "or the last tidy was at least **30** days ago"}
        self.items(3)
        for name, text in names.items():
            path = self.root / "missing.md"
            path.write_text(self.CRITERIA.replace(text, "x"))
            self.assertEqual(self.due(criteria=path)[1], [f"can't read the {name} threshold in docs/criteria.md#context"])

    def test_missing_count_or_floor_never_flags_by_count(self):
        self.items(3)
        path = self.root / "missing.md"
        path.write_text(self.CRITERIA.replace("reach **3**", "x"))
        self.assertEqual(self.due(criteria=path)[0], {})

    def test_zero_thresholds_are_used(self):
        self.items(1)
        self.tidy(0)
        for old, new, found in (("reach **3**", "reach **0**", {}),
                                ("least **7** days", "least **0** days", {"p": ["1 open items"]}),
                                ("least **30** days", "least **0** days",
                                 {"p": ["1 open items", "last tidy 2026-12-13 (0 days ago)"]})):
            self.criteria.write_text(self.criteria.read_text().replace(old, new))
            with self.subTest(old=old):
                self.assertEqual(self.due(), (found, []))

    def test_bad_tidy_date_is_a_problem_and_ignored(self):
        self.items(3)
        self.item("archive/p/099", title="Tidy 2026-12-12", status="done", created="soon")
        found, problems = self.due()
        self.assertEqual(found, {"p": ["3 open items"]})
        self.assertEqual(problems, ["archive/p/099/item.md: bad created date 'soon'"])

    def test_unreadable_criteria_is_problems_not_a_raise(self):
        self.items(3)
        found, problems = self.due(criteria=self.root / "none.md")
        self.assertEqual((found, len(problems)), ({}, 3))


class InboxFlags(unittest.TestCase):
    TODAY = board.datetime.date(2026, 12, 13)
    CRITERIA = (
        "- **Inbox triage due:** the inbox holds at least **3** entries, or an entry has an `on:` date older than "
        "**14** days. Entries kept within the last **30** days count toward neither.\n")
    OLD, EDGE, NEW = "2026-11-28", "2026-11-29", "2026-12-10"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "docs").mkdir()
        self.criteria = self.root / "docs/criteria.md"
        self.criteria.write_text(self.CRITERIA)

    def flags(self, *lines, criteria=None):
        workspace = self.root / "workspace"
        workspace.mkdir(exist_ok=True)
        (workspace / "inbox.md").write_text("\n".join(lines) + "\n")
        problems = []
        reasons = board.inbox_flags(board.inbox_entries(workspace), criteria or self.criteria, self.TODAY, problems)
        return reasons, problems

    def test_tagged_untagged_and_mixed_count_alike(self):
        tagged = ["- scope:p/001 note", "- note from:p/002 on:2026-12-12", "- kept:2026-01-01 on:2026-12-12 note"]
        self.assertEqual(self.flags("- a", "- b", "- c")[0], ["3 entries"])
        self.assertEqual(self.flags(*tagged)[0], ["3 entries"])
        self.assertEqual(self.flags("- a", tagged[0], tagged[1])[0], ["3 entries"])
        self.assertEqual(self.flags("- a", "not a bullet", "- b")[0], [])

    def test_count_threshold(self):
        self.assertEqual(self.flags("- a", "- b scope:p"), ([], []))
        self.assertEqual(self.flags("- a", "- b", "- c")[0], ["3 entries"])

    def test_age_threshold(self):
        self.assertEqual(self.flags(f"- a on:{self.EDGE}"), ([], []))
        reasons, _ = self.flags(f"- a on:{self.OLD}")
        self.assertEqual(reasons, [f"oldest entry dated {self.OLD} (15 days)"])

    def test_undated_counts_only_toward_count(self):
        self.assertEqual(self.flags("- a", f"- b on:{self.NEW}"), ([], []))

    def test_both_reasons(self):
        reasons, _ = self.flags(f"- a on:{self.OLD}", "- b", "- c")
        self.assertEqual(reasons, ["3 entries", f"oldest entry dated {self.OLD} (15 days)"])

    def test_recently_kept_counts_toward_neither(self):
        kept = ["2026-11-13", "2026-12-12"]
        self.assertEqual(self.flags(*[f"- a on:{self.OLD} kept:{d}" for d in kept * 2]), ([], []))
        reasons, _ = self.flags(f"- a on:{self.OLD} kept:{kept[0]}", "- b", f"- c on:{self.OLD}", "- d")
        self.assertEqual(reasons, ["3 entries", f"oldest entry dated {self.OLD} (15 days)"])

    def test_kept_past_threshold_counts_again(self):
        self.assertEqual(self.flags(*["- a kept:2026-11-13"] * 3)[0], [])
        self.assertEqual(self.flags(*["- a kept:2026-11-12"] * 3)[0], ["3 entries"])

    def test_bad_date_is_a_problem_and_undated(self):
        reasons, problems = self.flags("- a on:2026-13-45", "- b kept:soon", "- c on:hover")
        self.assertEqual(reasons, ["3 entries"])
        self.assertEqual(problems, ["inbox.md: bad on: date '2026-13-45'", "inbox.md: bad kept: date 'soon'",
                                    "inbox.md: bad on: date 'hover'"])

    def test_bare_tag_is_text(self):
        self.assertEqual(self.flags("- decide on: pricing", "- c on:"), ([], []))
        self.assertEqual(self.flags("- decide on: pricing", "- c on:", "- d")[0], ["3 entries"])

    def test_future_date_is_a_problem_and_undated(self):
        reasons, problems = self.flags(f"- a on:{self.OLD} kept:2026-12-14", "- b on:2026-12-14", "- c")
        self.assertEqual(reasons, ["3 entries", f"oldest entry dated {self.OLD} (15 days)"])
        self.assertEqual(problems, ["inbox.md: bad kept: date '2026-12-14' (in the future)",
                                    "inbox.md: bad on: date '2026-12-14' (in the future)"])

    def test_missing_threshold_is_a_problem(self):
        names = {"inbox count": "at least **3** entries", "inbox age": "`on:` date older than **14** days",
                 "keep": "kept within the last **30** days"}
        for name, text in names.items():
            path = self.root / "missing.md"
            path.write_text(self.CRITERIA.replace(text, "x"))
            _, problems = self.flags("- a", criteria=path)
            self.assertEqual(problems, [f"can't read the {name} threshold in docs/criteria.md#context"])

    def test_missing_keep_threshold_keeps_nothing(self):
        path = self.root / "missing.md"
        path.write_text(self.CRITERIA.replace("kept within the last **30** days", "x"))
        self.assertEqual(self.flags(*["- a kept:2026-12-12"] * 3, criteria=path)[0], ["3 entries"])

    def test_zero_thresholds_are_used(self):
        for old, new, line, reasons in (
                ("least **3** entries", "least **0** entries", "", ["0 entries"]),
                ("than **14** days", "than **0** days", "- a on:2026-12-13", []),
                ("than **14** days", "than **0** days", "- a on:2026-12-12", ["oldest entry dated 2026-12-12 (1 days)"]),
                ("last **30** days", "last **0** days", "- a on:2026-11-01 kept:2026-12-13", []),
                ("last **30** days", "last **0** days", "- a on:2026-11-01 kept:2026-12-12",
                 ["oldest entry dated 2026-11-01 (42 days)"])):
            self.criteria.write_text(self.CRITERIA.replace(old, new))
            with self.subTest(new=new, line=line):
                self.assertEqual(self.flags(line), (reasons, []))

    def run_main(self, *args):
        today = self.TODAY

        class Today(board.datetime.date):
            @classmethod
            def today(cls):
                return today

        out = io.StringIO()
        clock = types.SimpleNamespace(date=Today)
        with mock.patch.object(board, "ROOT", self.root), contextlib.redirect_stdout(out), \
                mock.patch.object(board, "datetime", clock), mock.patch.object(staleness, "datetime", clock), \
                mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.root / "workspace"), *args]):
            board.main()
        return out.getvalue()

    def write_workspace(self, *inbox):
        self.criteria.write_text(
            "no log line in the last 30 days\nlast refreshed more than 30 days ago\n"
            "after 2 items have reached `done`\nat least 5 days have passed\ntrigger has fired 3 times\n"
            "at least **10** entries\n`on:` date older than **14** days\nkept within the last **30** days\n"
            "open top-level items reach **10**, and the last tidy was at least **7** days ago; "
            "or the last tidy was at least **30** days ago\nmemory file last modified more than **30** days ago\n"
            "`check deferred to` line more than **30** days old\n")
        folder = self.root / "workspace/projects/p/items/001-x"
        folder.mkdir(parents=True, exist_ok=True)
        (folder.parent.parent / "project.md").write_text("## Repos\nnone yet\n")
        today = self.TODAY
        (folder / "item.md").write_text(
            f'---\nid: "001"\ntitle: t\nkind: feature\nstatus: active\nphase: deliver\nsize: M\n---\n\n## Log\n- {today}: x\n')
        (self.root / "workspace/inbox.md").write_text("\n".join(inbox) + "\n")
        tidy = self.root / "workspace/archive/p/002"
        tidy.mkdir(parents=True, exist_ok=True)
        (tidy / "item.md").write_text(
            f'---\nid: "002"\ntitle: Tidy {today}\nkind: task\nstatus: done\nphase: deliver\nsize: S\ncreated: {today}\n---\n\n## Log\n- {today}: done\n')
        for n in range(3, 5):
            folder = self.root / f"workspace/projects/p/items/00{n}-x"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "item.md").write_text(
                f'---\nid: "00{n}"\ntitle: t{n}\nkind: feature\nstatus: proposed\nphase: define\nsize: M\ncreated: {today}\n---\n\n## Log\n- {today}: created\n')

    def test_output_unchanged_below_every_threshold(self):
        today = self.TODAY
        self.write_workspace(f"- scope:p/001 on:{today} note", f"- from:p/001 kept:{today} on:{today - board.datetime.timedelta(days=60)} b",
                             "- plain")
        self.assertEqual(self.run_main(), (
            "## p\n\n| ID | Title | Kind | Size | Phase | Status | Next action | Waiting on |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| 001 | t | feature | M | deliver | active | Run /deliver: plan, then one approval | claude |\n"
            "| 003 | t3 | feature | M | define | proposed | Run /define | claude |\n"
            "| 004 | t4 | feature | M | define | proposed | Run /define | claude |\n\n"
            "Inbox: 3 entries\n"))

    def test_consolidation_rendered_after_inbox_flag_and_in_json(self):
        self.write_workspace(*[f"- a{i}" for i in range(10)])
        old = self.TODAY - board.datetime.timedelta(days=40)
        (self.root / "workspace/archive/p/002/item.md").write_text(
            f'---\nid: "002"\ntitle: Tidy {old}\nkind: task\nstatus: done\nphase: deliver\nsize: S\ncreated: {old}\n---\n')
        lines = self.run_main().splitlines()
        flag = lines.index("Inbox needs triage (run /hq inbox): 10 entries")
        self.assertEqual(lines[flag + 1], f"Consolidation due (run /hq tidy backlog): p: last tidy {old} (40 days ago)")
        data = json.loads(self.run_main("--json"))
        self.assertEqual(data["consolidation_due"], {"p": [f"last tidy {old} (40 days ago)"]})

    def test_calibration_due_suppresses_consolidation_in_main(self):
        self.write_workspace("- a")
        old = self.TODAY - board.datetime.timedelta(days=40)
        for n, title in ((2, f"Tidy {old}"), (5, "t5")):
            folder = self.root / f"workspace/archive/p/00{n}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "item.md").write_text(
                f'---\nid: "00{n}"\ntitle: {title}\nkind: task\nstatus: done\nphase: deliver\nsize: S\ncreated: {old}\n---\n\n'
                f"## Log\n- {self.TODAY}: done\n")
        self.assertEqual(board.consolidation_due(self.root / "workspace", self.criteria, self.TODAY),
                         {"p": [f"last tidy {old} (40 days ago)"]})
        text = self.run_main()
        self.assertIn("Calibration due (run /hq tidy): 2 items done since 0000-00-00", text)
        self.assertNotIn("Consolidation due", text)
        self.assertEqual(json.loads(self.run_main("--json"))["consolidation_due"], {})

    def test_flag_rendered_after_inbox_line_and_in_json(self):
        today = self.TODAY
        self.write_workspace(*[f"- a{i}" for i in range(10)])
        lines = self.run_main().splitlines()
        self.assertEqual(lines[lines.index("Inbox: 10 entries") + 1], "Inbox needs triage (run /hq inbox): 10 entries")
        data = json.loads(self.run_main("--json"))
        self.assertEqual((data["inbox"], data["inbox_flags"]), (10, ["10 entries"]))
        self.write_workspace(f"- a on:{today - board.datetime.timedelta(days=15)}")
        self.assertIn("Inbox: 1 entry\nInbox needs triage (run /hq inbox): oldest entry dated", self.run_main())

    def test_unreadable_thresholds_reported_by_main(self):
        self.write_workspace("- a on:bad")
        self.criteria.write_text("")
        text = self.run_main()
        for name in ("inbox count", "inbox age", "keep"):
            self.assertIn(f"Problem: can't read the {name} threshold in docs/criteria.md#context", text)
        self.assertIn("Problem: inbox.md: bad on: date 'bad'", text)
        self.assertIn("Problem: can't read the calibration thresholds in docs/criteria.md#calibration", text)
        self.assertIn("Problem: can't read the aged-deferral threshold in docs/criteria.md#context", text)
        self.assertNotIn("Calibration due", text)

    def test_unreadable_thresholds_reported_in_order(self):
        self.write_workspace("- a")
        self.criteria.write_text("")
        self.assertEqual([line for line in self.run_main().splitlines() if line.startswith("Problem: ")], [
            "Problem: can't read the calibration thresholds in docs/criteria.md#calibration",
            "Problem: can't read the stale-item threshold in docs/criteria.md#context",
            "Problem: can't read the stale project.md threshold in docs/criteria.md#context",
            "Problem: can't read the stale-memory threshold in docs/criteria.md#context",
            "Problem: can't read the aged-deferral threshold in docs/criteria.md#context",
            "Problem: can't read the inbox count threshold in docs/criteria.md#context",
            "Problem: can't read the inbox age threshold in docs/criteria.md#context",
            "Problem: can't read the keep threshold in docs/criteria.md#context",
            "Problem: can't read the consolidation count threshold in docs/criteria.md#context",
            "Problem: can't read the consolidation floor threshold in docs/criteria.md#context",
            "Problem: can't read the consolidation interval threshold in docs/criteria.md#context"])

    def test_zero_stale_item_threshold_flags_nothing_and_is_no_problem(self):
        self.write_workspace("- a")
        item = self.root / "workspace/projects/p/items/001-x/item.md"
        item.write_text(item.read_text().replace(f"- {self.TODAY}: x", "- 2026-01-01: x"))
        stale = lambda: [i["id"] for i in board.collect(self.root / "workspace", self.TODAY, self.criteria)[0] if i["stale"]]
        self.assertEqual(stale(), ["001"])
        self.criteria.write_text(self.criteria.read_text().replace("in the last 30 days", "in the last 0 days"))
        self.assertEqual(stale(), [])
        self.assertNotIn("Problem: ", self.run_main())


class ItemRisk(unittest.TestCase):
    def risk(self, size, value=None):
        return board.item_risk({"size": size} if value is None else {"size": size, "risk": value})

    def test_missing_or_blank(self):
        self.assertEqual(self.risk("S"), [])
        self.assertEqual(self.risk("S", ""), [])
        for size in ("M", "L"):
            self.assertEqual(self.risk(size), ["unknown"])
            self.assertEqual(self.risk(size, ""), ["unknown"])

    def test_none(self):
        for value in ("none", "None", "[]"):
            self.assertEqual(self.risk("L", value), [])

    def test_list_and_single_value(self):
        self.assertEqual(self.risk("M", "[auth, stored data]"), ["auth", "stored data"])
        self.assertEqual(self.risk("M", "[\"auth\", 'payments']"), ["auth", "payments"])
        self.assertEqual(self.risk("S", "public interfaces"), ["public interfaces"])

    def test_bad_value_is_unknown(self):
        for value in ("[auth", "auth]", "[auth, ]", "[none, auth]", "[[auth]]", "[ ]"):
            self.assertEqual(self.risk("S", value), ["unknown"], value)

    def parse_template(self, title):
        template = (ROOT / "templates/workspace/item.md").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "item.md"
            path.write_text(template.replace("{{id}}", "001").replace("{{title}}", title).replace("{{date}}", "2026-12-14"))
            return board.parse_item(path)[0]

    def test_blank_in_template(self):
        meta = self.parse_template("T")
        self.assertEqual((meta["risk"], meta["parent"], meta["kind"], meta["depends_on"]), ("", "", "feature", "[]"))
        self.assertEqual(board.item_risk(meta), ["unknown"])
        self.assertEqual(board.item_risk({**meta, "size": "S"}), [])

    def test_value_starting_with_hash(self):
        self.assertEqual(self.parse_template("#42 crash on start")["title"], "#42 crash on start")

    def test_no_tickets_in_template(self):
        self.assertEqual(board.tickets(self.parse_template("T")["tickets"]), ([], None))


class ParentCycles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name) / "workspace"

    def item(self, n, parent=None):
        folder = self.workspace / f"projects/p/items/{n}-x"
        folder.mkdir(parents=True)
        line = f'parent: "{parent}"\n' if parent else ""
        (folder / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: active\nphase: define\n'
                                        f'size: M\n{line}created: 2026-12-01\n---\n\n## Log\n- 2026-12-01: created\n')

    def collect(self):
        items, problems = board.collect(self.workspace, board.datetime.date(2026, 12, 1),
                                        ROOT / "tests/fixtures/criteria-stale.md")
        return items, [p for p in problems if "parent cycle" in p]

    def test_cycle_and_self_parent_listed_once_at_top(self):
        self.item("001", "002")
        self.item("002", "001")
        self.item("003", "003")
        items, problems = self.collect()
        self.assertEqual([(i["id"], i["depth"]) for i in items], [("001", 0), ("002", 0), ("003", 0)])
        self.assertEqual(problems, ["parent cycle: p/001", "parent cycle: p/002", "parent cycle: p/003"])
        self.assertNotIn("children", items[2]["next"])

    def test_child_of_cycle_member_nests_without_problem(self):
        self.item("001", "002")
        self.item("002", "001")
        self.item("003", "001")
        items, problems = self.collect()
        self.assertEqual([(i["id"], i["depth"]) for i in items], [("001", 0), ("003", 1), ("002", 0)])
        self.assertNotIn("parent cycle: p/003", problems)


class Tickets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name) / "workspace"

    def item(self, n, line=""):
        folder = self.workspace / f"projects/p/items/{n}-x"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: active\nphase: define\n'
                                        f'size: M\n{line}created: 2026-12-01\n---\n\n## Log\n- 2026-12-01: created\n')

    def collect(self):
        items, problems = board.collect(self.workspace, board.datetime.date(2026, 12, 1),
                                        ROOT / "tests/fixtures/criteria-stale.md")
        return {i["id"]: i["tickets"] for i in items}, [p for p in problems if "tickets" in p]

    def run_main(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.workspace), *args]), \
                contextlib.redirect_stdout(out):
            board.main()
        return json.loads(out.getvalue())

    def test_unquoted_in_order_without_repeats(self):
        self.assertEqual(board.tickets("[ABC-2, \"ABC-1\", ABC-2, 'x.y_z', ABC-1]"), (["ABC-2", "ABC-1", "x.y_z"], None))
        self.item("001", 'tickets: [ABC-2, "ABC-1", ABC-1]\n')
        self.assertEqual(self.collect(), ({"001": ["ABC-2", "ABC-1"]}, []))

    def test_missing_blank_or_empty_is_none(self):
        for value in (None, "", "[]"):
            self.assertEqual(board.tickets(value), ([], None), value)
        for n, line in (("001", ""), ("002", "tickets:\n"), ("003", "tickets: []\n")):
            self.item(n, line)
        self.assertEqual(self.collect(), ({"001": [], "002": [], "003": []}, []))

    def test_bad_entry_reported_others_kept(self):
        self.item("001", "tickets: [ABC-1, a/b]\n")
        found, problems = self.collect()
        self.assertEqual(found, {"001": ["ABC-1"]})
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("projects/p/items/001-x/item.md: "))
        self.assertIn("'a/b'", problems[0])
        self.assertNotIn("ABC-1", problems[0])

    def test_not_a_list_reported_with_no_ids(self):
        self.item("001", "tickets: ABC-1\n")
        self.item("002", "tickets: [ABC-1, #12]\n")
        found, problems = self.collect()
        self.assertEqual(found, {"001": [], "002": []})
        self.assertEqual(len(problems), 2)
        self.assertTrue(problems[0].startswith("projects/p/items/001-x/item.md: ") and "'ABC-1'" in problems[0])
        self.assertTrue(problems[1].startswith("projects/p/items/002-x/item.md: ") and "'[ABC-1,'" in problems[1])

    def test_item_and_json_include_tickets(self):
        self.item("001", "tickets: [ABC-1]\n")
        self.item("002")
        self.assertEqual(self.run_main("--item", "p/001")["tickets"], ["ABC-1"])
        self.assertEqual(self.run_main("--item", "p/002")["tickets"], [])
        self.assertEqual({i["id"]: i["tickets"] for i in self.run_main("--json")["items"]}, {"001": ["ABC-1"], "002": []})

    def test_title_cell_lists_tickets(self):
        self.item("001", "tickets: [ABC-1, ABC-2]\n")
        self.item("002", 'parent: "001"\ntickets: [XY-9]\n')
        self.item("003")
        items, problems = board.collect(self.workspace, board.datetime.date(2026, 12, 1),
                                        ROOT / "tests/fixtures/criteria-stale.md")
        rows = [l for l in board.render(items, problems, 0, []).splitlines() if l.startswith("| 0") or l.startswith("| ↳")]
        self.assertEqual(rows, [
            "| 001 | t (ABC-1, ABC-2) | feature | M | define | active | Run /define · children: 0/1 | claude |",
            "| ↳ 002 | t (XY-9) | feature | M | define | active | Run /define | claude |",
            "| 003 | t | feature | M | define | active | Run /define | claude |"])
        waiting = board.render_waiting([{**i, "waiting_on": "you"} for i in items]).splitlines()
        self.assertIn("| 001 | t (ABC-1, ABC-2) | feature | M | define | active | Run /define · children: 0/1 | you |", waiting)
        self.assertIn("| 002 | t (XY-9) | feature | M | define | active | Run /define | you |", waiting)
        self.assertIn("| 003 | t | feature | M | define | active | Run /define | you |", waiting)


class Covered(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name) / "workspace"
        (self.workspace / "projects/p").mkdir(parents=True)

    def item(self, n, tickets, status="active", log="created", folder="projects/p/items"):
        path = self.workspace / folder / f"{n}-x"
        path.mkdir(parents=True)
        (path / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: define\n'
                                      f'size: M\ntickets: {tickets}\n---\n\n## Log\n- 2026-12-01: {log}\n')

    def covered(self, project="p"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.workspace), "--covered", project]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = board.main()
        return code, out.getvalue(), err.getvalue()

    def test_tickets_of_active_blocked_and_waiting_items_once_in_board_order(self):
        self.item("001", "[ABC-3, ABC-1]")
        self.item("002", "[ABC-2, ABC-1]", status="proposed", log="waiting on you: which store?")
        self.item("003", "[ABC-4]", status="blocked", log="blocked: tests fail")
        self.item("004", "[]")
        self.assertEqual(self.covered(), (0, "ABC-4\nABC-2\nABC-1\nABC-3\n", ""))

    def test_other_items_cover_nothing(self):
        self.item("001", "[ABC-1]", status="proposed")
        self.item("002", "[ABC-2]", status="done")
        self.item("003", "[ABC-3]", status="dropped")
        self.item("004", "[ABC-4]", folder="archive/p")
        self.item("005", "[ABC-5]", folder="projects/q/items")
        self.assertEqual(self.covered(), (0, "", ""))

    def test_unknown_project(self):
        self.assertEqual(self.covered("nope"), (1, "", "board.py: no project nope\n"))


class DeliverPlan(unittest.TestCase):
    def plan(self, text=None):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp)
            if text is not None:
                (folder / "deliver.md").write_text(text)
            return board.deliver_plan(folder)

    def test_base_and_worktree(self):
        self.assertEqual(self.plan("# D\n\n## Plan\n- **Worktree:** `workspace/worktrees/r/feat/x`\n"
                                   "- **Branch:** feat/x, from main @ abc1234\n\n## Tasks\n"),
                         ("abc1234", "workspace/worktrees/r/feat/x"))

    def test_absent(self):
        cases = [None, "", "## Tasks\n- **Worktree:** workspace/worktrees/r/b\n- **Branch:** b, from main @ abc1234\n",
                 "## Plan\n- **Worktree:** none. Each scenario runs in a sandbox\n- **Branch:** none\n",
                 "## Plan\n- **Worktree:** workspace/worktrees/r\n- **Branch:** b, from main @ xyz\n"]
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(self.plan(text), (None, None))


    def test_upper_case_base_sha_is_not_read(self):
        self.assertEqual(self.plan("## Plan\n- **Branch:** b, from main @ ABC1234\n"), (None, None))

    def test_first_exact_plan_heading_counts(self):
        plan = lambda sha: f"\n- **Branch:** b, from main @ {sha}\n"
        for text, base in ((f"## Plan{plan('aaaaaaa')}## Plan{plan('bbbbbbb')}", "aaaaaaa"),
                           (f"## Plan {plan('aaaaaaa')}## Plan{plan('bbbbbbb')}", "bbbbbbb"),
                           (f"<!--\n## Plan{plan('aaaaaaa')}-->\n## Plan{plan('bbbbbbb')}", "aaaaaaa"),
                           ("## Plan", None)):
            with self.subTest(text=text):
                self.assertEqual(self.plan(text), (base, None))


class Verdict(unittest.TestCase):
    def test_hex_sha_only(self):
        m = board.VERDICT.match("review: failed: 1 blocking @ce61346 · coverage 28/28")
        self.assertEqual(m.groups(), ("failed", "ce61346"))
        for line in ("review: passed @HEAD", "review: passed", "review: done @abc1234"):
            self.assertIsNone(board.VERDICT.match(line), line)


class ItemRefs(unittest.TestCase):
    """Items whose frontmatter id is unpadded and isn't the folder's."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        for folder, item_id, status, extra, log in (
                ("projects/p/items/012-x", "7", "active", "", "check deferred to 7: x"),
                ("projects/p/items/013-x", "8", "active", "parent: 7\ndepends_on: [7, 9]\n", "PR opened u8"),
                ("archive/q/014-x", "9", "done", "parent: 6\n", "PR opened u9")):
            (self.ws / folder).mkdir(parents=True)
            (self.ws / folder / "item.md").write_text(
                f"---\nid: {item_id}\ntitle: t\nkind: feature\nstatus: {status}\nphase: deliver\nsize: M\n{extra}---\n\n"
                f"## Log\n- 2026-01-01: {log}\n")

    def test_id_comes_from_the_frontmatter_padded(self):
        self.assertEqual(board.all_statuses(self.ws), {("p", "007"): ("active", None), ("p", "008"): ("active", "007"),
                                                       ("q", "009"): ("done", "006")})
        self.assertEqual([r for r, _, _ in board.aged_deferrals(self.ws)], ["p/007"])
        self.assertEqual([r for r, _ in board.log_checks(self.ws)], ["p/007"])

    def test_pr_item_keeps_the_id_as_written(self):
        self.assertEqual([board.pr_item(self.ws, url) for url in ("u8", "u9")], ["p/8", "q/9"])

    def test_board_pads_links_and_keeps_the_id_as_written(self):
        first, second = board.collect(self.ws)[0]
        self.assertEqual((first["id"], second["id"], second["parent"], second["depends_on"]), ("7", "8", "007", ["007", "009"]))
        self.assertTrue(first["next"].endswith("children: 0/1"))


CAP = "review cap reached: 1 open Blocking (fix and re-review, or accept)"
CAP_LOG = ("deliver authorized: commits", "task 1 committed abc1234 · 1 files, +5/-0",
           "review: passed @abc1234 · coverage 1/1", "waiting on you: merge branch chore/x",
           "review: failed: 2 blocking @def5678 · coverage 2/2", "review: failed: 1 blocking @0123abc · coverage 2/2",
           f"waiting on you: {CAP}")
CAP_LATER = ("review: failed: 1 blocking @4567abc · coverage 1/1", f"waiting on you: {CAP}")


class ReviewRounds(unittest.TestCase):
    LOG = ("review: failed: 2 blocking @abc1234 · coverage 3/3", "review: incomplete @def5678 · coverage 1/3",
           "review: failed: 1 blocking @def5678 · coverage 3/3", "review: passed @0123abc · coverage 3/3")

    def test_incomplete_not_counted(self):
        self.assertEqual(board.review_rounds([("2026-12-01", e) for e in self.LOG]), 3)

    def test_item_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = pathlib.Path(tmp) / "workspace"
            folder = workspace / "projects/p/items/001-x"
            folder.mkdir(parents=True)
            (folder / "item.md").write_text(
                '---\nid: "001"\ntitle: t\nkind: feature\nstatus: active\nphase: deliver\nsize: M\n'
                'created: 2026-12-01\n---\n\n## Log\n' + "".join(f"- 2026-12-01: {e}\n" for e in self.LOG))
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(workspace), "--item", "p/001"]), \
                    contextlib.redirect_stdout(out):
                board.main()
        self.assertEqual(json.loads(out.getvalue())["review_rounds"], 3)

    def test_cap_stop_waits_on_you_and_each_later_failed_round_counts(self):
        meta = {"status": "active", "phase": "deliver", "kind": "feature", "size": "S"}
        log = [("2026-12-01", e) for e in CAP_LOG]
        self.assertEqual(board.review_rounds(log), 3)
        self.assertEqual(board.next_action(meta, log), (CAP, "you"))
        self.assertEqual(board.next_action(meta, log + [("2026-12-02", f"answered: {CAP} → fix and re-review")]),
                         ("Resume /deliver", "claude"))
        later = log + [("2026-12-02", e) for e in CAP_LATER]
        self.assertEqual(board.review_rounds(later), 4)
        self.assertEqual(board.next_action(meta, later), (CAP, "you"))


class GeneratedFiles(unittest.TestCase):
    def test_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "criteria.md"
            self.assertIsNone(board.generated_files(path))
            path.write_text("- **Generated files** (written only by scripts): none yet.\n")
            self.assertIsNone(board.generated_files(path))
            path.write_text("- **Generated files** (written only by scripts): `A.md`, `b/c.txt`.\n")
            self.assertEqual(board.generated_files(path), ["A.md", "b/c.txt"])


class LogChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name)

    def item(self, item_id, *lines, folder=None, status="active", risk=None, deliver=None):
        path = self.workspace / (folder or f"projects/p/items/{item_id}-x")
        path.mkdir(parents=True)
        risk_line = "" if risk is None else f"risk: {risk}\n"
        (path / "item.md").write_text(
            f'---\nid: "{item_id}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: deliver\nsize: M\n{risk_line}---\n\n'
            "## Log\n" + "".join(f"- 2026-12-01: {line}\n" for line in lines))
        if deliver is not None:
            (path / "deliver.md").write_text(deliver)

    def checks(self):
        return board.log_checks(self.workspace)

    def test_clean_log(self):
        self.item("001", "created", "define drafted", "define approved", "define reopened", "define revised",
                  "define approved", "deliver authorized: commits", "task 1 committed abc1234 · 2 files, +10/-3",
                  "check deferred to 002: live run", "review: passed @abc1234 · coverage 2/2", risk="none",
                  deliver="## Review\n### Round 1\nreview plan: first · 1 finders (all) · sonnet\n")
        self.item("002", "created", "check deferred to 002 (from 001): live run")
        self.assertEqual(self.checks(), [])

    def test_revised_after_approval(self):
        self.item("001", "define drafted", "define auto-approved: low risk", "discover waived: x", "define revised",
                  "discover revised", "develop approved", "develop reopened", "develop revised")
        self.assertEqual(self.checks(), [
            ("p/001", '2026-12-01: "define revised" after "define auto-approved" with no "define reopened"'),
            ("p/001", '2026-12-01: "discover revised" after "discover waived" with no "discover reopened"')])

    def test_task_line_outside_vocabulary(self):
        self.item("001", "task 1 committed abc1234 · 1 files, +1/-0", "task 2 done (no commit)",
                  "task 3 committed abc1234 · 1 files, +6", "tasks planned")
        self.assertEqual([i for _, i in self.checks()], [
            '2026-12-01: task line not in the vocabulary: "task 2 done (no commit)"',
            '2026-12-01: task line not in the vocabulary: "task 3 committed abc1234 · 1 files, +6"'])

    def test_upper_case_sha_is_outside_the_vocabulary(self):
        self.item("001", "task 1 committed ABC1234 · 1 files, +1/-0", "review: passed @ABC1234 · coverage 1/1", risk="none")
        self.assertEqual([i for _, i in self.checks()],
                         ['2026-12-01: task line not in the vocabulary: "task 1 committed ABC1234 · 1 files, +1/-0"'])

    def test_review_plan_lines(self):
        verdicts = ("review: failed: 1 blocking @abc1234 · coverage 1/1", "review: passed @def5678 · coverage 1/1")
        self.item("001", *verdicts, risk="[hooks]", deliver="- review plan: first · 3 finders (a) · opus\n")
        self.item("002", *verdicts, risk="")
        self.item("003", *verdicts)
        self.item("004", *verdicts, risk="none",
                  deliver="review plan: first · 1 finders (all) · sonnet\n`review plan: re-review · 1 finders (all) · sonnet`\n")
        self.item("005", "pushed; review: passed @abc1234", "review: incomplete @abc1234 · coverage 0/1",
                  risk="none")
        self.assertEqual(self.checks(), [
            ("p/001", "2 review verdicts but 1 review plan lines in deliver.md"),
            ("p/002", "2 review verdicts but 0 review plan lines in deliver.md"),
            ("p/005", "1 review verdicts but 0 review plan lines in deliver.md")])

    def test_review_at_unchanged_head_leaves_verdicts_and_plan_lines_equal(self):
        self.item("001", "deliver authorized: commits, push, PR, merge", "task 1 committed abc1234 · 1 files, +5/-0",
                  "PR opened https://github.com/o/r/pull/1", "review: passed @abc1234 · coverage 1/1",
                  "waiting on you: merge refused: required status missing", risk="none",
                  deliver="## Review\n### 2026-12-01\nreview plan: size S · 1 finder (all dimensions) · default\n")
        self.assertEqual(self.checks(), [])

    def test_review_cap_stops_leave_verdicts_and_plan_lines_equal(self):
        plan = "review plan: re-review · 1 finder (all dimensions) · default\n"
        self.item("001", *CAP_LOG, risk="none", deliver="## Review\n" + plan * 3)
        self.item("002", *CAP_LOG, *CAP_LATER, risk="none", deliver="## Review\n" + plan * 4)
        self.assertEqual(self.checks(), [])

    def test_deferrals(self):
        self.item("001", "check deferred to 009: x", "check deferred to 2: y", "check deferred to 003: z",
                  "check deferred to 001 from 004: w")
        self.item("002", "check deferred to 002 (from 004): y")
        self.item("003", "check deferred to 003 (from 1 via 004): z", folder="archive/p/003-x", status="done")
        self.assertEqual([i for _, i in self.checks()], [
            "2026-12-01: deferred to 009, which doesn't exist",
            '2026-12-01: deferred to 002, whose log has no "check deferred to 002 (from 001)" line',
            '2026-12-01: deferral to itself, not in the "check deferred to 001 (from <origin id>)" form'])

    def test_closed_and_archived_items_skipped(self):
        self.item("001", "task 1 done", status="done")
        self.item("002", "task 1 done", status="dropped")
        self.item("003", "task 1 done", folder="archive/p/003-x")
        self.assertEqual(self.checks(), [])

    def test_rendered_last_and_in_json(self):
        self.item("001", "task 1 done")
        text = board.render([], ["x: bad"], 0, [], checks=self.checks())
        self.assertEqual(text.splitlines()[-2:], ["Problem: x: bad", 'Log check: p/001: 2026-12-01: task line not in the vocabulary: "task 1 done"'])
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.workspace), "--json"]), \
                contextlib.redirect_stdout(out):
            board.main()
        self.assertEqual(json.loads(out.getvalue())["log_checks"],
                         [{"item": "p/001", "issue": '2026-12-01: task line not in the vocabulary: "task 1 done"'}])
        self.assertNotIn("Log check", board.render([], [], 0, []))


class LocalConfigItems(unittest.TestCase):
    """docs/process.md#next-action and docs/workspace.md#log-vocabulary for a feature or task with `repos: []`."""

    META = {"status": "active", "phase": "deliver", "kind": "feature", "size": "M", "repos": "[]"}
    FIRST, SECOND = "0123456789abcdef0123456789abcdef01234567", "89abcdef0123456789abcdef0123456789abcdef"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name)

    def next(self, *lines, **meta):
        log = [("2026-12-01", line) for line in ("define auto-approved: challenge passed", "deliver authorized: x", *lines)]
        return board.next_action({**self.META, **meta}, log)

    def item(self, item_id, *lines, repos="repos: []\n", plans=0):
        folder = self.workspace / f"projects/p/items/{item_id}-x"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(
            f'---\nid: "{item_id}"\ntitle: t\nkind: feature\nstatus: active\nphase: deliver\nsize: M\nrisk: none\n{repos}'
            "created: 2026-12-01\n---\n\n## Log\n" + "".join(f"- 2026-12-01: {line}\n" for line in lines))
        (folder / "deliver.md").write_text("## Review\n" + "review plan: size M · 1 finder (all) · default\n" * plans)

    def test_passed_review_resumes_to_close(self):
        items = {i["id"]: i for i in board.collect(FIXTURE, NextActionTable.TODAY, NextActionTable.CRITERIA)[0]}
        self.assertEqual((items["069"]["next"], items["069"]["waiting_on"]), ("Resume /deliver (close)", "claude"))
        self.assertEqual(self.next(f"review: passed @{self.FIRST} · coverage 1/1", kind="task"),
                         ("Resume /deliver (close)", "claude"))

    def test_passed_review_of_any_other_item_waits_for_merge(self):
        merge = ("Merge, or resume /deliver · review auto-decisions in the merge report", "you")
        for meta in ({"repos": "[web]"}, {"repos": ""}, {"kind": "investigation"}, {"kind": "initiative"}):
            with self.subTest(meta=meta):
                self.assertEqual(self.next("review: passed @abc1234 · coverage 1/1", **meta), merge)

    def test_other_deliver_lines(self):
        passed = f"review: passed @{self.FIRST} · coverage 1/1"
        for lines, expected in (
                ((f"review: failed: 1 blocking @{self.FIRST} · coverage 1/1",), ("Fix the findings (/deliver), or accept them", "you")),
                ((f"review: incomplete @{self.FIRST} · coverage 0/1",), ("Finish the review (/review)", "claude")),
                ((f"task 1 applied {self.FIRST} · 1 files, +2/-0",), ("Resume /deliver", "claude")),
                ((passed, f"task 2 applied {self.SECOND} · 1 files, +1/-1"), ("Resume /deliver", "claude")),
                ((f"review: failed: 1 blocking @{self.FIRST} · coverage 1/1", "answered: rule too wide → accepted"),
                 ("Resume /deliver", "claude"))):
            with self.subTest(lines=lines):
                self.assertEqual(self.next(*lines), expected)

    def test_no_merge_note_on_a_question(self):
        self.assertEqual(self.next("waiting on you: keep the merged rule?"), ("keep the merged rule?", "you"))

    def test_clean_log(self):
        self.item("001", "deliver authorized: 2 local-config changes",
                  "host change approved: change 1: edit at ~/.claude/settings.json via the Edit tool",
                  "task 1 applied none · 0 files, +0/-0", f"task 2 applied {self.FIRST} · 1 files, +2/-0",
                  f"task 3 applied {self.FIRST} · 0 files, +0/-0", f"review: failed: 1 blocking @{self.FIRST} · coverage 1/1",
                  f"task 2 applied {self.SECOND} · 1 files, +1/-1", f"review: passed @{self.SECOND} · coverage 1/1", plans=2)
        self.assertEqual(board.log_checks(self.workspace), [])

    def test_task_line_of_the_other_kind_of_item(self):
        applied, committed = f"task 1 applied {self.FIRST} · 1 files, +2/-0", "task 1 committed abc1234 · 1 files, +2/-0"
        self.item("001", committed)
        self.item("002", applied, repos="repos: [web]\n")
        self.item("003", applied, repos="")
        self.assertEqual(board.log_checks(self.workspace), [
            (ref, f'2026-12-01: task line not in the vocabulary: "{line}"')
            for ref, line in (("p/001", committed), ("p/002", applied), ("p/003", applied))])

    def test_task_line_without_a_change_id_counts_no_files(self):
        self.item("001", "task 1 applied none · 1 files, +2/-0", "task 2 applied · 0 files, +0/-0")
        self.assertEqual([i for _, i in board.log_checks(self.workspace)], [
            '2026-12-01: task line not in the vocabulary: "task 1 applied none · 1 files, +2/-0"',
            '2026-12-01: task line not in the vocabulary: "task 2 applied · 0 files, +0/-0"'])

    def test_change_id_verdicts_count_as_review_rounds(self):
        self.item("001", f"review: failed: 2 blocking @{self.FIRST} · coverage 1/1", f"review: incomplete @{self.SECOND} · coverage 0/1",
                  f"review: failed: 1 blocking @{self.SECOND} · coverage 1/1", f"review: passed @{self.FIRST[::-1]} · coverage 1/1")
        self.assertEqual([i["review_rounds"] for i in board.collect(self.workspace)[0]], [3])


class StaleMemory(unittest.TestCase):
    TODAY = board.datetime.date(2026, 12, 14)
    CRITERIA = "memory file last modified more than **30** days ago\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name).resolve()
        self.criteria = self.tmp / "criteria.md"
        self.criteria.write_text(self.CRITERIA)
        self.folder = self.tmp / "memory"
        self.folder.mkdir()

    def memory(self, name, kind="project", modified=None, mtime_days=0):
        meta = f"metadata:\n  type: {kind}\n" + (f"  modified: {modified}\n" if modified else "")
        path = self.folder / name
        path.write_text(f"---\nname: {name}\ndescription: d\n{meta}---\n\nbody\n")
        when = board.datetime.datetime.combine(self.TODAY, board.datetime.time()).timestamp() - mtime_days * 86400
        os.utime(path, (when, when))

    def stale(self, criteria=None, problems=None):
        return board.stale_memory(self.folder, self.TODAY, criteria or self.criteria, problems)

    def test_meta_closing_line(self):
        for close, meta in (("---\n", {"type": "project"}), ("---", {"type": "project"}), ("--- x\n", {}), ("---x", {})):
            with self.subTest(close=close):
                self.assertEqual(board.memory_meta(f"---\nmetadata:\n  type: project\n{close}"), meta)

    def test_meta_reads_only_keys_indented_under_metadata(self):
        self.assertEqual(board.memory_meta("---\ntype: a\nother:\n  type: b\nmetadata:\n  type: \"c\"\n\tmodified: 'd' # e\n"
                                           "  empty:\nlast: x\n  type: f\n---\n"),
                         {"type": "c", "modified": "d' # e", "empty": ""})

    def test_past_and_under_threshold(self):
        self.memory("old.md", modified="2026-11-13T10:00:00Z")
        self.memory("edge.md", modified="2026-11-14T10:00:00Z")
        self.memory("new.md", modified="2026-12-01")
        self.memory("feedback.md", kind="feedback", modified="2020-01-01")
        self.assertEqual(self.stale(), [("old.md", False)])

    def test_mtime_when_modified_missing(self):
        self.memory("old.md", mtime_days=31)
        self.memory("new.md", mtime_days=30)
        self.assertEqual(self.stale(), [("old.md", False)])

    def test_missing_index_entry(self):
        self.memory("kept.md")
        (self.folder / "MEMORY.md").write_text("- [Kept](kept.md) — hook\n- [Gone](gone.md) — hook\n")
        self.assertEqual(self.stale(), [("gone.md", True)])
        self.assertEqual(board.render([], [], 0, [], memory=[("old.md", False), ("gone.md", True)]).splitlines()[-1],
                         "Stale memory: old.md, gone.md (missing)")

    def test_no_folder(self):
        problems = []
        self.assertEqual(board.stale_memory(self.tmp / "none", self.TODAY, self.criteria, problems), [])
        self.assertEqual(problems, [])
        self.assertNotIn("Stale memory", board.render([], [], 0, []))

    def test_unreadable_threshold(self):
        self.memory("old.md", modified="2020-01-01")
        problems = []
        self.assertEqual(self.stale(self.tmp / "missing.md", problems), [])
        self.assertEqual(problems, ["can't read the stale-memory threshold in docs/criteria.md#context"])
        self.assertIn("Problem: can't read the stale-memory threshold in docs/criteria.md#context",
                      board.render([], problems, 0, []))

    def test_unreadable_threshold_still_lists_missing_index_entries(self):
        self.memory("old.md", modified="2020-01-01")
        (self.folder / "MEMORY.md").write_text("- [Gone](gone.md) — hook\n")
        self.criteria.write_text("")
        self.assertEqual(self.stale(), [("gone.md", True)])

    def test_unreadable_threshold_reported_without_a_folder(self):
        problems = []
        self.assertEqual(board.stale_memory(self.tmp / "none", self.TODAY, self.tmp / "missing.md", problems), [])
        self.assertEqual(problems, ["can't read the stale-memory threshold in docs/criteria.md#context"])

    def test_zero_threshold_is_used(self):
        self.memory("today.md", modified="2026-12-14")
        self.memory("yesterday.md", modified="2026-12-13")
        self.criteria.write_text(self.CRITERIA.replace("**30**", "**0**"))
        problems = []
        self.assertEqual(self.stale(problems=problems), [("yesterday.md", False)])
        self.assertEqual(problems, [])

    def test_worktree_reads_main_checkout_memory(self):
        patch_git_env(self, **GIT)
        main, tree = self.tmp / "repo", self.tmp / "tree"
        main.mkdir()
        git(main, "init", "-q")
        git(main, "commit", "-q", "--allow-empty", "-m", "x")
        git(main, "worktree", "add", "-q", str(tree))
        folder = board.memory_dir(main, self.tmp / "config")
        self.assertEqual(board.memory_dir(tree, self.tmp / "config"), folder)
        self.assertEqual(folder, self.tmp / "config/projects" / board.re.sub(r"[^A-Za-z0-9]", "-", str(main)) / "memory")
        self.assertEqual(board.memory_dir(self.tmp, self.tmp / "config").parent.name, board.re.sub(r"\W|_", "-", str(self.tmp)))

    def test_main_line_and_json(self):
        ws = self.tmp / "workspace"
        (ws / "projects").mkdir(parents=True)
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs/criteria.md").write_text(self.CRITERIA)
        folder = board.memory_dir(self.tmp, self.tmp / "config")
        folder.mkdir(parents=True)
        (folder / "MEMORY.md").write_text("- [Gone](gone.md) — hook\n")

        def run(*args):
            out = io.StringIO()
            with mock.patch.object(board, "ROOT", self.tmp), contextlib.redirect_stdout(out), \
                    mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "config")}), \
                    mock.patch.object(sys, "argv", ["board.py", "--workspace", str(ws), *args]):
                board.main()
            return out.getvalue()
        self.assertIn("\nStale memory: gone.md (missing)\n", run())
        self.assertEqual(json.loads(run("--json"))["stale_memory"], [{"file": "gone.md", "missing": True}])


class AgedDeferrals(unittest.TestCase):
    TODAY = board.datetime.date(2026, 12, 14)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = pathlib.Path(tmp.name)
        self.criteria = self.workspace / "criteria.md"
        self.criteria.write_text("`check deferred to` line more than **30** days old\n")

    def item(self, item_id, *lines, status="active", folder=None):
        path = self.workspace / (folder or f"projects/p/items/{item_id}-x")
        path.mkdir(parents=True)
        (path / "item.md").write_text(
            f'---\nid: "{item_id}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: deliver\nsize: M\n---\n\n'
            "## Log\n" + "".join(f"- {d}: {e}\n" for d, e in lines))

    def aged(self, criteria=None, problems=None):
        return board.aged_deferrals(self.workspace, self.TODAY, criteria or self.criteria, problems)

    def test_past_and_under_threshold(self):
        self.item("001", ("2026-11-13", "check deferred to 001 (from 009): a"),
                  ("2026-12-01", "check deferred to 001 from 008 and 009: b"), ("2026-12-02", "check deferred to 002: c"))
        self.item("002", ("2026-11-14", "check deferred to 002: d"))
        self.assertEqual(self.aged(), [("p/001", 1, "2026-11-13")])

    def test_counts_only_aged_lines(self):
        self.item("001", ("2026-10-01", "check deferred to 001 (from 008): a"), ("2026-11-01", "check deferred to 001 from 008 and 009: b"),
                  ("2026-11-02", "check deferred to 001: c"), ("2026-12-10", "check deferred to 001 (from 007): d"))
        self.assertEqual(self.aged(), [("p/001", 3, "2026-10-01")])

    def test_bad_date(self):
        self.item("001", ("2026-13-01", "check deferred to 001 (from 008): a"), ("2026-10-01", "check deferred to 001 (from 009): b"))
        problems = []
        self.assertEqual(self.aged(problems=problems), [("p/001", 1, "2026-10-01")])
        self.assertEqual(problems, ["projects/p/items/001-x/item.md: bad date '2026-13-01'"])
        self.criteria.write_text(self.criteria.read_text() + "no log line in the last 14 days\n")
        _, problems = board.collect(self.workspace, self.TODAY, self.criteria)
        self.aged(problems=problems)
        self.assertEqual(problems, ["projects/p/items/001-x/item.md: bad date '2026-13-01'"])

    def test_closed_follow_up_has_no_line(self):
        self.item("001", ("2026-01-01", "check deferred to 001 (from 009): a"), status="done")
        self.item("002", ("2026-01-01", "check deferred to 002 (from 009): a"), status="dropped")
        self.item("003", ("2026-01-01", "check deferred to 003 (from 009): a"), folder="archive/p/003-x")
        self.assertEqual(self.aged(), [])

    def test_counted_once(self):
        self.item("001", ("2026-10-01", "check deferred to 002: a"))
        self.item("002", ("2026-10-01", "check deferred to 002 (from 001): a"))
        self.assertEqual(self.aged(), [("p/002", 1, "2026-10-01")])

    def test_unreadable_threshold(self):
        self.item("001", ("2020-01-01", "check deferred to 001 (from 009): a"))
        problems = []
        self.assertEqual(self.aged(self.workspace / "missing.md", problems), [])
        self.assertEqual(problems, ["can't read the aged-deferral threshold in docs/criteria.md#context"])

    def test_zero_threshold_is_used(self):
        self.item("001", ("2026-12-13", "check deferred to 001: a"), ("2026-12-14", "check deferred to 001: b"))
        self.criteria.write_text("`check deferred to` line more than **0** days old\n")
        problems = []
        self.assertEqual(self.aged(problems=problems), [("p/001", 1, "2026-12-13")])
        self.assertEqual(problems, [])

    def test_render_and_json(self):
        self.assertEqual(board.render([], [], 0, [], deferrals=[("p/001", 2, "2026-11-13"), ("q/004", 1, "2026-10-01")])
                         .splitlines()[-1], "Deferred checks waiting: p/001 (2, oldest 2026-11-13), q/004 (1, oldest 2026-10-01)")
        self.assertNotIn("Deferred checks", board.render([], [], 0, []))
        self.item("001", ("2020-01-01", "check deferred to 001 (from 009): a"))
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.workspace), "--json"]), \
                contextlib.redirect_stdout(out):
            board.main()
        self.assertEqual(json.loads(out.getvalue())["aged_deferrals"], [{"item": "p/001", "count": 1, "oldest": "2020-01-01"}])


class ProjectPolicy(unittest.TestCase):
    NOW = board.datetime.datetime(2026, 12, 15, 11, 0)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.criteria = self.ws / "criteria.md"
        self.criteria.write_text("- **Run limits:** stops after **3** results in a row (K), **5** items (N) or "
                                 "**2** hours (T), **3** parks (park breaker), **5** starts (starts cap).\n")

    def project(self, body, name="p"):
        (self.ws / f"projects/{name}").mkdir(parents=True)
        (self.ws / f"projects/{name}/project.md").write_text(f"# {name}\n\n{body}\n## Conventions learned\n")

    def grant(self, stem, start, projects, ended=False, words="keep going", waives="no", log="", merges=None,
              owner=None):
        (self.ws / "grants").mkdir(exist_ok=True)
        (self.ws / f"grants/{stem}.md").write_text(
            f"# Grant\n\n## Words\n{words}\n\n## Start\n{start}\n\n## Projects\n"
            + "".join(f"- {p}\n" for p in projects) + f"\n## Waives gates\n{waives}\n\n"
            + (f"## Merges\n{merges}\n\n" if merges is not None else "")
            + (f"## Owner\n{owner}\n\n" if owner is not None else "") + f"## Run log\n{log}\n"
            + "## Ended\n<!-- ended: <date time>: <reason> -->\n" + ("ended: 2026-12-15 12:00: user\n" if ended else ""))

    def policy(self):
        problems = []
        return board.project_policy(self.ws, "p", problems, now=self.NOW, criteria_path=self.criteria), problems

    def test_policies_list_project_folders_in_name_order(self):
        for name in ("c", "a", "b"):
            self.project("", name)
        (self.ws / "projects/notes.md").write_text("")
        self.assertEqual(list(board.policies(self.ws, criteria_path=self.criteria)), ["a", "b", "c"])

    def collect_problems(self):
        return board.collect(self.ws, criteria_path=self.criteria, now=self.NOW)[1]

    def expect(self, mode, gate, merge, allowed=False, grant=None, problems=0, waives=False):
        policy, found = self.policy()
        self.assertEqual(policy, {"mode": mode, "gate": gate, "merge": merge, "standing": gate == "auto",
                                  "autonomy_allowed": allowed, "grant": grant, "waives": waives})
        self.assertEqual(len(found), problems, found)
        return found

    def test_supervised(self):
        self.project("## Mode\nsupervised\n<!-- supervised | autonomous -->\nAutonomy allowed: no\n\n## Gate policy\nauto\n")
        self.expect("supervised", "manual", "manual")

    def test_autonomous(self):
        self.project("## Mode\nautonomous\nAutonomy allowed: yes\n\n## Merge policy\nmanual\n")
        self.expect("autonomous", "auto", "auto", allowed=True)

    def test_custom_reads_old_sections(self):
        self.project("## Mode\nAutonomy allowed: yes\n\n## Merge policy\nmanual\n\n## Gate policy\nauto\n<!-- auto | manual -->\n")
        self.expect("custom", "auto", "manual", allowed=True)

    def test_missing_old_section_reads_manual(self):
        self.project("## Merge policy\nauto\n")
        self.expect("custom", "manual", "auto")

    def test_nothing_reads_supervised(self):
        self.project("## Repos\nnone yet\n")
        self.expect("supervised", "manual", "manual")

    def test_invalid_mode_falls_back(self):
        self.project("## Mode\nfast\n\n## Gate policy\nauto\n")
        self.assertEqual(self.expect("custom", "auto", "manual", problems=1),
                         ["projects/p/project.md: invalid mode 'fast' (supervised or autonomous)"])

    def test_autonomy_not_allowed_counts_as_supervised(self):
        self.project("## Mode\nautonomous\nAutonomy allowed: no\n\n## Gate policy\nauto\n")
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["p"])
        self.assertEqual(self.expect("supervised", "manual", "manual", problems=1),
                         ["projects/p/project.md: mode autonomous without `Autonomy allowed: yes`; counts as supervised"])

    def test_mode_ignores_commented_headings_and_later_sections(self):
        for body in ("## Mode\n<!--\n## Mode\nsupervised\n-->\nautonomous\nAutonomy allowed: yes\n",
                     "<!--\n## Mode\nsupervised\n-->\n## Mode\nautonomous\nAutonomy allowed: yes\n## Mode\nsupervised\n",
                     "## Mode \nsupervised\n## Mode\nautonomous\nAutonomy allowed: yes\n"):
            with self.subTest(body=body):
                (self.ws / "projects/p").mkdir(parents=True, exist_ok=True)
                (self.ws / "projects/p/project.md").write_text(body)
                self.expect("autonomous", "auto", "auto", allowed=True)

    def test_grant_covering_project(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.grant("2026-12-15-old", "2026-12-15 09:30", ["p"])
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["q", "p"], waives="yes")
        self.expect("supervised", "auto", "manual", allowed=True, grant="2026-12-15-run", waives=True)

    def test_lapsed_grant_ignored(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.grant("2026-12-15-run", "2026-12-15 09:01", ["p"], waives="yes")
        self.expect("supervised", "auto", "manual", allowed=True, grant="2026-12-15-run", waives=True)
        self.assertEqual(self.collect_problems(), [])
        for start, why in (("2026-12-15 09:00", "2 h since the grant started"),
                           ("soon", "unreadable grant start 'soon'"),
                           ("2026-12-15 11:01", "grant start in the future")):
            with self.subTest(start=start):
                self.grant("2026-12-15-run", start, ["p"], waives="yes")
                self.expect("supervised", "manual", "manual", allowed=True)
                self.assertEqual(self.collect_problems(), [f"grants: 2026-12-15-run has lapsed ({why}); end it"])

    def test_old_merges_section_ignored(self):
        self.project("## Mode\nautonomous\nAutonomy allowed: yes\n")
        observe = lambda: (board.project_policy(self.ws, "p", criteria_path=self.criteria), self.run_main("--policy", "p"),
                           self.run_main("--json")[1], board.collect(self.ws, criteria_path=self.criteria)[1])
        self.grant("2026-12-15-run", self.recent(), ["p"])
        plain = observe()
        self.assertEqual((plain[0]["grant"], plain[3]), ("2026-12-15-run", []))
        for text in ("all PRs in this run", "merge rule", "every PR"):
            with self.subTest(text=text):
                self.grant("2026-12-15-run", self.recent(), ["p"], merges=text)
                self.assertFalse({"merges", "merges_unrecognized"} & board.grants(self.ws)[0].keys())
                self.assertEqual(observe(), plain)

    def test_waiver_needs_an_applying_grant(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["q"], waives="yes")
        self.expect("supervised", "manual", "manual", allowed=True)

    def test_ended_or_other_project_grant_ignored(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.grant("2026-12-15-ended", "2026-12-15 10:00", ["p"], ended=True)
        self.grant("2026-12-15-other", "2026-12-15 11:00", ["q"])
        self.expect("supervised", "manual", "manual", allowed=True)
        self.assertEqual([g["id"] for g in board.grants(self.ws)], ["2026-12-15-other"])

    def test_grants_newest_first(self):
        self.grant("a", "2026-12-15 10:00", ["`p`"])
        self.grant("b", "2026-12-15 11:00", ["q"])
        self.assertEqual([(g["id"], g["start"], g["projects"]) for g in board.grants(self.ws)],
                         [("b", "2026-12-15 11:00", ["q"]), ("a", "2026-12-15 10:00", ["p"])])

    def test_grants_include_ended(self):
        self.grant("a", "2026-12-14 09:00", ["p"], ended=True)
        self.grant("b", "2026-12-15 10:00", ["q"])
        self.assertNotIn("ended", board.grants(self.ws)[0])
        self.assertEqual([(g["id"], g["ended"], g["reason"]) for g in board.grants(self.ws, include_ended=True)],
                         [("b", None, None), ("a", "2026-12-15 12:00", "user")])

    def test_grant_words_waiver_and_run_log(self):
        self.grant("a", "2026-12-15 10:00", ["p"], words="keep working\nuntil blocked", waives="Yes",
                   log="<!-- - <date time>: <project>/<id> <event> -->\n- 2026-12-15 10:30: p/001 advanced\n"
                       "- 2026-12-15 10:40: p/001 note\n- 2026-12-15 11:00: p/002 parked\n")
        grant = board.grants(self.ws)[0]
        self.assertEqual((grant["words"], grant["waives"]), ("keep working until blocked", True))
        self.assertEqual(grant["log"], [("2026-12-15 10:30", "p/001", "advanced"), ("2026-12-15 11:00", "p/002", "parked")])
        self.grant("b", "2026-12-15 11:00", ["p"])
        self.assertEqual((board.grants(self.ws)[0]["waives"], board.grants(self.ws)[0]["log"]), (False, []))

    def test_grant_ignores_commented_headings_and_endings(self):
        self.grant("a", "2026-12-15 10:00", ["p"], words="go\n<!--\n## Start\n2020-01-01 00:00\nended: 2020-01-01 00:00: x\n-->\non")
        grant = board.grants(self.ws)[0]
        self.assertEqual((grant["words"], grant["start"]), ("go on", "2026-12-15 10:00"))

    def test_several_active_grants(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.grant("2026-12-15-new", "2026-12-15 10:00", ["q"])
        self.grant("2026-12-15-old", "2026-12-15 09:30", ["p"])
        self.assertEqual(self.collect_problems(), [])
        self.expect("supervised", "auto", "manual", allowed=True, grant="2026-12-15-old")

    def test_unstated_limits_are_problems_while_a_grant_is_active(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.criteria.write_text("- **Run limits:** **3** results (K), **0** items (N), **2** hours (T), "
                                 "**3** parks (park breaker).\n")
        self.assertEqual(self.collect_problems(), [])
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["p"])
        self.assertEqual(self.collect_problems(),
                         ["run limit N not stated in docs/criteria.md#operating-modes; using 15",
                          "run limit starts cap not stated in docs/criteria.md#operating-modes; using 5"])
        self.assertEqual(board.run_limits(self.criteria), [3, 15, 2])
        self.assertEqual(board.run_caps(self.criteria), [3, 5])

    def test_missing_or_zero_limits_use_the_defaults(self):
        for text in ("no limits\n", "- **Run limits:** **0** results (K), **0** items (N), **0** hours (T), "
                                    "**0** parks (park breaker), **0** starts (starts cap).\n"):
            self.criteria.write_text(text)
            with self.subTest(text=text):
                self.assertEqual((board.run_limits(self.criteria), board.run_caps(self.criteria)), ([3, 15, 12], [3, 5]))
                self.assertEqual(board.unstated_limits(self.criteria),
                                 [("K", 3), ("N", 15), ("T", 12), ("park breaker", 3), ("starts cap", 5)])

    def test_waiting_prints_active_grant(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        self.assertEqual(self.run_main("--waiting")[1], "Nothing is waiting on you.\n")
        start = self.recent()
        self.grant("2026-12-15-run", start, ["p", "q"], words="keep working until truly blocked")
        self.grant("2026-12-14-gone", "2026-12-14 09:00", ["p"], ended=True)
        self.assertEqual(self.run_main("--waiting")[1], "Nothing is waiting on you.\n"
                         f"Grant: keep working until truly blocked (run 2026-12-15-run: p, q, since {start}, no owner)\n")

    def test_grant_owner(self):
        for line, owner in (("a", {"id": "a", "name": None}), ("a (alpha)", {"id": "a", "name": "alpha"}),
                            ("a (my (b) one)", {"id": "a", "name": "my (b) one"}), ("<!-- x -->\n", None), ("", None),
                            ("a b", None)):
            with self.subTest(line=line):
                self.grant("2026-12-15-run", "2026-12-15 10:00", ["p"], owner=line)
                self.assertEqual(board.grants(self.ws)[0]["owner"], owner)
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["p"])
        self.assertIsNone(board.grants(self.ws)[0]["owner"])

    def test_waiting_shows_the_grant_owner(self):
        start = self.recent()
        for line, shown in (("a1", "owner a1 (not in charge)"), ("a1 (alpha)", "owner alpha (not in charge)"),
                            ("", "no owner"), (None, "no owner")):
            with self.subTest(line=line):
                self.grant("2026-12-15-run", start, ["p", "q"], owner=line)
                self.assertEqual(self.run_main("--waiting")[1],
                                 "Nothing is waiting on you.\n"
                                 f"Grant: keep going (run 2026-12-15-run: p, q, since {start}, {shown})\n")

    def test_waiting_labels_lapsed_grant(self):
        for start, label in (("2026-12-15 10:00", "Grant"), ("2026-12-15 09:00", "Grant (lapsed: 2 h since the grant started)")):
            with self.subTest(start=start):
                grant = {"id": "a", "words": "keep going", "projects": ["p"], "start": start, "owner": None}
                self.assertEqual(board.render_waiting([], active=[grant], now=self.NOW, criteria_path=self.criteria),
                                 f"Nothing is waiting on you.\n{label}: keep going (run a: p, since {start}, no owner)")

    def test_project_held_by_several_runs_is_a_problem_naming_them(self):
        lapsed = "2 h since the grant started"
        cases = (
            ("2026-12-15 09:30", "2026-12-15 10:00", ["grants: p is held by 2 active runs (new, old); new applies there"]),
            ("2026-12-15 08:00", "2026-12-15 10:00", ["grants: p is held by 2 active runs (new, old); new applies there",
                                                      f"grants: old has lapsed ({lapsed}); end it"]),
            ("2026-12-15 10:00", "2026-12-15 11:01", ["grants: p is held by 2 active runs (new, old); old applies there",
                                                      "grants: new has lapsed (grant start in the future); end it"]),
            ("2026-12-15 08:00", "2026-12-15 08:30", ["grants: p is held by 2 active runs (new, old)",
                                                      f"grants: new has lapsed ({lapsed}); end it",
                                                      f"grants: old has lapsed ({lapsed}); end it"]))
        for old, new, expected in cases:
            with self.subTest(old=old, new=new):
                self.grant("old", old, ["p", "q"])
                self.grant("new", new, ["p"])
                self.grant("gone", "2026-12-15 10:30", ["p"], ended=True)
                self.assertEqual(self.collect_problems(), expected)

    def test_each_shared_project_is_its_own_problem(self):
        self.grant("a", "2026-12-15 10:00", ["p", "q"])
        self.grant("b", "2026-12-15 10:10", ["q", "p"])
        self.grant("c", "2026-12-15 10:20", ["q"])
        self.assertEqual(self.collect_problems(), ["grants: p is held by 2 active runs (b, a); b applies there",
                                                   "grants: q is held by 3 active runs (c, b, a); c applies there"])

    def test_collect_reports_problems(self):
        self.project("## Mode\nfast\n")
        self.project("## Mode\nautonomous\n", name="q")
        self.assertEqual(self.collect_problems(), [
            "projects/p/project.md: invalid mode 'fast' (supervised or autonomous)",
            "projects/q/project.md: mode autonomous without `Autonomy allowed: yes`; counts as supervised"])

    @staticmethod
    def recent():
        return (board.datetime.datetime.now() - board.datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.ws), *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = board.main()
        return code, out.getvalue(), err.getvalue()

    def test_policy_line_and_json(self):
        self.project("## Mode\nAutonomy allowed: yes\n\n## Gate policy\nmanual\n")
        self.assertEqual(self.run_main("--policy", "p"), (
            0, "mode: custom · gate: manual · merge: manual · standing: no · autonomy allowed: yes\n", ""))
        self.grant("2026-12-15-run", self.recent(), ["p"])
        self.assertEqual(self.run_main("--policy", "p")[1],
                         "mode: custom · gate: auto · merge: manual · standing: yes · autonomy allowed: yes"
                         " · grant: 2026-12-15-run\n")
        self.assertEqual(json.loads(self.run_main("--json")[1])["policy"], {"p": {
            "mode": "custom", "gate": "auto", "merge": "manual", "standing": True, "autonomy_allowed": True,
            "grant": "2026-12-15-run", "waives": False}})
        self.grant("2026-12-15-run", self.recent(), ["p"], waives="yes")
        self.assertEqual(self.run_main("--policy", "p")[1],
                         "mode: custom · gate: auto · merge: manual · standing: yes · autonomy allowed: yes"
                         " · grant: 2026-12-15-run · waives gates: yes\n")
        self.project("## Mode\nautonomous\nAutonomy allowed: yes\n", name="q")
        self.grant("2026-12-15-run", self.recent(), ["q"])
        self.assertEqual(self.run_main("--policy", "q")[1],
                         "mode: autonomous · gate: auto · merge: auto · standing: yes · autonomy allowed: yes"
                         " · grant: 2026-12-15-run\n")

    def test_unknown_project(self):
        self.assertEqual(self.run_main("--policy", "nope"), (1, "", "board.py: no project nope\n"))

    def test_run_stop_cli(self):
        self.assertEqual(self.run_main("--run-stop"), (3, "", "board.py: no active run\n"))
        self.grant("2026-12-15-run", "2026-12-15 10:00", ["p"])
        self.assertEqual(self.run_main("--run-stop"), (0, "no active item waiting on Claude\n", ""))

    def test_unparsed_run_log_lines_warn_once_per_mode_and_do_not_count(self):
        self.project("## Mode\nsupervised\nAutonomy allowed: yes\n")
        (self.ws / "projects/p/items/001-x").mkdir(parents=True)
        (self.ws / "projects/p/items/001-x/item.md").write_text(
            '---\nid: "001"\ntitle: t\nkind: feature\nstatus: active\nphase: deliver\nsize: S\ncreated: 2026-12-01\n'
            "---\n\n## Log\n- 2026-12-01: created\n")
        t = self.recent()
        valid = [f"- {t}: p/001 blocked", f"- {t}: p/001 failed", f"- {t}: p/001 blocked"]
        bad = [f"- {t}: p/001 advanced extra", f"- {t}: p/001 finished"]
        modes = (("--run-stop",), ("--next-start",), (), ("--json",), ("--waiting",))
        self.grant("2026-12-15-run", t, ["p"], log="\n".join(valid) + "\n")
        clean = {m: self.run_main(*m) for m in modes}
        self.assertEqual(clean[("--run-stop",)], (0, "3 blocked or failed in a row\n", ""))
        self.grant("2026-12-15-run", t, ["p"], log="<!-- - YYYY-MM-DD HH:MM: <project>/<id> <event> -->\n"
                   + "\n".join([valid[0], bad[0], valid[1], bad[1], valid[2]]) + "\n")
        warnings = (f"warning: 2026-12-15-run run log line 2 not counted: {bad[0]}\n"
                    f"warning: 2026-12-15-run run log line 4 not counted: {bad[1]}\n")
        for mode in modes:
            with self.subTest(mode=mode):
                code, out, err = self.run_main(*mode)
                self.assertEqual((code, out, err), clean[mode][:2] + (warnings,))
        self.assertEqual(board.grants(self.ws)[0]["log"], [(t, "p/001", e) for e in ("blocked", "failed", "blocked")])


class PrItem(unittest.TestCase):
    URL = "https://github.com/o/r/pull/12"

    def run_main(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(FIXTURE), "--pr", *args]), \
                contextlib.redirect_stdout(out):
            code = board.main()
        return code, out.getvalue()

    def test_match_in_projects_and_archive(self):
        self.assertEqual(self.run_main("v"), (0, "p/050\n"))
        self.assertEqual(self.run_main(self.URL), (0, "p/068\n"))

    def test_no_match_prints_nothing(self):
        self.assertEqual(self.run_main("https://github.com/o/r/pull/99"), (0, ""))

    def test_prefix_does_not_match(self):
        self.assertEqual(self.run_main(self.URL[:-1]), (0, ""))
        self.assertEqual(self.run_main(self.URL + "3"), (0, ""))

    def test_bad_argument_exits_nonzero(self):
        for args in ((), ("",)):
            with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
                self.run_main(*args)
            self.assertNotEqual(raised.exception.code, 0)


class RunStop(unittest.TestCase):
    START = board.datetime.datetime(2026, 12, 15, 10, 0)
    ITEMS = [{"project": "p", "status": "active", "waiting_on": "claude"}]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.criteria = pathlib.Path(tmp.name) / "criteria.md"
        self.criteria.write_text("- **Run limits:** stops after **3** results in a row (K), **4** items (N) or "
                                 "**2** hours (T) *(provisional)*.\n")

    def stop(self, *events, items=ITEMS, hours=1, start="2026-12-15 10:00", criteria=None):
        log = [(f"2026-12-15 10:{n:02}", ref, e) for n, (ref, e) in enumerate(e.split() for e in events)]
        grant = {"start": start, "projects": ["p", "q"], "log": log}
        now = self.START + board.datetime.timedelta(hours=hours)
        return board.run_stop(self.criteria.parent, grant, items, now, criteria or self.criteria)

    def test_nothing_fires(self):
        self.assertIsNone(self.stop("p/1 advanced", "p/2 failed", "p/2 blocked"))

    def test_no_active_item_waiting_on_claude(self):
        for items in ([], [{"project": "r", "status": "active", "waiting_on": "claude"}],
                      [{"project": "p", "status": "active", "waiting_on": "you"}],
                      [{"project": "q", "status": "proposed", "waiting_on": "claude"}]):
            with self.subTest(items=items):
                self.assertEqual(self.stop(items=items), "no active item waiting on Claude")

    def test_k_in_a_row(self):
        self.assertEqual(self.stop("p/1 failed", "p/2 blocked", "p/2 failed"), "3 blocked or failed in a row")

    def test_parks_do_not_count(self):
        self.assertEqual(self.stop("p/1 failed", "p/1 parked", "p/2 failed", "p/3 blocked"),
                         "3 blocked or failed in a row")
        self.assertIsNone(self.stop("p/1 failed", "p/1 parked", "p/2 parked", "p/2 blocked"))

    def test_starts_do_not_count_toward_k(self):
        self.assertEqual(self.stop("p/1 failed", "p/2 started", "p/2 failed", "p/3 blocked"),
                         "3 blocked or failed in a row")

    def test_fewer_than_k_or_broken_run(self):
        self.assertIsNone(self.stop("p/1 failed", "p/2 blocked"))
        self.assertIsNone(self.stop("p/1 failed", "p/2 advanced", "p/2 blocked", "p/2 failed"))

    def test_item_cap(self):
        self.assertIsNone(self.stop("p/1 advanced", "p/2 closed", "q/1 parked", "p/1 closed"))
        self.assertIsNone(self.stop("p/1 advanced", "p/2 closed", "q/1 parked", "q/2 advanced"))
        self.assertEqual(self.stop("p/1 advanced", "p/2 closed", "q/1 parked", "q/2 advanced", "q/1 blocked"),
                         "4 items in the run")

    def test_item_cap_counts_only_progress(self):
        missing = self.criteria.parent / "none.md"
        progressed = [f"p/{n} advanced" for n in range(1, 15)]
        for n in range(5):
            progressed.insert(n * 2, f"q/{n} parked")
        self.assertIsNone(self.stop(*progressed, "q/9 started", criteria=missing))
        self.assertEqual(self.stop(*progressed, "p/15 closed", criteria=missing), "15 items in the run")

    def test_park_breaker(self):
        self.assertEqual(self.stop("p/1 parked", "p/2 parked", "p/3 parked"),
                         "3 parked since the last advanced or closed")
        self.assertEqual(self.stop("p/1 advanced", "p/1 parked", "p/2 failed", "p/2 parked", "p/3 parked"),
                         "3 parked since the last advanced or closed")
        self.assertIsNone(self.stop("p/1 parked", "p/2 parked", "p/3 advanced", "p/3 parked", "p/4 parked",
                                    "p/4 closed", "p/5 parked"))

    def test_park_breaker_read_from_criteria(self):
        self.criteria.write_text("- **Run limits:** stops after **3** results in a row (K), **2** parks (park breaker), "
                                 "**4** items (N) or **2** hours (T) *(provisional)*.\n")
        self.assertIsNone(self.stop("p/1 parked"))
        self.assertEqual(self.stop("p/1 parked", "p/2 parked"), "2 parked since the last advanced or closed")

    def test_time_limit(self):
        self.assertIsNone(self.stop(hours=1.99))
        self.assertEqual(self.stop(hours=2), "2 h since the grant started")
        self.assertEqual(self.stop(start="soon"), "unreadable grant start 'soon'")
        self.assertEqual(self.stop(start="2026-12-15 11:01"), "grant start in the future")

    def test_order(self):
        self.assertEqual(self.stop("p/1 failed", "p/2 failed", "q/1 failed", "q/2 failed", items=[], hours=5),
                         "no active item waiting on Claude")
        self.assertEqual(self.stop("p/1 failed", "p/2 failed", "q/1 failed", "q/2 failed", hours=5),
                         "3 blocked or failed in a row")
        self.assertEqual(self.stop("p/1 advanced", "p/2 advanced", "q/1 advanced", "q/2 advanced", hours=5),
                         "4 items in the run")

    def test_defaults_when_missing(self):
        missing = self.criteria.parent / "none.md"
        self.assertEqual(board.run_limits(missing), [3, 15, 12])
        self.assertEqual(self.stop(hours=12, criteria=missing), "12 h since the grant started")

    def test_lapse_counts_only_from_start(self):
        grant = {"start": "2026-12-15 10:00", "log": [("2026-12-15 10:00", "p/1 advanced")]}
        hours = lambda h: self.START + board.datetime.timedelta(hours=h)
        self.assertIsNone(board.lapse(grant, hours(11)))
        self.assertEqual(board.lapse(grant, hours(13)), "12 h since the grant started")

    def test_caps_default_when_missing(self):
        self.assertEqual(board.run_caps(self.criteria.parent / "none.md"), [3, 5])



class BacklogStarts(unittest.TestCase):
    NOW = board.datetime.datetime(2026, 12, 15, 11, 0)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.criteria = self.ws / "criteria.md"
        self.criteria.write_text("- **Run limits:** stops after **12** hours (T). It starts at most **2** backlog items "
                                 "(starts cap).\n")

    def item(self, n, project="p", status="proposed", size="S", risk="", depends="", line="created", allowed="yes"):
        folder = self.ws / f"projects/{project}/items/{n}-x"
        folder.mkdir(parents=True)
        if not (folder.parents[1] / "project.md").exists():
            (folder.parents[1] / "project.md").write_text(f"# {project}\n\n## Mode\nAutonomy allowed: {allowed}\n")
        extra = (f"risk: {risk}\n" if risk else "") + (f"depends_on: [{depends}]\n" if depends else "")
        (folder / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: discover\n'
                                        f"size: {size}\ncreated: 2026-12-01\n{extra}---\n\n## Log\n- 2026-12-01: {line}\n")

    def next_start(self, started=0, projects=("p",), me=None):
        items = board.collect(self.ws, criteria_path=self.criteria, now=self.NOW)[0]
        grant = {"start": "2026-12-15 10:00", "projects": list(projects),
                 "log": [("2026-12-15 10:00", f"p/{n}", "started") for n in range(started)]}
        found = board.backlog_next(self.ws, grant, items, self.criteria, me=me, now=self.NOW)
        stop = board.run_stop(self.ws, grant, items, self.NOW, self.criteria, me=me)
        return (found and found["id"]), stop

    def claim(self, sid, *scopes, minutes_ago=5, now=None):
        seen = ((now or self.NOW) - board.datetime.timedelta(minutes=minutes_ago)).astimezone(
            board.datetime.timezone.utc).isoformat()
        (self.ws / "sessions").mkdir(exist_ok=True)
        (self.ws / f"sessions/{sid}.json").write_text(json.dumps(
            {"id": sid, "started": seen, "seen": seen, "projects": [], "items": [{"scope": s} for s in scopes]}))

    def test_starts_first_eligible_in_board_order(self):
        self.item("001", size="M")
        self.item("002", risk="none", size="L")
        self.item("003")
        self.assertEqual(self.next_start(), ("002", None))

    def test_ineligible_items_are_not_started(self):
        cases = {"risk area": dict(risk="[auth]"), "M with blank risk": dict(size="M"),
                 "unmet dependency": dict(depends="9"), "other project": dict(project="q"),
                 "waiting on you": dict(line="waiting on you: which store?")}
        for name, kw in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.ws = pathlib.Path(tmp)
                self.item("001", **kw)
                self.assertEqual(self.next_start(), (None, "no active item waiting on Claude"))

    def test_project_must_allow_autonomy(self):
        self.item("001", allowed="no")
        self.assertEqual(self.next_start(), (None, "no active item waiting on Claude"))

    def test_done_or_dropped_dependencies_are_met(self):
        self.item("002", status="done")
        self.item("003", status="dropped")
        self.item("001", depends="2, 3")
        self.assertEqual(self.next_start(), ("001", None))

    def test_none_while_an_active_item_waits_on_claude(self):
        self.item("001")
        self.item("002", status="active", line="waiting on you: x")
        self.assertEqual(self.next_start(), ("001", None))
        self.item("003", status="active")
        self.assertEqual(self.next_start(), (None, None))

    def test_starts_cap(self):
        self.item("001")
        self.assertEqual(self.next_start(started=1), ("001", None))
        self.assertEqual(self.next_start(started=2), (None, "no active item waiting on Claude"))

    def test_active_items_claimed_elsewhere_stop_the_run(self):
        self.item("001", status="active")
        self.item("002", status="active")
        self.claim("b", "p/001", "p/002")
        self.assertEqual(self.next_start(me="a"), (None, "no active item waiting on Claude"))

    def test_stale_claims_do_not_count(self):
        self.item("001", status="active")
        self.claim("b", "p/001", minutes_ago=31)
        self.assertEqual(self.next_start(me="a"), (None, None))

    def test_backlog_skips_a_proposed_item_claimed_elsewhere(self):
        self.item("001")
        self.item("002")
        self.claim("b", "p/001")
        self.assertEqual(self.next_start(me="a"), ("002", None))

    def test_own_claims_do_not_hide_items(self):
        self.item("001")
        self.claim("a", "p/001")
        self.assertEqual(self.next_start(me="a"), ("001", None))
        self.item("002", status="active")
        self.claim("a", "p/001", "p/002")
        self.assertEqual(self.next_start(me="a"), (None, None))

    def test_no_session_id_filters_nothing(self):
        self.item("001", status="active")
        self.claim("b", "p/001")
        self.assertEqual(self.next_start(), (None, None))

    def test_missing_or_corrupt_session_files_filter_nothing(self):
        self.item("001", status="active")
        self.assertEqual(self.next_start(me="a"), (None, None))
        (self.ws / "sessions").mkdir()
        (self.ws / "sessions/b.json").write_text("{not json")
        (self.ws / "sessions/c.json").write_text(json.dumps({"id": "c", "items": "p/001", "seen": "soon"}))
        self.assertEqual(self.next_start(me="a"), (None, None))

    def test_cli_takes_session_id_from_flag_then_env(self):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for flag, status, numbers, hidden, shown in (
                ("--run-stop", "active", ("001",), "no active item waiting on Claude\n", ""),
                ("--next-start", "proposed", ("001", "002"), "p/002\n", "p/001\n")):
            with self.subTest(flag), tempfile.TemporaryDirectory() as tmp:
                self.ws = pathlib.Path(tmp)
                for n in numbers:
                    self.item(n, status=status)
                (self.ws / "grants").mkdir()
                start = board.datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
                (self.ws / "grants/g.md").write_text(f"# Grant\n\n## Start\n{start}\n\n## Projects\n- p\n")
                self.claim("b", "p/001", now=board.datetime.datetime.now())

                def run(*args, **extra):
                    return subprocess.run(
                        [sys.executable, "-I", str(ROOT / "scripts/board.py"), "--workspace", str(self.ws), flag, *args],
                        capture_output=True, text=True, env={**env, **extra}).stdout
                self.assertEqual(run("--session", "a"), hidden)
                self.assertEqual(run(CLAUDE_CODE_SESSION_ID="a"), hidden)
                self.assertEqual(run("--session", "b", CLAUDE_CODE_SESSION_ID="a"), shown)
                self.assertEqual(run(), shown)

    def test_claims_leave_item_rows_unchanged(self):
        self.item("001", status="active")
        self.item("002")

        def rows(*args):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.ws), "--session", "a", *args]), \
                    contextlib.redirect_stdout(out):
                board.main()
            return out.getvalue()
        before = rows(), json.loads(rows("--json"))["items"]
        self.claim("b", "p/001", "p/002", now=board.datetime.datetime.now())
        self.assertEqual((rows(), json.loads(rows("--json"))["items"]), before)
        self.assertIn("| 002 | t |", before[0])

    def test_collect_exposes_risk_and_deps_met(self):
        self.item("001", depends="2")
        self.item("002", size="M")
        items = {i["id"]: i for i in board.collect(self.ws, criteria_path=self.criteria, now=self.NOW)[0]}
        self.assertEqual((items["001"]["risk"], items["001"]["deps_met"]), ([], False))
        self.assertEqual((items["002"]["risk"], items["002"]["deps_met"]), (["unknown"], True))

    def test_next_start_cli(self):
        self.item("001")
        def run():
            done = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/board.py"), "--workspace", str(self.ws),
                                   "--next-start"], capture_output=True, text=True)
            return done.returncode, done.stdout
        self.assertEqual(run(), (3, ""))
        (self.ws / "grants").mkdir()

        def grant(hours_ago, starts=0):
            start = (board.datetime.datetime.now() - board.datetime.timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M")
            log = "".join(f"- {start}: p/{n} started\n" for n in range(starts))
            (self.ws / "grants/g.md").write_text(f"# Grant\n\n## Start\n{start}\n\n## Projects\n- p\n\n## Run log\n{log}")
        grant(1)
        self.assertEqual(run(), (0, "p/001\n"))
        grant(1, starts=4)
        self.assertEqual(run(), (0, "p/001\n"))
        grant(1, starts=5)
        self.assertEqual(run(), (0, ""))
        grant(13)
        self.assertEqual(run(), (0, ""))


class RunSlots(unittest.TestCase):
    NOW, setUp, item, claim = BacklogStarts.NOW, BacklogStarts.setUp, BacklogStarts.item, BacklogStarts.claim
    GRANT = {"id": "g", "start": "2026-12-15 10:00", "projects": ["p"], "log": []}

    def slots(self, **rows):
        (self.ws / "slots.json").write_text(json.dumps({"rows": {sid: {"grant": "g", "replaced": False, **r}
                                                                 for sid, r in rows.items()},
                                                        "relaunches": {}, "renames": "on"}))

    def stop(self, *events):
        items = board.collect(self.ws, criteria_path=self.criteria, now=self.NOW)[0]
        grant = {**self.GRANT, "log": [("2026-12-15 10:00", *e.split()) for e in events]}
        return board.run_stop(self.ws, grant, items, self.NOW, self.criteria, me="a")

    PARKS = ("p/2 parked", "p/3 parked", "p/4 parked")

    def test_park_breaker_off_while_a_slot_works(self):
        self.item("001", status="active")
        self.slots(b={"item": "p/001"}, c={"ending": True})
        self.assertIsNone(self.stop(*self.PARKS))
        self.assertEqual(self.stop("p/2 failed", "p/3 failed", "p/4 failed"), "3 blocked or failed in a row")

    def test_park_breaker_fires_without_a_working_slot(self):
        self.item("001", status="active")
        fired = "3 parked since the last advanced or closed"
        self.assertEqual(self.stop(*self.PARKS), fired)
        for row in ({"replaced": True}, {"ending": True}, {"grant": "old"}):
            with self.subTest(row=row):
                self.slots(b={"item": "p/001", **row})
                self.assertEqual(self.stop(*self.PARKS), fired)

    def test_run_stop_silent_while_another_slot_holds_the_last_item(self):
        self.item("001", status="active")
        self.claim("b", "p/001")
        fired = "no active item waiting on Claude"
        self.assertEqual(self.stop(), fired)
        self.slots(b={"item": "p/001"})
        self.assertIsNone(self.stop())
        self.slots(b={"item": None})
        self.assertIsNone(self.stop())
        for rows in ({"b": {"item": "p/001", "replaced": True}}, {"b": {"item": "p/001", "grant": "old"}}):
            with self.subTest(rows=rows):
                self.slots(**rows)
                self.assertEqual(self.stop(), fired)
        (self.ws / "slots.json").write_text("{")
        self.assertEqual(self.stop(), fired)

    def test_run_stop_silent_while_a_slot_is_assigned_the_item(self):
        self.item("001", status="active")
        self.claim("x", "p/001")
        self.slots(c={"item": "p/001"})
        self.assertIsNone(self.stop())

    def test_next_start_unchanged_by_slots(self):
        self.item("001")
        self.item("002")
        self.claim("b", "p/001")
        self.slots(b={"item": "p/001"})
        items = board.collect(self.ws, criteria_path=self.criteria, now=self.NOW)[0]
        self.assertEqual(board.backlog_next(self.ws, self.GRANT, items, self.criteria, me="a", now=self.NOW)["id"],
                         "002")

    def test_run_stop_cli_reads_the_grants_slots(self):
        self.item("001", status="active")
        (self.ws / "grants").mkdir()
        start = board.datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        (self.ws / "grants/g.md").write_text(f"# Grant\n\n## Start\n{start}\n\n## Projects\n- p\n")
        self.claim("b", "p/001", now=board.datetime.datetime.now())
        self.slots(b={"item": "p/001"})
        done = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/board.py"), "--workspace", str(self.ws),
                               "--run-stop", "--session", "a"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ""))


class SeveralRuns(unittest.TestCase):
    item, claim = BacklogStarts.item, BacklogStarts.claim
    ORDERS = ({"a": 2, "b": 1}, {"a": 1, "b": 2})

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()

    def run_file(self, stem, *projects, hours=1, owner="", events=(), ended=False, waives="no"):
        """Writes the run and returns its start."""
        start = (board.datetime.datetime.now() - board.datetime.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")
        (self.ws / f"grants/{stem}.md").write_text(
            f"# Grant\n\n## Words\ngo on {stem}\n\n## Start\n{start}\n\n## Projects\n" + "".join(f"- {p}\n" for p in projects)
            + f"\n## Waives gates\n{waives}\n\n## Owner\n{owner}\n\n## Run log\n"
            + "".join(f"- {start}: {e}\n" for e in events) + "\n## Ended\n"
            + (f"ended: {start if ended is True else ended}: user\n" if ended else ""))
        return start

    def slots(self, **rows):
        (self.ws / "slots.json").write_text(json.dumps(
            {"rows": {sid: {"item": None, "replaced": False, **r} for sid, r in rows.items()}, "relaunches": {},
             "renames": "on"}))

    def board(self, *args, me="window"):
        out, err = io.StringIO(), io.StringIO()
        argv = ["board.py", "--workspace", str(self.ws), *(("--session", me) if me else ()), *args]
        with mock.patch.object(sys, "argv", argv), mock.patch.dict(os.environ), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
            code = board.main()
        return code, out.getvalue(), err.getvalue()

    def found(self, sid=None, named=None, rows=False):
        """The run's id, `none`, or the ids of several."""
        try:
            return board.find_run(self.ws, sid, named, rows)["id"]
        except board.NoRun:
            return "none"
        except board.SeveralRuns as err:
            return re.findall(r"(\w+) \(", str(err))

    def policy(self, project):
        policy = board.project_policy(self.ws, project)
        return policy["grant"], policy["gate"], policy["waives"]

    def test_each_project_takes_the_policy_of_its_own_run(self):
        self.item("001")
        self.item("001", project="q")
        for hours in self.ORDERS:
            with self.subTest(hours=hours):
                self.run_file("a", "p", hours=hours["a"], waives="yes")
                self.run_file("b", "q", hours=hours["b"])
                self.assertEqual((self.policy("p"), self.policy("q")), (("a", "auto", True), ("b", "auto", False)))

    def test_shared_project_takes_the_policy_of_the_newest_run_not_lapsed(self):
        self.item("001")
        for older, newer, expected in ((2, 1, ("new", "auto", False)), (2, -1, ("old", "auto", True)),
                                       (14, 13, (None, "manual", False))):
            with self.subTest(older=older, newer=newer):
                self.run_file("old", "p", hours=older, waives="yes")
                self.run_file("new", "p", hours=newer)
                self.assertEqual(self.policy("p"), expected)

    def test_shared_project_is_held_by_the_newest_run_once_both_lapsed(self):
        self.run_file("old", "p", hours=14)
        self.run_file("new", "p", hours=13)
        self.assertEqual(self.found(named="p"), "new")

    def test_named_run_is_a_run_id_first_then_a_project(self):
        self.run_file("a", "p", "b", hours=1, owner="hq")
        self.run_file("b", "q", hours=2)
        self.run_file("gone", "r", ended=True)
        for named, expected in (("p", "a"), ("q", "b"), ("a", "a"), ("b", "b"), ("r", "none"), ("gone", "none"),
                                ("", "none")):
            with self.subTest(named=named):
                self.assertEqual(self.found("hq", named), expected)

    def test_unnamed_run_is_the_one_the_session_owns_or_is_a_slot_of(self):
        self.slots(sa={"grant": "a"}, sb={"grant": "b"})
        for hours in self.ORDERS:
            self.run_file("a", "p", hours=hours["a"], owner="ha")
            self.run_file("b", "q", hours=hours["b"], owner="hb (beta)")
            for sid, expected in (("ha", "a"), ("sa", "a"), ("hb", "b"), ("sb", "b")):
                with self.subTest(hours=hours, sid=sid):
                    self.assertEqual(self.found(sid), expected)

    def test_unnamed_run_is_never_guessed_from_several(self):
        self.run_file("a", "p", hours=3, owner="hq")
        for sid in ("window", None):
            self.assertEqual(self.found(sid), "a")
        self.run_file("b", "q", hours=2, owner="other")
        self.assertEqual((self.found("hq"), self.found("window"), self.found()), ("a", ["b", "a"], ["b", "a"]))
        self.run_file("c", "r", hours=1, owner="hq")
        self.assertEqual(self.found("hq"), ["c", "a"])

    def test_former_owner_goes_on_to_the_only_active_run_except_for_its_slots(self):
        self.run_file("older", "p", hours=5, owner="hq", ended=True)
        self.run_file("mine", "p", hours=4, owner="hq", ended=True)
        self.assertEqual((self.found("hq"), self.found("hq", rows=True)), ("none", "mine"))
        self.run_file("b", "q", owner="other")
        self.assertEqual((self.found("hq"), self.found("hq", rows=True)), ("b", "mine"))
        self.run_file("c", "p", owner="hq")
        self.assertEqual((self.found("hq"), self.found("hq", rows=True)), ("c", "c"))

    def test_a_former_owners_slot_commands_act_on_the_run_that_ended_last(self):
        early, late = "2026-12-15 10:00", "2026-12-15 11:00"
        for hours in self.ORDERS:
            newer = min(hours, key=hours.get)
            for a, b, expected in ((late, early, "a"), (early, late, "b"), (early, "?", "a"), ("?", early, "b"),
                                   (late, late, newer), ("?", "?", newer)):
                with self.subTest(hours=hours, a=a, b=b):
                    self.run_file("a", "p", hours=hours["a"], owner="hq", ended=a)
                    self.run_file("b", "q", hours=hours["b"], owner="hq", ended=b)
                    self.assertEqual(self.found("hq", rows=True), expected)

    def test_only_slot_commands_name_an_ended_run_and_only_by_its_id(self):
        self.run_file("gone", "r", owner="hq", ended=True)
        self.run_file("a", "p", owner="hq")
        for named, rows, expected in (("gone", True, "gone"), ("gone", False, "none"), ("r", True, "none"),
                                      ("a", True, "a"), ("p", True, "a")):
            with self.subTest(named=named, rows=rows):
                self.assertEqual(self.found("hq", named, rows), expected)

    def test_slot_of_an_ended_run_has_no_active_run(self):
        self.run_file("mine", "p", hours=4, owner="hq", ended=True)
        self.run_file("b", "q")
        self.slots(s={"grant": "mine"})
        self.assertEqual((self.found("s"), self.found("s", rows=True), self.found("s", "q")), ("none", "mine", "b"))
        self.assertEqual(self.board("--run-stop", me="s"), (3, "", "board.py: no active run\n"))

    def test_unreadable_slot_record_leaves_the_only_run(self):
        self.run_file("a", "p")
        (self.ws / "slots.json").write_text("{")
        self.assertEqual(self.found("s"), "a")

    def test_commands_refuse_without_a_run_to_act_on(self):
        self.item("001")
        for flag in ("--run-stop", "--next-start"):
            with self.subTest(flag):
                self.run_file("a", "p", hours=2)
                self.run_file("b", "q", "r", hours=1)
                self.assertEqual(self.board(flag), (2, "", "board.py: several active runs: b (q, r), a (p); "
                                                           "name a project or run id with --run\n"))
                self.assertEqual(self.board(flag, "--run", "s"), (3, "", "board.py: no active run for 's'\n"))

    def test_next_start_and_run_stop_act_on_the_named_or_own_run(self):
        self.item("001")
        self.item("001", project="q", status="active")
        for hours in self.ORDERS:
            self.run_file("a", "p", hours=hours["a"], owner="ha", events=["p/009 blocked", "p/009 odd"])
            self.run_file("b", "q", hours=hours["b"], owner="hb", events=["q/001 failed"] * 3)
            for args, me in ((("--run", "p"), "window"), (("--run", "a"), "hb"), ((), "ha")):
                with self.subTest(hours=hours, args=args, me=me):
                    code, out, err = self.board("--next-start", *args, me=me)
                    self.assertEqual((code, out), (0, "p/001\n"))
                    self.assertIn("a run log line 2 not counted", err)
                    self.assertEqual(self.board("--run-stop", *args, me=me)[:2], (0, ""))
            for args, me in ((("--run", "q"), "window"), (("--run", "b"), "ha"), ((), "hb")):
                with self.subTest(hours=hours, args=args, me=me):
                    self.assertEqual(self.board("--next-start", *args, me=me), (0, "", ""))
                    self.assertEqual(self.board("--run-stop", *args, me=me), (0, "3 blocked or failed in a row\n", ""))

    def test_a_limit_reached_in_one_run_leaves_the_other_going(self):
        self.item("001", status="active")
        self.item("001", project="q")
        cases = {"3 blocked or failed in a row": dict(events=["p/001 failed"] * 3),
                 "3 parked since the last advanced or closed": dict(events=["p/001 parked"] * 3),
                 "15 items in the run": dict(events=[f"p/{n:03} closed" for n in range(15)]),
                 "12 h since the grant started": dict(hours=13)}
        for hours in (0.5, 3):
            self.run_file("b", "q", hours=hours, owner="hb")
            for fired, kw in cases.items():
                with self.subTest(fired, hours=hours):
                    self.run_file("a", "p", **{"hours": 1, "owner": "ha", **kw})
                    self.assertEqual(self.board("--run-stop", me="ha"), (0, fired + "\n", ""))
                    self.assertEqual(self.board("--run-stop", me="hb"), (0, "", ""))
                    self.assertEqual(self.board("--next-start", me="hb"), (0, "q/001\n", ""))
                    self.assertEqual(self.policy("q")[0], "b")

    def test_starts_cap_counts_only_the_runs_own_starts(self):
        self.item("001")
        self.item("001", project="q")
        self.run_file("a", "p", hours=2, owner="ha", events=["p/009 started"] * 5)
        self.run_file("b", "q", hours=1, owner="hb", events=["q/009 started"] * 4)
        self.assertEqual((self.board("--next-start", me="ha")[1], self.board("--next-start", me="hb")[1]),
                         ("", "q/001\n"))

    def test_older_run_starts_nothing_in_a_shared_project(self):
        self.item("001")
        self.item("001", project="q")
        starts = lambda: [self.board("--next-start", me=me)[1] for me in ("old-hq", "new-hq")]
        self.run_file("old", "p", "q", hours=2, owner="old-hq")
        self.run_file("new", "p", hours=1, owner="new-hq")
        self.assertEqual(starts(), ["q/001\n", "p/001\n"])
        self.run_file("old", "p", hours=2, owner="old-hq")
        self.assertEqual(starts(), ["", "p/001\n"])
        self.assertEqual(self.board("--run-stop", me="old-hq")[1], "no active item waiting on Claude\n")
        self.run_file("new", "p", hours=-1, owner="new-hq")
        self.assertEqual(starts(), ["p/001\n", ""])

    def test_active_item_in_a_shared_project_is_the_older_runs_work_only_in_its_slot(self):
        self.item("001", status="active")
        self.item("001", project="q")
        self.run_file("old", "p", "q", hours=2, owner="old-hq")
        self.run_file("new", "p", hours=1, owner="new-hq")
        self.assertEqual(self.board("--next-start", me="old-hq")[1], "q/001\n")
        self.run_file("old", "p", hours=2, owner="old-hq")
        fired = "no active item waiting on Claude\n"
        self.assertEqual((self.board("--run-stop", me="old-hq")[1], self.board("--run-stop", me="new-hq")[1]),
                         (fired, ""))
        self.slots(s={"grant": "old", "item": "p/001"})
        self.claim("s", "p/001", now=board.datetime.datetime.now())
        for args, me in (((), "old-hq"), ((), "s"), (("--run", "old"), "window"), (("--run", "old"), None)):
            with self.subTest(me=me):
                self.assertEqual(self.board("--run-stop", *args, me=me), (0, "", ""))
        self.assertEqual(self.board("--run-stop", me="new-hq")[1], fired)

    def test_an_older_runs_idle_slot_sees_shared_items_only_when_its_run_applies(self):
        self.item("001", status="active")
        fired = "no active item waiting on Claude\n"
        for projects in (("p",), ("p", "q")):
            for new_hours, idle in ((1, fired), (-1, "")):
                with self.subTest(projects=projects, new_hours=new_hours):
                    self.run_file("old", *projects, hours=2, owner="old-hq")
                    self.run_file("new", "p", hours=new_hours, owner="new-hq")
                    self.slots(s={"grant": "old", "item": "p/001"})
                    self.assertEqual(self.board("--run-stop", me="s"), (0, "", ""))
                    self.slots(s={"grant": "old"})
                    self.assertEqual(self.board("--run-stop", me="s"), (0, idle, ""))
        self.item("001", project="q", status="active")
        self.run_file("new", "p", hours=1, owner="new-hq")
        self.assertEqual(self.board("--run-stop", me="s"), (0, "", ""))

    def test_each_runs_slot_sees_its_own_runs_stop_condition(self):
        self.item("001", status="active")
        self.item("001", project="q", status="active")
        self.slots(sa={"grant": "a", "ending": True}, sb={"grant": "b"})
        for hours in self.ORDERS:
            self.run_file("a", "p", hours=hours["a"], owner="ha", events=["p/001 parked"] * 3)
            self.run_file("b", "q", hours=hours["b"], owner="hb", events=["q/001 failed"] * 3)
            for sid, fired in (("sa", "3 parked since the last advanced or closed\n"),
                               ("sb", "3 blocked or failed in a row\n")):
                with self.subTest(hours=hours, sid=sid):
                    self.assertEqual(self.board("--run-stop", me=sid), (0, fired, ""))

    def test_former_owner_sees_its_projects_new_runs_stop_condition(self):
        self.item("001", status="active")
        self.run_file("old", "p", hours=2, owner="hq", events=["p/001 parked"] * 3, ended=True)
        self.run_file("new", "p", hours=1, owner="new-hq", events=["p/001 failed"] * 3)
        self.assertEqual(self.board("--run-stop", me="hq"), (0, "3 blocked or failed in a row\n", ""))

    def test_ending_one_run_leaves_the_others_policy_and_next_start(self):
        self.item("001")
        self.item("001", project="q")
        for hours in self.ORDERS:
            for ended, project, kept, other in (("a", "p", "b", "q"), ("b", "q", "a", "p")):
                with self.subTest(hours=hours, ended=ended):
                    self.run_file("a", "p", hours=hours["a"], owner="ha")
                    self.run_file("b", "q", hours=hours["b"], owner="hb", waives="yes")
                    seen = lambda: (self.policy(other), self.board("--next-start", me=f"h{kept}"))
                    before = seen()
                    self.assertEqual(before, ((kept, "auto", kept == "b"), (0, f"{other}/001\n", "")))
                    subprocess.run([sys.executable, "-I", str(ROOT / "scripts/grant.py"), "end", "user", "--workspace",
                                    str(self.ws)], check=True, env={**os.environ, "CLAUDE_CODE_SESSION_ID": f"h{ended}"})
                    self.assertEqual(self.policy(project), (None, "manual", False))
                    self.assertEqual(seen(), before)

    def test_next_start_leaves_out_items_a_slot_or_place_has_and_the_run_goes_on(self):
        self.item("001")
        now = board.datetime.datetime.now(board.datetime.timezone.utc)

        def row(**extra):
            return {"rows": {"s": {"grant": "b", "item": "p/001", "replaced": False, **extra}}}

        def place(run, minutes):
            at = (now - board.datetime.timedelta(minutes=minutes)).isoformat()
            return {"rows": {}, "places": {"p/001": {"project": "p", "number": 1, "name": "p-1 · 001 discover",
                                                     "run": run, "at": at, "total": None}}}
        for hours in self.ORDERS:
            self.run_file("a", "p", hours=hours["a"], owner="ha")
            self.run_file("b", "q", hours=hours["b"], owner="hb")
            self.run_file("gone", "p", hours=3, ended=True)
            for case, record, offered in (
                    ("another run's row", row(), False), ("its own row", row(grant="a"), False),
                    ("an ended run's row", row(grant="gone"), False), ("a replaced row", row(replaced=True), True),
                    ("an itemless row", row(item=None), True), ("another run's place", place("b", 1), False),
                    ("its own place", place("a", 1), False), ("a place run out", place("b", 11), True),
                    ("an ended run's place", place("gone", 1), True), ("an unreadable record", None, True)):
                with self.subTest(case, hours=hours):
                    (self.ws / "slots.json").write_text(json.dumps({"runs": {}, **record}) if record else "{")
                    self.assertEqual(self.board("--next-start", me="ha"), (0, "p/001\n" * offered, ""))
                    self.assertEqual(self.board("--run-stop", me="ha"), (0, "", ""))
        (self.ws / "slots.json").write_text(json.dumps({"runs": {}, **row()}))
        self.item("002")
        self.assertEqual(self.board("--next-start", me="ha"), (0, "p/002\n", ""))

    def test_waiting_lists_every_active_run_newest_first(self):
        none = "Nothing is waiting on you.\n"
        self.run_file("gone", "p", ended=True)
        self.assertEqual(self.board("--waiting"), (0, none, ""))
        for first, second in ((2, 1), (1, 2), (13, 1), (1, 13), (14, 13)):
            with self.subTest(first=first, second=second):
                line, problem = {}, {}
                for stem, projects, hours in (("a", ("p", "r"), first), ("b", ("skunkworks",), second)):
                    start = self.run_file(stem, *projects, hours=hours)
                    lapsed = hours > 12
                    line[hours] = (f"Grant{' (lapsed: 12 h since the grant started)' * lapsed}: go on {stem} "
                                   f"(run {stem}: {', '.join(projects)}, since {start}, no owner)\n")
                    problem[hours] = (f"Problem: grants: {stem} has lapsed (12 h since the grant started); end it\n"
                                      * lapsed)
                newest = sorted(line)
                self.assertEqual(self.board("--waiting"), (0, none + "".join(line[h] for h in newest)
                                                           + "".join(problem[h] for h in newest), ""))

    def test_waiting_says_whose_each_run_is(self):
        now = board.datetime.datetime.now()
        for sid, minutes in (("mine", 5), ("other", 5), ("quiet", 120)):
            self.claim(sid, now=now, minutes_ago=minutes)
        for n, (stem, owner) in enumerate((("a", "mine (alpha)"), ("b", "other (beta)"), ("c", "other"),
                                           ("d", "quiet (gamma)"), ("e", "missing"), ("f", ""))):
            self.run_file(stem, stem, hours=n + 1, owner=owner)
        others = ["owner beta", "owner other", "owner gamma (not in charge)", "owner missing (not in charge)", "no owner"]
        for me, first in (("mine", "owner alpha (this session)"), (None, "owner alpha")):
            with self.subTest(me=me):
                shown = re.findall(r"^Grant: .*:\d\d, (.*)\)$", self.board("--waiting", me=me)[1], re.M)
                self.assertEqual(shown, [first, *others])
        self.assertIn("owner missing (this session))\n", self.board("--waiting", me="missing")[1])

    def test_waiting_takes_this_session_from_the_environment(self):
        self.run_file("a", "p", owner="mine")
        done = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/board.py"), "--workspace", str(self.ws),
                               "--waiting"], capture_output=True, text=True,
                              env={**os.environ, "CLAUDE_CODE_SESSION_ID": "mine"})
        self.assertIn(", owner mine (this session))\n", done.stdout)

    def test_unparsed_run_log_lines_of_every_active_run_warn(self):
        for stem, project, hours, ended in (("a", "p", 2, False), ("b", "q", 1, False), ("gone", "r", 3, True)):
            self.run_file(stem, project, hours=hours, events=[f"{project}/001 odd"], ended=ended)
        for mode in ((), ("--json",), ("--waiting",)):
            with self.subTest(mode=mode):
                self.assertEqual(re.findall(r"^warning: (\w+) run log line 1 not counted", self.board(*mode)[2], re.M),
                                 ["b", "a"])


class Leftovers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.ws = self.tmp / "workspace"
        patch_git_env(self, **GIT)
        self.item("001", "Open", branch="feat/open")
        self.item("002", "Tidy 2026-12-01", status="done")
        self.item("003", "Tidy 2026-12-02")

    def item(self, item_id, title, status="active", branch=None):
        folder = self.ws / f"projects/p/items/{item_id}-x"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(
            f'---\nid: "{item_id}"\ntitle: {title}\nkind: task\nstatus: {status}\nphase: deliver\nsize: S\n---\n')
        if branch:
            (folder / "deliver.md").write_text(f"## Plan\n- **Branch:** {branch}, from main @ abc1234\n")

    def repo(self, default="main"):
        origin, clone = self.tmp / "origin.git", self.tmp / "repo"
        git(self.tmp, "init", "-q", "--bare", "-b", default, str(origin))
        git(self.tmp, "clone", "-q", str(origin), str(clone))
        git(clone, "checkout", "-q", "-B", default)
        git(clone, "commit", "-q", "--allow-empty", "-m", "x")
        git(clone, "push", "-q", "origin", f"HEAD:{default}")
        git(clone, "remote", "set-head", "origin", "-a")
        for branch in ("feat/merged", "feat/open", "feat/held"):
            git(clone, "branch", branch)
        git(clone, "switch", "-q", "-c", "feat/ahead")
        git(clone, "commit", "-q", "--allow-empty", "-m", "y")
        git(clone, "worktree", "add", "-q", str(self.tmp / "held"), "feat/held")
        (self.ws / "projects/p/project.md").write_text(
            f"## Repos\n- `r`: {clone}, remote x, default branch `{default}`\n- Other repos: read-only clones in /x\n")
        return clone

    def test_none(self):
        (self.ws / "reviews/p/001").mkdir(parents=True)
        (self.ws / "reviews/2026-12-02-tidy").mkdir()
        (self.ws / "reviews/2026-12-03-other").mkdir()
        tree = self.ws / "worktrees/r/feat/open"
        tree.mkdir(parents=True)
        (tree / ".git").write_text("gitdir: x\n")
        (self.ws / "projects/p/project.md").write_text(f"## Repos\n- r: {self.tmp / 'missing'}, remote x\n")
        self.assertEqual(board.leftovers(self.ws), [])
        self.assertNotIn("Leftovers", board.render([], [], 0, []))

    def test_review_folders_of_open_and_unreadable_items_stay(self):
        self.item("004", "Bad")
        (self.ws / "projects/p/items/004-x/item.md").write_text("no frontmatter\n")
        for path in ("reviews/p/1", "reviews/p/004", "reviews/p/2", "reviews/q/001"):
            (self.ws / path).mkdir(parents=True)
        self.assertEqual(board.leftovers(self.ws), [("review folder", "reviews/p/2"), ("review folder", "reviews/q/001")])

    def test_each_kind(self):
        for path in ("reviews/p/004", "reviews/p/001", "reviews/2026-12-01-tidy", "reviews/2026-12-02-tidy-2"):
            (self.ws / path).mkdir(parents=True)
        for branch in ("feat/open", "feat/gone/deep"):
            (self.ws / f"worktrees/r/{branch}").mkdir(parents=True)
            (self.ws / f"worktrees/r/{branch}/.git").write_text("gitdir: x\n")
        self.repo("trunk")
        found = [("review folder", "reviews/2026-12-01-tidy"), ("review folder", "reviews/p/004"),
                 ("worktree", "worktrees/r/feat/gone/deep"), ("branch", "r:feat/merged")]
        self.assertEqual(board.leftovers(self.ws), found)
        self.assertEqual(board.render([], [], 0, [], leftovers=found).splitlines()[-1],
                         "Leftovers: review folder reviews/2026-12-01-tidy, review folder reviews/p/004, "
                         "worktree worktrees/r/feat/gone/deep, branch r:feat/merged")
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["board.py", "--workspace", str(self.ws), "--json"]), \
                contextlib.redirect_stdout(out):
            board.main()
        self.assertEqual(json.loads(out.getvalue())["leftovers"], [{"kind": k, "name": n} for k, n in found])

    def test_repos_come_from_the_first_exact_repos_heading(self):
        line = f"- r: {self.repo()}, remote x\n"
        found = [("branch", "r:feat/merged")]
        for text, expected in ((f"## Repos\n{line}## Repos\nnone yet\n", found), (f"## Repos\nnone yet\n## Repos\n{line}", []),
                               (f"## Repos \n{line}", []), (f"<!--\n## Repos\n{line}-->\n", found)):
            with self.subTest(text=text):
                (self.ws / "projects/p/project.md").write_text(text)
                self.assertEqual(board.leftovers(self.ws), expected)

    def test_default_main_without_origin_head_and_no_origin_skipped(self):
        clone = self.repo()
        git(clone, "remote", "set-head", "origin", "-d")
        self.assertEqual(board.leftovers(self.ws), [("branch", "r:feat/merged")])
        git(clone, "remote", "remove", "origin")
        self.assertEqual(board.leftovers(self.ws), [])


if __name__ == "__main__":
    unittest.main()
