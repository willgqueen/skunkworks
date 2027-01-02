import contextlib
import io
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_docs  # noqa: E402
import lint_skills  # noqa: E402

FIXTURES = ROOT / "tests/fixtures"
GOOD = (FIXTURES / "lint/.claude/skills/good/SKILL.md").read_text()


class CheckDocs(unittest.TestCase):
    root = FIXTURES / "docs"

    def test_broken_link_and_anchor(self):
        problems = check_docs.check_links([self.root / "docs/source.md"], self.root)
        self.assertEqual(sorted(p.split(" -> ")[1] for p in problems), ["nope.md", "target.md#nope"])

    def test_undocumented_skill_agent_template(self):
        problems = check_docs.check_coverage(self.root)
        self.assertEqual(len(problems), 3)
        for word in ("undocumented", "ghost", "orphan.md"):
            self.assertTrue(any(word in p for p in problems), word)

    def roster(self, row, rest=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / ".claude/agents").mkdir(parents=True)
            (root / "docs").mkdir()
            (root / ".claude/agents/a.md").write_text("---\nname: a\nmodel: opus\neffort: high\ntools: Read, Grep\n---\nx\n")
            (root / "docs/agents.md").write_text(f"| [a](../.claude/agents/a.md) | custom | {rest or f'Role. | {row} | b |'}\n"
                                                 "| Explore | built-in | R. | built-in default | read-only | c |\n")
            return check_docs.check_roster(root)

    def test_roster_matches(self):
        self.assertEqual(self.roster("opus · high | Grep, Read"), [])

    def test_roster_mismatch(self):
        for row, field in (("sonnet · high | Read, Grep", "model"), ("opus · low | Read, Grep", "effort"),
                           ("opus · high | Read, Grep, Bash", "tools")):
            problems = self.roster(row)
            self.assertEqual(len(problems), 1, row)
            self.assertIn(f"a {field}:", problems[0])

    def test_roster_row_too_few_cells(self):
        self.assertEqual(self.roster(None, "Role. |"), ["roster row for a in docs/agents.md has too few cells"])

    def test_main_reports_roster_and_call_problems(self):
        for check, problem in (("check_roster", "roster mismatch: a"), ("check_calls", "call missing from a's Calls row: b"),
                               ("check_index", "page not in README.md's Where next: docs/a.md")):
            with self.subTest(check=check):
                found = {"check_links": [], "check_coverage": [], "check_roster": [], "check_calls": [],
                         "check_index": [], check: [problem]}
                out = io.StringIO()
                with mock.patch.multiple(check_docs, **{k: mock.Mock(return_value=v) for k, v in found.items()}), \
                        contextlib.redirect_stdout(out):
                    self.assertEqual(check_docs.main(), 1)
                self.assertIn(f"{problem}\n", out.getvalue())

    def test_real_roster_matches(self):
        self.assertEqual(check_docs.check_roster(), [])

    def calls(self, body, row=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            skills = {"a": f"---\nname: a\ndescription: with **b**\n---\n{body}\n", "b": "Run the **a** skill.\n", "c": "x\n"}
            for name, text in skills.items():
                (root / f".claude/skills/{name}").mkdir(parents=True)
                (root / f".claude/skills/{name}/SKILL.md").write_text(text)
            (root / "docs").mkdir()
            cells = "| | |\n|---|---|\n" + (f"| **Calls** | {row} |\n" if row is not None else "")
            (root / "docs/skills.md").write_text(f"# Skills\n\n## a\n\n{cells}\n## b\n\n| **Calls** | a |\n")
            return check_docs.check_calls(root)

    def test_calls_match(self):
        self.assertEqual(self.calls("Run the **b** skill, then go through **c**.", "b, c"), [])
        self.assertEqual(self.calls("Create it with **b**.", "b"), [])

    def test_calls_bold_list_after_through(self):
        self.assertEqual(self.calls("Pass it through **x**, **y**, **b** or **c**.", "b, c"), [])
        self.assertEqual(self.calls("Pass it through **x**, **b**, **y** or **c**.", "b"), ["call missing from a's Calls row: c"])
        self.assertEqual(self.calls("Pass it through **b** and **c**.", "b"), ["call missing from a's Calls row: c"])

    def test_calls_missing_row(self):
        self.assertEqual(self.calls("Run the **b** skill."), ["no Calls row in docs/skills.md for a, which calls b"])

    def test_calls_omitted(self):
        self.assertEqual(self.calls("Run the **b** skill with **c**.", "b"), ["call missing from a's Calls row: c"])

    def test_calls_extra_name(self):
        self.assertEqual(self.calls("Run the **b** skill.", "b, c"), ["a's Calls row names a skill its body doesn't call: c"])

    def test_calls_ignore_slash_names_bold_words_and_self(self):
        body = "Run `/b`, then set `phase` to **c**; **b** for L items. Re-run the **a** skill. The **c** skill decides."
        self.assertEqual(self.calls(body), [])

    def test_real_calls_match(self):
        self.assertEqual(check_docs.check_calls(), [])

    def roster_of(self, agent):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / ".claude/agents").mkdir(parents=True)
            (root / "docs").mkdir()
            (root / ".claude/agents/a.md").write_text(agent)
            (root / "docs/agents.md").write_text("| [a](../.claude/agents/a.md) | custom | Role. | opus · high | Read, Grep | b |\n")
            return [p.split(", frontmatter ")[1] for p in check_docs.check_roster(root)]

    def test_roster_frontmatter_closes_at_any_dashes(self):
        for close in ("---\n", "---", "--- x\n", "---x"):
            with self.subTest(close=close):
                self.assertEqual(self.roster_of(f"---\nmodel: opus\neffort: high\ntools: Read, Grep\n{close}"), [])

    def test_roster_values_are_raw_and_an_empty_one_takes_the_next_line(self):
        self.assertEqual(self.roster_of('---\nmodel: "opus"\neffort: high # c\ntools: Read, Grep\n---\n'),
                         ["'\"opus\"'", "'high # c'"])
        self.assertEqual(self.roster_of("---\nmodel:\neffort: high\ntools: Read, Grep\n---\n"), ["'effort: high'", "''"])

    def test_roster_keys_are_unindented_words(self):
        self.assertEqual(self.roster_of("---\nmodel: opus\neffort: high\n  model: x\nother-model: y\ntools : Read, Grep\n---\n"),
                         ["''"])

    def calls_of(self, skill, doc):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name, text in {"a": skill, "b": "x\n"}.items():
                (root / f".claude/skills/{name}").mkdir(parents=True)
                (root / f".claude/skills/{name}/SKILL.md").write_text(text)
            (root / "docs").mkdir()
            (root / "docs/skills.md").write_text(doc)
            return check_docs.check_calls(root)

    def test_calls_skip_only_frontmatter_closed_by_a_full_line(self):
        found = ["no Calls row in docs/skills.md for a, which calls b"]
        for close, problems in (("---\n", []), ("---", found), ("--- x\n", found)):
            with self.subTest(close=close):
                self.assertEqual(self.calls_of(f"---\ndescription: with **b**\n{close}", ""), problems)

    def test_calls_row_read_from_the_last_exact_heading(self):
        row, none = "| **Calls** | b |\n", "| **Calls** | |\n"
        for doc, problems in ((f"## a\n{none}## a\n{row}", []),
                              (f"## a\n{row}## a\n{none}", ["call missing from a's Calls row: b"]),
                              (f"## a\n{row}## a \n{none}", []),
                              (f"## a\n{none}<!--\n## a\n{row}-->\n", [])):
            with self.subTest(doc=doc):
                self.assertEqual(self.calls_of("Run the **b** skill.\n", doc), problems)

    INDEX = ("- **Reference**\n  - [a](docs/a.md)\n  - [architecture](docs/architecture/)\n"
             "- **Rules:** why\n  - [contributing](docs/contributing.md)\n")

    def index(self, listing=INDEX, folder="- [b](b.md): x\n"):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "docs/architecture").mkdir(parents=True)
            (root / "README.md").write_text(f"# r\n\n## Where next\n\n{listing}\n## License\n")
            (root / "docs/contributing.md").write_text(
                "## Adding or changing a doc\n\n| Kind | Holds |\n|---|---|\n| Reference | x |\n| Rules | y |\n")
            (root / "docs/a.md").write_text("x\n")
            (root / "docs/architecture/README.md").write_text(folder)
            (root / "docs/architecture/b.md").write_text("x\n")
            return check_docs.check_index(root)

    def test_index_passes(self):
        self.assertEqual(self.index(), [])
        self.assertEqual(self.index(self.INDEX.replace("docs/architecture/", "docs/architecture/README.md")), [])

    def test_index_page_missing(self):
        self.assertEqual(self.index(self.INDEX.replace("  - [a](docs/a.md)\n", "")),
                         ["page not in README.md's Where next: docs/a.md"])

    def test_index_page_under_two_kinds(self):
        self.assertEqual(self.index(self.INDEX + "  - [a](docs/a.md)\n"),
                         ["page listed more than once in README.md's Where next: docs/a.md (Reference, Rules)"])

    def test_index_undefined_kind(self):
        self.assertEqual(self.index(self.INDEX.replace("**Rules:**", "**Lore:**")),
                         ["page under a kind docs/contributing.md doesn't define: docs/contributing.md (Lore)"])

    def test_index_architecture_page_missing_from_its_readme(self):
        self.assertEqual(self.index(folder="See [b](b.md).\n"),
                         ["page not in docs/architecture/README.md: docs/architecture/b.md"])

    def test_index_architecture_page_also_listed_directly(self):
        twice = "page listed more than once in README.md's Where next: docs/architecture/b.md"
        listing = self.INDEX + "  - [b](docs/architecture/b.md)\n"
        self.assertEqual(self.index(listing), [f"{twice} (Reference, Rules)"])
        self.assertEqual(self.index(listing.replace("**Rules:**", "**Lore:**")), [
            f"{twice} (Reference, Lore)",
            "page under a kind docs/contributing.md doesn't define: docs/architecture/b.md (Lore)",
            "page under a kind docs/contributing.md doesn't define: docs/contributing.md (Lore)"])

    def test_index_architecture_folder_under_undefined_kind_reported_once(self):
        folder = "  - [architecture](docs/architecture/)\n"
        listing = self.INDEX.replace(folder, "") + "- **Lore**\n" + folder
        undefined = "page under a kind docs/contributing.md doesn't define: docs/architecture/README.md (Lore)"
        self.assertEqual(self.index(listing), [undefined])
        self.assertEqual(self.index(listing + "- **Rules**\n  - [b](docs/architecture/b.md)\n"), [
            undefined,
            "page listed more than once in README.md's Where next: docs/architecture/b.md (Lore, Rules)"])

    def test_index_link_in_another_entrys_text_is_not_a_listing(self):
        self.assertEqual(self.index(self.INDEX.replace("(docs/a.md)", "(docs/a.md): see [c](docs/contributing.md)")), [])

    def test_index_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            no_section = ["no ## Where next section in README.md"]
            self.assertEqual(check_docs.check_index(root), no_section)
            (root / "README.md").write_text("# r\n")
            self.assertEqual(check_docs.check_index(root), no_section)
            (root / "README.md").write_text("## Where next\n")
            self.assertEqual(check_docs.check_index(root),
                             ["no table of kinds under ## Adding or changing a doc in docs/contributing.md"])

    def test_real_index_matches(self):
        self.assertEqual(check_docs.check_index(), [])

    def test_fixtures_excluded_from_repo_scan(self):
        self.assertFalse(any("tests/fixtures" in str(f) for f in check_docs.tracked_markdown()))


class LintSkills(unittest.TestCase):
    root = FIXTURES / "lint"

    def setUp(self):
        self.problems = lint_skills.lint(self.root)

    def found(self, text):
        return any(text in p for p in self.problems)

    def test_good_skill_passes(self):
        self.assertFalse(self.found("good:"))

    def test_missing_or_empty_frontmatter(self):
        self.assertTrue(self.found("nofront: frontmatter"))
        self.assertTrue(self.found("agent agent: frontmatter"))

    def test_agent_needs_tools(self):
        self.assertTrue(self.found("agent notools: frontmatter"))

    def test_model_name_any_case(self):
        self.assertTrue(self.found("model: names a model (Opus)"))

    def test_repo_fanout_agents_follow_the_contract(self):
        for name in lint_skills.FANOUT:
            self.assertEqual(lint_skills.contract(ROOT / f".claude/agents/{name}.md"), [], name)

    def test_fanout_agent_with_outline_and_envelope_passes(self):
        self.assertFalse(self.found("agent verifier:"))

    def test_fanout_agent_needs_you_receive(self):
        self.assertIn("agent reviewer: no ## You receive section", self.problems)

    def test_you_receive_names_every_outline_part(self):
        self.assertEqual([p for p in self.problems if "You receive doesn't" in p],
                         ["agent researcher: ## You receive doesn't name Boundaries"])

    def test_report_names_every_envelope_field(self):
        self.assertEqual([p for p in self.problems if "envelope's" in p],
                         ["agent researcher: ## Report doesn't name the envelope's open"])

    def test_fanout_agent_needs_report(self):
        text = (self.root / ".claude/agents/verifier.md").read_text().replace("## Report", "## Output")
        self.assertIn("agent verifier: no ## Report section", self.lint_with(**{".claude__agents__verifier.md": text}))

    def test_contract_only_on_fanout_agents(self):
        self.assertFalse(self.found("agent agent: no"))
        self.assertFalse(self.found("agent notools: no"))

    def test_skill_needs_scenario(self):
        self.assertTrue(self.found("model: no scenario"))

    def test_log_lines_must_fully_match(self):
        self.assertTrue(self.found("define drafted extra junk"))
        self.assertTrue(self.found("bogus drafted"))

    def test_planning_phase_placeholder(self):
        self.assertTrue(self.found("badlog: log line not in the vocabulary: deliver drafted"))
        self.assertFalse(self.found("discover drafted"))

    def test_shared_steps_log_lines(self):
        self.assertTrue(self.found("process.md#phase-skill-steps: log line not in the vocabulary: <phase> written"))
        self.assertFalse(self.found("<phase> drafted"))
        self.assertFalse(self.found("outside the section"))

    def test_shared_steps_section_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "lint"
            shutil.copytree(self.root, root)
            (root / "docs/process.md").write_text("# Process\n\n## Other\n\nLog `bogus written`.\n")
            problems = lint_skills.lint(root)
        self.assertIn("process.md: no ## Phase skill steps section", problems)
        self.assertFalse(any("bogus written" in p for p in problems))

    def lint_with(self, check=lint_skills.lint, **files):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "lint"
            shutil.copytree(self.root, root)
            for name, text in files.items():
                (root / name.replace("__", "/")).write_text(text)
            return check(root)

    def test_fixture_within_budgets(self):
        self.assertFalse(self.found("budget"))
        self.assertFalse(self.found("over"))

    def test_over_budget_is_a_problem(self):
        skill, criteria = ".claude__skills__good__SKILL.md", (self.root / "docs/criteria.md").read_text()
        for name, text, problem in (
                (skill, GOOD + "x\n" * 5, ".claude/skills/good/SKILL.md: over 8 lines"),
                (skill, GOOD.replace("description: d", "description: " + "d" * 21),
                 ".claude/skills/good/SKILL.md description: over 20 characters"),
                ("CLAUDE.md", "x\n" * 4, "CLAUDE.md: over 3 lines"),
                ("docs__criteria.md", criteria + "x" * 500, "docs/criteria.md: over 500 characters")):
            with self.subTest(problem=problem):
                self.assertIn(problem, self.lint_with(**{name: text}))

    def test_frontmatter_closing_line_must_end_with_a_newline(self):
        problem = "good: frontmatter needs name, description, argument-hint"
        fields = "---\nname: good\ndescription: d\nargument-hint: a\n"
        for close, missing in (("---\n", False), ("---", True), ("--- x\n", True)):
            with self.subTest(close=close):
                self.assertEqual(problem in self.lint_with(**{".claude__skills__good__SKILL.md": fields + close}), missing)

    def test_description_measured_with_quotes_and_comment(self):
        for value, over in (('"d" # ' + "c" * 14, False), ('"d" # ' + "c" * 15, True)):
            with self.subTest(value=value):
                problems = self.lint_with(**{".claude__skills__good__SKILL.md": GOOD.replace("description: d", f"description: {value}")})
                self.assertEqual(".claude/skills/good/SKILL.md description: over 20 characters" in problems, over)

    def test_empty_frontmatter_value_counts_as_missing_and_never_replaces_one(self):
        problem = "good: frontmatter needs name, description, argument-hint"
        for value, missing in (("description:", True), ("description: d\ndescription: ", False)):
            with self.subTest(value=value):
                problems = self.lint_with(**{".claude__skills__good__SKILL.md": GOOD.replace("description: d", value)})
                self.assertEqual(problem in problems, missing)

    def test_contract_reads_the_first_exact_heading(self):
        text = (self.root / ".claude/agents/verifier.md").read_text()
        for changed, problems in ((text + "\n## Report\nnothing\n", []),
                                  (text.replace("## Report\n", "## Report \n"), ["agent verifier: no ## Report section"]),
                                  (text.replace("## Report\n", "<!--\n## Report\n") + "\n-->\n", [])):
            with self.subTest(changed=changed):
                found = self.lint_with(**{".claude__agents__verifier.md": changed})
                self.assertEqual([p for p in found if p.startswith("agent verifier:")], problems)

    def test_shared_steps_read_from_the_first_exact_heading(self):
        step = lambda n: f"\nLog `bogus {n}`.\n"
        problem = "process.md#phase-skill-steps: log line not in the vocabulary: bogus "
        for text, problems in ((f"# P\n## Phase skill steps{step(1)}## Phase skill steps{step(2)}", [problem + "1"]),
                               (f"# P\n<!--\n## Phase skill steps{step(1)}-->\n", [problem + "1"]),
                               (f"# P\n## Phase skill steps {step(1)}", ["process.md: no ## Phase skill steps section"])):
            with self.subTest(text=text):
                found = self.lint_with(**{"docs__process.md": text})
                self.assertEqual([p for p in found if p.startswith("process.md")], problems)

    def test_unreadable_budget(self):
        problems = self.lint_with(**{"docs__criteria.md": "- **Size budgets:** none.\n"})
        for name in lint_skills.BUDGETS:
            self.assertIn(f"docs/criteria.md#context: can't read the {name} budget", problems)

    def test_budget_numbers_come_from_criteria(self):
        text = (self.root / "docs/criteria.md").read_text().replace("**3 lines**", "**30 lines**")
        problems = self.lint_with(**{"docs__criteria.md": text, "CLAUDE.md": "x\n" * 4})
        self.assertFalse(any(p.startswith("CLAUDE.md") for p in problems))

    def test_budget_with_thousands_separator(self):
        text = (self.root / "docs/criteria.md").read_text().replace("**500 characters**", "**1,500 characters**")
        self.assertFalse(any("criteria.md: over" in p for p in self.lint_with(**{"docs__criteria.md": text + "x" * 600})))

    def criteria_padded_to(self, chars):
        text = (self.root / "docs/criteria.md").read_text()
        return {"docs__criteria.md": text + "x" * (chars - len(text))}

    def test_fixture_below_warning_level(self):
        self.assertEqual(lint_skills.warnings(self.root), [])
        self.assertEqual(self.lint_with(lint_skills.warnings, **self.criteria_padded_to(449)), [])

    def test_warning_at_level(self):
        files = {**self.criteria_padded_to(450), "CLAUDE.md": "x\n" * 3, ".claude__skills__good__SKILL.md": GOOD + "x\n" * 2}
        self.assertEqual(self.lint_with(lint_skills.warnings, **files), [
            "warning: CLAUDE.md: 3/3 lines",
            "warning: docs/criteria.md: 450/500 characters",
            "warning: .claude/skills/good/SKILL.md: 8/8 lines",
        ])
        self.assertFalse(any("over" in p for p in self.lint_with(**files)))

    def test_over_cap_is_a_problem_not_a_warning(self):
        files = self.criteria_padded_to(501)
        self.assertEqual(self.lint_with(lint_skills.warnings, **files), [])
        self.assertIn("docs/criteria.md: over 500 characters", self.lint_with(**files))

    def test_unreadable_warning_level(self):
        text = (self.root / "docs/criteria.md").read_text().replace("**90%**", "ninety percent")
        self.assertIn("docs/criteria.md#context: can't read the warning level", self.lint_with(**{"docs__criteria.md": text}))
        self.assertEqual(self.lint_with(lint_skills.warnings, **{"docs__criteria.md": text, "CLAUDE.md": "x\n" * 3}), [])

    def test_warning_level_comes_from_criteria(self):
        text = (self.root / "docs/criteria.md").read_text().replace("**90%**", "**60%**")
        self.assertIn("warning: CLAUDE.md: 2/3 lines", self.lint_with(lint_skills.warnings, **{"docs__criteria.md": text, "CLAUDE.md": "x\n" * 2}))

    def test_main_prints_warnings_and_passes(self):
        def run(root):
            for path in [*(root / ".claude/skills").iterdir(), root / ".claude/agents"]:
                if path.name != "good":
                    shutil.rmtree(path)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                return lint_skills.main(root), out.getvalue()
        self.assertEqual(self.lint_with(run, **{"CLAUDE.md": "x\n" * 3, "docs__process.md": "# Process\n\n## Phase skill steps\n"}), (0, "warning: CLAUDE.md: 3/3 lines\nlint: 0 problems\n"))


if __name__ == "__main__":
    unittest.main()
