import contextlib
import datetime
import io
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import agent_log  # noqa: E402
import records  # noqa: E402

REGISTRY = ROOT / "docs/workspace.md"
FIXTURE = ROOT / "tests/fixtures/agent-log/records.jsonl"
NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
SCOPE = "greet/001"


def envelope(status="completed", summary="done", **fields):
    env = {"status": status, "summary": summary, "artifacts": ["src/greet.py"], "coverage": "1/1", "open": [],
           **fields}
    return "```json\n" + json.dumps(env) + "\n```\n"


class Kinds(unittest.TestCase):
    def test_brief_with_empty_attrs_rejected(self):
        with tempfile.TemporaryDirectory() as ws, self.assertRaisesRegex(ValueError,
                                                                         "brief: required field empty: attrs"):
            records.append(ws, scope=SCOPE, kind="brief", text="verify", attrs={}, registry=REGISTRY, now=NOW)

    def test_fixture_lints_clean_with_a_brief_and_report_per_status(self):
        self.assertEqual(records.lint(REGISTRY, [FIXTURE]), [])
        recs = [json.loads(line) for line in FIXTURE.read_text().splitlines()]
        runs = {r["attrs"]["run"] for r in recs if r["kind"] == "brief"}
        reports = {r["attrs"]["status"]: r["attrs"]["run"] for r in recs if r["kind"] == "report"}
        self.assertEqual(set(reports), {"completed", "failed", "input-required"})
        self.assertTrue(set(reports.values()) <= runs)


class Log(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)

    def brief(self, run="verifier-1", agent="verifier", round="wave-1", **kw):
        return agent_log.brief(self.ws, scope=kw.pop("scope", SCOPE), run=run, agent=agent, phase="deliver",
                               round=round, text="Verify AC1", registry=REGISTRY, now=NOW, **kw)

    def report(self, text, run="verifier-1", retry=False):
        return agent_log.report(self.ws, scope=SCOPE, run=run, text=text, retry=retry, registry=REGISTRY, now=NOW)

    def log(self):
        return records.read(self.ws, SCOPE, registry=REGISTRY, now=NOW)

    def latest(self):
        return self.log()[-1]

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = agent_log.main([*args, "--workspace", str(self.ws), "--registry", str(REGISTRY)])
        return code, out.getvalue().strip()

    def report_file(self, text):
        path = self.ws / "report.md"
        path.write_text(text)
        return ["report", "--scope", SCOPE, "--run", "verifier-1", "--file", str(path)]


class Brief(Log):
    def test_records_run_agent_phase_and_round(self):
        self.brief()
        rec = self.latest()
        self.assertEqual((rec["kind"], rec["scope"], rec["text"]), ("brief", SCOPE, "Verify AC1"))
        self.assertEqual(rec["attrs"], {"run": "verifier-1", "agent": "verifier", "phase": "deliver",
                                        "round": "wave-1"})

    def test_bad_scope_or_run_refused(self):
        for kw in ({"scope": "greet"}, {"run": "reviewer-1"}, {"run": "verifier"}, {"round": ""}):
            with self.subTest(**kw), self.assertRaisesRegex(ValueError, "^bad "):
                self.brief(**kw)
        self.assertEqual(self.log(), [])

    def test_cli_bad_run_exits_2(self):
        code, _ = self.cli("brief", "--scope", SCOPE, "--run", "x-1", "--agent", "verifier", "--phase", "deliver",
                           "--round", "wave-1", "--text", "Verify")
        self.assertEqual(code, 2)


class Report(Log):
    def test_verifier_report_records_status_and_results(self):
        self.brief()
        body = "AC1: verified: greets by name (tests: test_greets)\n- AC2: failed: empty name prints nothing\n" \
               "AC3: pending: needs `make e2e`\n"
        self.assertEqual(self.report(envelope(summary="2 of 3 checked") + body), ("completed", None))
        rec = self.latest()
        self.assertEqual((rec["kind"], rec["text"]), ("report", "2 of 3 checked"))
        self.assertEqual(rec["attrs"], {
            "run": "verifier-1", "agent": "verifier", "phase": "deliver", "round": "wave-1", "status": "completed",
            "artifacts": ["src/greet.py"], "coverage": "1/1", "open": [],
            "results": [{"ac": "AC1", "result": "verified", "detail": "greets by name (tests: test_greets)"},
                        {"ac": "AC2", "result": "failed", "detail": "empty name prints nothing"},
                        {"ac": "AC3", "result": "pending", "detail": "needs `make e2e`"}]})

    def test_reviewer_findings_parsed(self):
        self.brief("reviewer-1", "reviewer", "2026-12-20")
        body = "- Blocking · src/greet.py:12 · crashes on None · greet(None) raises\n" \
               "- Nit · `src/greet.py:3-4` · misleading name\n\nCOVERAGE\n- src/greet.py: correctness read\n"
        self.assertEqual(self.report(envelope() + body, "reviewer-1"), ("completed", None))
        attrs = self.latest()["attrs"]
        self.assertEqual(attrs["findings"], [
            {"severity": "Blocking", "location": "src/greet.py:12", "issue": "crashes on None",
             "scenario": "greet(None) raises"},
            {"severity": "Nit", "location": "src/greet.py:3-4", "issue": "misleading name", "scenario": ""}])
        self.assertEqual(attrs["verdicts"], [])

    def test_refute_verdicts_parsed(self):
        self.brief("reviewer-2", "reviewer", "2026-12-20")
        body = "KEEP C1: line 12 dereferences None\n- DROP C2: the name is documented\n"
        self.report(envelope() + body, "reviewer-2")
        attrs = self.latest()["attrs"]
        self.assertEqual(attrs["verdicts"], [{"id": "C1", "verdict": "KEEP", "why": "line 12 dereferences None"},
                                             {"id": "C2", "verdict": "DROP", "why": "the name is documented"}])
        self.assertEqual(attrs["findings"], [])

    def test_researcher_records_envelope_only(self):
        self.brief("researcher-1", "researcher")
        self.report(envelope("input-required", open=["Which parser?"]) + "**Answer:** argparse\n", "researcher-1")
        attrs = self.latest()["attrs"]
        self.assertEqual((attrs["status"], attrs["open"]), ("input-required", ["Which parser?"]))
        self.assertFalse({"results", "findings", "verdicts"} & set(attrs))

    def test_unfinished_verifier_needs_no_ac_lines(self):
        self.brief()
        self.assertEqual(self.report(envelope("input-required", open=["Which command runs e2e?"])),
                         ("input-required", None))

    def test_latest_brief_names_the_round(self):
        self.brief()
        self.brief(round="wave-2")
        self.report(envelope() + "AC1: verified: ok\n")
        self.assertEqual(self.latest()["attrs"]["round"], "wave-2")

    def test_bad_report_raises_its_reason_and_records_nothing(self):
        env = "```json\n" + json.dumps({"status": "completed", "summary": "s", "artifacts": [], "coverage": "",
                                        "open": []}) + "\n```\n"
        cases = {
            "": "no envelope",
            "AC1: verified: ok\n": "no envelope",
            "```json\n{}\n": "envelope: no closing",
            "```json\n{status: 1}\n```\n": "envelope: not JSON",
            "```json\n[]\n```\n": "envelope: must be a JSON object",
            envelope(extra=1): "envelope: fields must be exactly",
            envelope("done"): "envelope: status must be",
            envelope(summary=" "): "envelope: summary must be",
            envelope(artifacts="a.py"): "envelope: artifacts must be",
            envelope(coverage=None): "envelope: coverage must be",
            envelope(open=[1]): "envelope: open must be",
            env: "body: no `AC<n>",
            env + "AC1 verified ok\n": "body line 1: not `AC<n>",
            env + "AC1: verified: ok\nAC1: failed: no\n": "body line 2: AC1 listed twice",
        }
        self.brief()
        for text, reason in cases.items():
            with self.subTest(text=text), self.assertRaisesRegex(agent_log.BadReport, "^" + reason):
                self.report(text)
        self.brief("reviewer-1", "reviewer")
        for body, reason in {
            "- Blocking · src/greet.py:12 · crashes\n": "body line 1: not `- <severity>",
            "- Nit · src/greet.py · vague\n": "body line 1: not `- <severity>",
            "- **Blocking**, src/greet.py:12, crashes\n": "body line 1: not `- <severity>",
            "KEEP 1: holds\n": "body line 1: not `KEEP|DROP",
            "KEEP C1: holds\nDROP C1: no\n": "body line 2: C1 judged twice",
        }.items():
            with self.subTest(body=body), self.assertRaisesRegex(agent_log.BadReport, "^" + reason):
                self.report(env + body, "reviewer-1")
        self.assertEqual([r["kind"] for r in self.log()], ["brief", "brief"])

    def test_retry_records_bad_report_as_failed_with_reason(self):
        self.brief()
        reason = "no envelope: the report doesn't open with a ```json block"
        self.assertEqual(self.report("AC1: verified: ok\n", retry=True), ("failed", reason))
        rec = self.latest()
        self.assertEqual(rec["text"], f"failed: {reason}")
        self.assertEqual({k: rec["attrs"][k] for k in ("run", "status", "reason")},
                         {"run": "verifier-1", "status": "failed", "reason": reason})

    def test_report_without_brief_refused(self):
        with self.assertRaisesRegex(ValueError, "no brief for run 'verifier-1'"):
            self.report(envelope() + "AC1: verified: ok\n")

    def test_cli_exit_codes_and_output(self):
        self.assertEqual(self.cli(*self.report_file(envelope() + "AC1: verified: ok\n"))[0], 1)
        self.brief()
        self.assertEqual(self.cli(*self.report_file("prose\n")),
                         (3, "no envelope: the report doesn't open with a ```json block"))
        self.assertEqual(len(self.log()), 1)
        self.assertEqual(self.cli(*self.report_file("prose\n"), "--retry"),
                         (0, "verifier-1 failed: no envelope: the report doesn't open with a ```json block"))
        self.assertEqual(self.cli(*self.report_file(envelope() + "AC1: verified: ok\n")), (0, "verifier-1 completed"))
        self.assertEqual([r["attrs"]["status"] for r in self.log() if r["kind"] == "report"], ["failed", "completed"])


class OpenRuns(Log):
    def setUp(self):
        super().setUp()
        self.stall = agent_log.stall_threshold()
        self.old, self.fresh = NOW - self.stall - datetime.timedelta(minutes=1), NOW - self.stall / 2

    def at(self, now, run, agent="verifier", phase="deliver"):
        agent_log.brief(self.ws, scope=SCOPE, run=run, agent=agent, phase=phase, round="wave-1", text="Verify",
                        registry=REGISTRY, now=now)

    def answer(self, now, run, text):
        agent_log.report(self.ws, scope=SCOPE, run=run, text=text, retry=True, registry=REGISTRY, now=now)

    def open(self):
        return agent_log.open_runs(self.ws, scope=SCOPE, phase="deliver", registry=REGISTRY, now=NOW)

    def close(self, **kw):
        return agent_log.close(self.ws, scope=SCOPE, registry=REGISTRY, now=NOW, **kw)

    def test_lists_unfinished_runs_of_the_phase(self):
        for run, agent in (("verifier-1", "verifier"), ("verifier-2", "verifier"), ("researcher-1", "researcher"),
                           ("researcher-2", "researcher"), ("verifier-3", "verifier"), ("verifier-5", "verifier")):
            self.at(self.old, run, agent)
        self.at(self.old, "verifier-6", phase="develop")
        self.answer(self.old, "verifier-1", envelope() + "AC1: verified: ok\n")
        self.answer(self.old, "verifier-2", "prose\n")
        for run in ("researcher-1", "researcher-2"):
            self.answer(self.old, run, envelope("input-required", open=["Which parser?"]))
        agent_log.close(self.ws, scope=SCOPE, run="verifier-5", registry=REGISTRY, now=self.old)
        self.at(self.fresh, "researcher-2", "researcher")
        self.at(self.fresh, "verifier-4")
        self.assertEqual(self.open(), [("researcher-1", "input-required"), ("researcher-2", "open"),
                                       ("verifier-3", "stalled"), ("verifier-4", "open")])

    def test_close_all_open_leaves_nothing_listed(self):
        self.at(self.old, "verifier-1")
        self.at(self.old, "researcher-1", "researcher")
        self.answer(self.old, "researcher-1", envelope("input-required", open=["Which parser?"]))
        self.at(self.old, "verifier-2", phase="develop")
        self.assertEqual(self.close(phase="deliver"), ["verifier-1", "researcher-1"])
        self.assertEqual(self.open(), [])
        self.assertEqual(agent_log.open_runs(self.ws, scope=SCOPE, phase="develop", registry=REGISTRY, now=NOW),
                         [("verifier-2", "stalled")])
        self.assertEqual(self.close(phase="deliver"), [])

    def test_close_records_failed_abandoned_with_the_runs_attrs(self):
        self.at(self.old, "verifier-1", phase="develop")
        self.at(self.old, "verifier-1")
        self.assertEqual(self.close(run="verifier-1", phase="develop"), ["verifier-1"])
        rec = self.latest()
        self.assertEqual((rec["kind"], rec["text"]), ("report", "failed: abandoned"))
        self.assertEqual(rec["attrs"], {"run": "verifier-1", "agent": "verifier", "phase": "develop",
                                        "round": "wave-1", "status": "failed", "artifacts": [], "coverage": "",
                                        "open": [], "reason": "abandoned"})
        self.assertEqual(self.open(), [("verifier-1", "stalled")])

    def test_close_refuses_a_closed_or_unknown_run(self):
        self.at(self.old, "verifier-1")
        self.answer(self.old, "verifier-1", envelope() + "AC1: verified: ok\n")
        with self.assertRaisesRegex(ValueError, "run 'verifier-1' in greet/001 isn't open"):
            self.close(run="verifier-1")
        with self.assertRaisesRegex(ValueError, "no brief for run 'verifier-2'"):
            self.close(run="verifier-2")
        self.assertEqual(len(self.log()), 2)

    def test_unreadable_threshold_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            criteria = pathlib.Path(tmp) / "criteria.md"
            for text in (None, "- **Stalled agent run:** no report soon"):
                if text:
                    criteria.write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "can't read the stall threshold"):
                    agent_log.open_runs(self.ws, scope=SCOPE, phase="deliver", registry=REGISTRY, now=NOW,
                                        criteria=criteria)

    def test_cli_open_and_close(self):
        self.at(self.old, "verifier-1")
        self.at(self.fresh, "verifier-2")
        now = NOW.isoformat()
        self.assertEqual(self.cli("open", "--scope", SCOPE, "--phase", "deliver", "--now", now),
                         (0, "verifier-1 stalled\nverifier-2 open"))
        self.assertEqual(self.cli("close", "--scope", SCOPE, "--run", "verifier-1", "--abandoned"),
                         (0, "verifier-1 failed: abandoned"))
        self.assertEqual(self.cli("close", "--scope", SCOPE, "--run", "verifier-1", "--abandoned")[0], 1)
        self.assertEqual(self.cli("close", "--scope", SCOPE, "--phase", "deliver", "--all-open", "--abandoned"),
                         (0, "verifier-2 failed: abandoned"))
        self.assertEqual(self.cli("open", "--scope", SCOPE, "--phase", "deliver", "--now", now), (0, ""))

    def test_cli_bad_arguments_exit_2(self):
        for args in (["open", "--scope", SCOPE, "--phase", "deliver", "--now", "noon"],
                     ["close", "--scope", SCOPE, "--run", "verifier-1"],
                     ["close", "--scope", SCOPE, "--all-open", "--abandoned"],
                     ["close", "--scope", SCOPE, "--run", "verifier-1", "--all-open", "--phase", "deliver",
                      "--abandoned"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as exit:
                self.cli(*args)
            self.assertEqual(exit.exception.code, 2)
        self.assertEqual(self.cli("open", "--scope", "greet", "--phase", "deliver")[0], 2)


if __name__ == "__main__":
    unittest.main()
