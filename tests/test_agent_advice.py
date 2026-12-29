import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude/hooks/agent_advice.py"
spec = importlib.util.spec_from_file_location("agent_advice", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

TREE = "workspace/worktrees/repo/feat/x"


def item(ws, folder, size, risk=None, status="active", tree=None):
    path = ws / "projects/p/items" / folder
    path.mkdir(parents=True)
    risk_line = f"risk: {risk}\n" if risk is not None else ""
    (path / "item.md").write_text(f"---\nid: \"{folder[:3]}\"\ntitle: T\nkind: feature\nstatus: {status}\n"
                                  f"phase: deliver\nsize: {size}\n{risk_line}---\n\n## Log\n")
    if tree:
        (path / "deliver.md").write_text(f"# Deliver\n\n## Plan\n- **Worktree:** {tree}\n\n## Tasks\n")


class AgentAdvice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws, self.home = pathlib.Path(tmp.name, "workspace"), pathlib.Path(tmp.name, "home")
        item(self.ws, "001-big", "L", "none", tree=TREE)
        item(self.ws, "002-small", "S", tree="workspace/worktrees/repo/fix/s")
        item(self.ws, "003-risky", "M", "[hooks]")
        item(self.ws, "004-plain", "M", "none", tree="workspace/worktrees/repo/feat/x-y")
        item(self.ws, "005-unset", "M")
        item(self.ws, "006-closed", "L", status="done", tree="workspace/worktrees/repo/old")
        item(self.ws, "007-no-tree", "M", tree="none. Each scenario runs in a sandbox")

    def advice(self, prompt, kind="implementer", model=None, tool="Agent", **extra):
        args = {"subagent_type": kind, "prompt": prompt, **({"model": model} if model else {})}
        return hook.advice({"tool_name": tool, "tool_input": args, **extra}, self.ws, self.home)

    def test_roster_parsed_from_real_files(self):
        custom = hook.custom_agents()
        self.assertEqual(set(custom), {p.stem for p in (ROOT / ".claude/agents").glob("*.md")})
        self.assertEqual((custom["implementer"], custom["reviewer"]), ("sonnet", "opus"))
        self.assertEqual(hook.builtin_agents(), {"Explore", "Plan"})

    def test_model_reminder_from_worktree_path_only(self):
        for tool in ("Agent", "Task"):
            with self.subTest(tool=tool):
                notes = self.advice(f"Worktree: /Users/u/repos/sk/{TREE} (work only there).", tool=tool)
                self.assertEqual(len(notes), 1)
                self.assertIn("p/001", notes[0])
                self.assertIn("docs/criteria.md#agents-and-parallelism", notes[0])

    def test_model_reminder_from_item_folder(self):
        for folder in ("003-risky", "005-unset"):
            with self.subTest(folder=folder):
                notes = self.advice(f"Read workspace/projects/p/items/{folder}/define.md.", kind="verifier")
                self.assertTrue(notes and notes[0].startswith("Model policy"))

    def test_no_model_reminder(self):
        cases = [(f"{TREE}/x", "implementer", "opus"), (f"{TREE}", "reviewer", None),
                 ("workspace/worktrees/repo/fix/s", "implementer", None),
                 ("projects/p/items/002-small/", "implementer", None),
                 ("projects/p/items/004-plain/", "implementer", None),
                 ("workspace/worktrees/repo/feat/x-y", "implementer", None),
                 ("workspace/worktrees/repo/old", "implementer", None),
                 ("no item here", "implementer", None), (TREE, "Explore", None),
                 ("Worktree: none. Each scenario runs in a sandbox", "implementer", None)]
        for prompt, kind, model in cases:
            with self.subTest(prompt=prompt, kind=kind):
                self.assertEqual(self.advice(prompt, kind, model), [])

    def test_malformed_item_skipped(self):
        bad = self.ws / "projects/p/items/008-bad"
        bad.mkdir()
        (bad / "item.md").write_text("no frontmatter\n")
        self.assertIn("p/001", self.advice(TREE)[0])

    def test_registered_after_the_guard(self):
        entries = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]["PreToolUse"]
        self.assertIn("guard-subagent-outward.sh", entries[0]["hooks"][0]["command"])
        advice = [e for e in entries if "agent_advice.py" in json.dumps(e)]
        self.assertEqual(len(advice), 1)
        self.assertIsNot(advice[0], entries[0])
        self.assertEqual(advice[0]["matcher"], "Agent|Task")
        self.assertEqual(advice[0]["hooks"], [{"type": "command",
                                               "command": 'python3 -I "$CLAUDE_PROJECT_DIR"/.claude/hooks/agent_advice.py'}])

    def test_roster_reminder(self):
        for kind in ("general-purpose", ""):
            with self.subTest(kind=kind):
                denial, rest = hook.split(self.advice("x", kind=kind))
                self.assertIn("general-purpose", denial)
                self.assertEqual(rest, [])
        for kind in ("claude-code-guide", "web-fetch", "statusline-setup"):
            with self.subTest(kind=kind):
                denial, rest = hook.split(self.advice("x", kind=kind))
                self.assertIsNone(denial)
                self.assertEqual(len(rest), 1)
                self.assertTrue(rest[0].startswith("Roster rule"))
                self.assertIn(kind, rest[0])
        (self.home / ".claude/agents").mkdir(parents=True)
        (self.home / ".claude/agents/client-helper.md").write_text("---\nname: client-helper\n---\n")
        self.assertEqual(self.advice("x", kind="client-helper"), [])

    def test_roster_agents_get_nothing(self):
        for kind in (*hook.custom_agents(), *hook.builtin_agents()):
            with self.subTest(kind=kind):
                self.assertEqual(self.advice("x", kind=kind), [])

    def test_settings_deny_the_same_agents(self):
        rules = json.loads((ROOT / ".claude/settings.json").read_text())["permissions"]["deny"]
        self.assertEqual({r for r in rules if r.startswith("Agent")}, {f"Agent({kind})" for kind in hook.DENIED})
        self.assertEqual(set(hook.DENIED), {"general-purpose", "fork", "claude"})

    def test_settings_stop_subagents_starting_agents(self):
        env = json.loads((ROOT / ".claude/settings.json").read_text())["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"], "1")

    def test_subagent_calls_and_other_tools_get_nothing(self):
        self.assertEqual(self.advice(TREE, agent_id="a"), [])
        self.assertEqual(self.advice(TREE, tool="Bash"), [])


class AgentAdviceProcess(unittest.TestCase):
    def run_hook(self, data):
        with tempfile.TemporaryDirectory() as home:
            out = subprocess.run(["python3", "-I", str(HOOK)], input=data, capture_output=True, text=True,
                                 env={**os.environ, "HOME": home})
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return out.stdout

    def test_output_is_context_only(self):
        for tool in ("Agent", "Task"):
            with self.subTest(tool=tool):
                out = json.loads(self.run_hook(json.dumps(
                    {"tool_name": tool, "tool_input": {"subagent_type": "nobody", "prompt": "x"}})))
                self.assertEqual(list(out), ["hookSpecificOutput"])
                self.assertEqual(set(out["hookSpecificOutput"]), {"hookEventName", "additionalContext"})
                self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")

    def test_denied_agents(self):
        cases = [({"subagent_type": kind}, kind) for kind in ("general-purpose", "fork", "claude")]
        cases += [({"subagent_type": ""}, "general-purpose"), ({}, "general-purpose")]
        for tool in ("Agent", "Task"):
            for args, named in cases:
                with self.subTest(tool=tool, args=args):
                    out = json.loads(self.run_hook(json.dumps(
                        {"tool_name": tool, "tool_input": {**args, "prompt": "x"}})))["hookSpecificOutput"]
                    self.assertEqual(set(out), {"hookEventName", "permissionDecision", "permissionDecisionReason"})
                    self.assertEqual(out["permissionDecision"], "deny")
                    self.assertIn(f": {named} ", out["permissionDecisionReason"])
                    self.assertIn("docs/agents.md#roster", out["permissionDecisionReason"])
                    self.assertNotIn("Roster rule", out["permissionDecisionReason"])

    def test_silent_cases(self):
        for data in ["not json", "[]", json.dumps({"agent_id": "a", "tool_name": "Agent",
                                                    "tool_input": {"subagent_type": "nobody"}}),
                     json.dumps({"tool_name": "Agent", "tool_input": "bad"})]:
            with self.subTest(data=data):
                self.assertEqual(self.run_hook(data), "")


class AgentAdviceDeny(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.hook = self.root / ".claude/hooks/agent_advice.py"
        self.hook.parent.mkdir(parents=True)
        shutil.copy(HOOK, self.hook)
        shutil.copytree(ROOT / ".claude/agents", self.root / ".claude/agents")
        shutil.copytree(ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "docs").mkdir()
        shutil.copy(ROOT / "docs/agents.md", self.root / "docs")
        self.ws = self.root / "workspace"
        item(self.ws, "001-big", "L", "none", tree=TREE)
        item(self.ws, "003-risky", "M", "[hooks]")

    def run_hook(self, prompt, kind="implementer", model=None):
        args = {"subagent_type": kind, "prompt": prompt, **({"model": model} if model else {})}
        out = subprocess.run(["python3", "-I", str(self.hook)], capture_output=True, text=True,
                             input=json.dumps({"tool_name": "Agent", "tool_input": args}),
                             env={**os.environ, "HOME": str(self.root / "home")})
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return out.stdout

    def test_deny(self):
        for prompt, ref in ((f"Worktree: /Users/u/repos/sk/{TREE} (work only there).", "p/001"),
                            ("Read workspace/projects/p/items/003-risky/define.md.", "p/003")):
            with self.subTest(ref=ref):
                out = json.loads(self.run_hook(prompt))["hookSpecificOutput"]
                self.assertEqual(set(out), {"hookEventName", "permissionDecision", "permissionDecisionReason"})
                self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
                self.assertIn(ref, out["permissionDecisionReason"])
                self.assertIn("pass model: opus", out["permissionDecisionReason"])

    def test_no_decision(self):
        for kind, model, prompt in (("implementer", "opus", TREE), ("reviewer", None, TREE),
                                    ("implementer", None, "no item here")):
            with self.subTest(kind=kind, model=model, prompt=prompt):
                self.assertEqual(self.run_hook(prompt, kind, model), "")

    def test_denied_agents_need_no_roster(self):
        (self.root / ".claude/agents/broken.md").mkdir()
        (self.root / "docs/agents.md").unlink()
        out = json.loads(self.run_hook("x", kind="fork"))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")

    def test_errors_fail_open(self):
        bad_item = self.ws / "projects/p/items/009-bad/item.md"
        bad_agent = self.root / ".claude/agents/broken.md"
        for bad in (bad_item, bad_agent):
            with self.subTest(bad=bad.name):
                bad.mkdir(parents=True)
                self.assertEqual(self.run_hook(TREE), "")
                bad.rmdir()


class AgentAdviceMain(unittest.TestCase):
    def test_output_assembly(self):
        # advice() can't yield both notes at once; this checks only how main() combines them.
        notes = ["Model policy (x): p/001 is L or a risk area; pass model: opus to implementer.", "Roster rule (x): y."]
        self.assertEqual(hook.split(notes), (notes[0], notes[1:]))
        self.assertEqual(hook.split(notes[1:]), (None, notes[1:]))
        with mock.patch.object(hook, "advice", return_value=notes), mock.patch("sys.stdin", io.StringIO("{}")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            hook.main()
        self.assertEqual(json.loads(out.getvalue()), {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": notes[0], "additionalContext": notes[1]}})


if __name__ == "__main__":
    unittest.main()
