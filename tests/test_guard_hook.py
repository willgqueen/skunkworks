import atexit
import json
import os
import shutil
import tempfile
import pathlib
import subprocess
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / ".claude/hooks/guard-subagent-outward.sh"
AGENT = {"agent_id": "a", "agent_type": "implementer"}


TMP = pathlib.Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, TMP, True)
NO_LOCAL, HOME = TMP / "no-local", TMP / "home"
UNSET = object()


def run_hook(payload, allow=None, local=NO_LOCAL, home=HOME):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    env = {**os.environ, "HOME": str(home), "GUARD_MCP_ALLOW_LOCAL": str(local)}
    if local is UNSET:
        del env["GUARD_MCP_ALLOW_LOCAL"]
    if allow:
        env["GUARD_MCP_ALLOW"] = str(allow)
    return subprocess.run([str(HOOK)], input=data, capture_output=True, text=True, env=env)


def run(*args, **kw):
    return run_hook(*args, **kw).returncode


REPO = HOOK.parents[2]


def call(tool, home=HOME, **tool_input):
    return run({**AGENT, "tool_name": tool, "cwd": str(REPO), "tool_input": tool_input}, home=home)


def bash(cmd, agent=True, home=HOME):
    return run({**(AGENT if agent else {}), "tool_name": "Bash", "cwd": str(REPO), "tool_input": {"command": cmd}}, home=home)


class GuardHook(unittest.TestCase):
    def test_main_session_passes(self):
        self.assertEqual(bash("git push origin x", agent=False), 0)

    def test_blocks_subagent_push_and_merge(self):
        for cmd in ["git push origin x", "git -C /tmp/r push -u origin b", "cd r && git merge feat/x",
                    "cd /repo\ngit push", "FOO=1 git push", "env git push", "/usr/bin/git push",
                    'bash -c "git push"', "echo $(git push)", "git push", "gh pr merge 12 --squash",
                    "gh api -X PUT repos/o/r/pulls/1/merge", "gh -R o/r pr merge 1", "gh pr --repo o/r merge 1",
                    "git \\\npush"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 2)

    def test_allows_subagent_reads(self):
        for cmd in ["git merge-base main HEAD", "git log --grep=merge", "git status && legit push", "gh pr view 3"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 0)

    def test_mcp_tools_need_allowlisting(self):
        for tool in ["mcp__github__merge_pull_request", "mcp__x__mergePullRequest", "mcp__notion__notion-create-pages",
                     "mcp__github__get_issue", "mcp__x__create__y"]:
            with self.subTest(tool=tool):
                self.assertEqual(run({**AGENT, "tool_name": tool, "tool_input": {}}), 2)

    def test_allowlisted_mcp_tool_passes(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as allow:
            allow.write("# comment\nmcp__docs__search\n")
            allow.flush()
            self.assertEqual(run({**AGENT, "tool_name": "mcp__docs__search", "tool_input": {}}, allow.name), 0)
            self.assertEqual(run({**AGENT, "tool_name": "mcp__docs__search_all", "tool_input": {}}, allow.name), 2)

    def test_local_allowlist_is_per_agent_type(self):
        def mcp(tool, agent_type="reader", **kw):
            return run({"agent_id": "a", "agent_type": agent_type, "tool_name": tool, "tool_input": {}}, **kw)

        with tempfile.TemporaryDirectory() as tmp:
            committed, local = pathlib.Path(tmp, "committed.txt"), pathlib.Path(tmp, "local")
            (local / "sub").mkdir(parents=True)
            committed.write_text("mcp__docs__search\n")
            (local / "reader.txt").write_text("# comment\n\nmcp__x__read\n")
            (local / "x.txt").write_text("mcp__x__bad\n")
            self.assertEqual(mcp("mcp__x__read", allow=committed, local=local), 0)
            self.assertEqual(mcp("mcp__docs__search", allow=committed, local=local), 0)
            self.assertEqual(mcp("mcp__docs__search", "other", allow=committed, local=local), 0)
            self.assertEqual(mcp("mcp__x__read", "other", allow=committed, local=local), 2)
            self.assertEqual(mcp("mcp__x__write", allow=committed, local=local), 2)
            self.assertEqual(mcp("mcp__x__read", "implementer", allow=committed, local=local), 2)
            self.assertEqual(mcp("mcp__x__read", allow=committed, local=pathlib.Path(tmp, "missing")), 2)
            self.assertEqual(mcp("mcp__docs__search", allow=committed, local=pathlib.Path(tmp, "missing")), 0)
            payload = {"agent_id": "a", "tool_name": "mcp__x__read", "tool_input": {}}
            self.assertEqual(run(payload, allow=committed, local=local), 2)
            for unsafe in ["../local/x", "sub/../x", "", 5, None]:
                with self.subTest(agent_type=unsafe):
                    self.assertEqual(mcp("mcp__x__bad", unsafe, allow=committed, local=local), 2)
            self.assertEqual(mcp("mcp__x__read", "../local/reader", allow=committed, local=local), 2)
            (local / "..x.txt").write_text("mcp__x__bad\n")
            self.assertEqual(mcp("mcp__x__bad", "..x", allow=committed, local=local), 2)

    def test_local_allowlist_defaults_under_home(self):
        with tempfile.TemporaryDirectory() as home:
            lists = pathlib.Path(home, ".claude/skunkworks/mcp-allow")
            lists.mkdir(parents=True)
            (lists / "reader.txt").write_text("mcp__x__read\n")
            for agent_type, expected in [("reader", 0), ("other", 2)]:
                payload = {"agent_id": "a", "agent_type": agent_type, "tool_name": "mcp__x__read", "tool_input": {}}
                self.assertEqual(run(payload, local=UNSET, home=home), expected)

    def test_user_overlays_are_write_protected(self):
        with tempfile.TemporaryDirectory() as home:
            paths = ["~/.claude/skunkworks", "~/.claude/agents", "~/.claude/skunkworks/x", "~/.claude/skunkworks/mcp-allow/reader.txt", "~/.claude/agents/x.md",
                     "~/.claude/settings.json", "~/.claude/settings.local.json", "~/.claude.json", f"{home}/.claude/agents/x.md"]
            for path in paths:
                for cmd in [f"echo x >> {path}", f"echo x | tee {path}", f"rm -r {path}"]:
                    for agent, expected in [(True, 2), (False, 0)]:
                        with self.subTest(cmd=cmd, agent=agent):
                            self.assertEqual(bash(cmd, agent=agent, home=home), expected)
                for tool in ["Write", "Edit"]:
                    with self.subTest(tool=tool, path=path):
                        self.assertEqual(call(tool, home=home, file_path=path), 2)
            self.assertEqual(call("Write", home=home, file_path="~/.claude/projects/x"), 0)
            self.assertEqual(call("Write", home=home, file_path="~/notes.txt"), 0)
            self.assertEqual(bash("echo x >> ~/.claude/skunkworks-notes", home=home), 0)
            self.assertEqual(bash("cat ~/.claude/skunkworks/deny.txt", home=home), 0)

    def test_user_overlays_with_home_variables_and_claude_dir(self):
        with tempfile.TemporaryDirectory() as home:
            for cmd in ["echo x >> $HOME/.claude/skunkworks/mcp-allow/x.txt", "echo x >> ${HOME}/.claude/agents/x.md",
                        "mv ~/.claude /tmp/c", "rm -rf ~/.claude", "cp -r /tmp/agents ~/.claude/", "rm -r $HOME/.claude"]:
                with self.subTest(cmd=cmd):
                    self.assertEqual(bash(cmd, home=home), 2)
                    self.assertEqual(bash(cmd, agent=False, home=home), 0)

    def test_user_overlays_protected_through_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, real, moved = (pathlib.Path(tmp, d) for d in ("home", "real", "moved"))
            for d in (home, real / "skunkworks/mcp-allow", real / "agents", moved):
                d.mkdir(parents=True)
            (home / ".claude").symlink_to(real)
            paths = ["~/.claude/skunkworks/mcp-allow/x.txt", "~/.claude/agents/x.md", f"{real}/agents/x.md",
                     f"{real}/skunkworks/mcp-allow/x.txt", f"{real}/settings.json", f"{real}/skunkworks"]
            (real / "agents").rmdir()
            (real / "agents").symlink_to(moved)
            paths += [f"{moved}/x.md", "~/.claude/agents/x.md"]
            for path in paths:
                for cmd in [f"echo x >> {path}", f"rm -r {path}"]:
                    with self.subTest(cmd=cmd):
                        self.assertEqual(bash(cmd, home=home), 2)
                with self.subTest(tool="Write", path=path):
                    self.assertEqual(call("Write", home=home, file_path=path), 2)
            self.assertEqual(call("Write", home=home, file_path="~/.claude/projects/x"), 0)

    def test_user_overlays_checked_as_written_and_expanded(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp, "home")
            home.mkdir()
            pathlib.Path(tmp, "$HOME").symlink_to(home)
            for path in [f"{tmp}/$HOME/.claude/skunkworks/mcp-allow/x.txt", f"{tmp}/$HOME/.claude/agents/x.md"]:
                with self.subTest(path=path):
                    self.assertEqual(call("Write", home=home, file_path=path), 2)
                    self.assertEqual(bash(f"echo x >> {path}", home=home), 2)

    def test_symlinked_overlay_entries_are_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, elsewhere, other = (pathlib.Path(tmp, d) for d in ("home", "elsewhere", "other"))
            for d in (home / ".claude/agents", home / ".claude/skunkworks", elsewhere / "mcp-allow", elsewhere / "d", other):
                d.mkdir(parents=True)
            (home / ".claude/settings.json").symlink_to(elsewhere / "settings.json")
            (home / ".claude/agents/r.md").symlink_to(elsewhere / "r.md")
            (home / ".claude/skunkworks/mcp-allow").symlink_to(elsewhere / "mcp-allow")
            (home / ".claude/agents/d").symlink_to(elsewhere / "d")
            (elsewhere / "d/n.md").symlink_to(other / "n.md")
            for path in ["~/.claude/settings.json", "~/.claude/agents/r.md", "~/.claude/agents/d/n.md"]:
                for cmd in [f"echo x >> {path}", f"rm {path}", f"ln -sf /x/y {path}"]:
                    with self.subTest(cmd=cmd):
                        self.assertEqual(bash(cmd, home=home), 2)
                with self.subTest(tool="Write", path=path):
                    self.assertEqual(call("Write", home=home, file_path=path), 2)
            for path in [elsewhere / "settings.json", elsewhere / "r.md", elsewhere / "mcp-allow/x.txt", elsewhere / "mcp-allow"]:
                with self.subTest(target=path):
                    self.assertEqual(call("Write", home=home, file_path=str(path)), 2)
                    self.assertEqual(bash(f"rm {path}", home=home), 2)
            self.assertEqual(call("Write", home=home, file_path=str(elsewhere / "free.txt")), 0)

    def test_local_allow_override_is_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = pathlib.Path(tmp, "local")
            local.mkdir()
            (local / "reader.txt").write_text("mcp__x__read\n")
            for path in [local, local / "reader.txt", local / "new.txt"]:
                with self.subTest(path=path):
                    payload = {**AGENT, "tool_name": "Write", "cwd": str(REPO), "tool_input": {"file_path": str(path)}}
                    self.assertEqual(run(payload, local=local), 2)

    def test_mutating_gh_api_and_push_variants(self):
        for cmd in ["gh api graphql -f query=x", "gh api repos/o/r/issues -F title=x", "gh api repos/o/r --input x.json",
                    "gh api repos/o/r -X put", "git send-pack origin main", "git -c alias.x=push x origin main"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 2)
        for cmd in ["gh api repos/o/r/pulls", "gh api repos/o/r -X GET"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 0)

    def test_parsed_bash_rules(self):
        for cmd in ["gh api x -ftitle=x", "gh api -X 'DELETE' x", 'gh api --method="PATCH" x', 'gh api x "-f" e=1',
                    "git -c 'alias.x=push' x", "GIT_CONFIG_COUNT=1 git x", "gh pr review 1 --approve",
                    "gh pr comment 1 -b x", "gh repo delete o/r --yes", "curl -X POST https://x", "env curl x",
                    "git pull", "cat .ENV", "echo x > .claude/HOOKS/guard.py", "scripts/with-env.sh TOKEN -- env"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 2)
        for cmd in ["git diff -- src/merge.py", "git log -- scripts/push.sh", "git grep -n push",
                    "gh pr view 3 --json body", "gh pr diff 3", "gh pr checks 3", "git diff -- .claude/settings.json",
                    "python3 -m pytest", "npm test", "grep -rn process.env src",
                    "cat > n.txt <<'EOF'\nit's fine; git push is just text\nEOF"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 0)

    def test_review_status_post_and_pr_comment(self):
        for cmd in ["python3 scripts/review_status.py post 12", "python3 -I scripts/review_status.py post 12",
                    f"{REPO}/scripts/review_status.py post 12", "./scripts/review_status.py post",
                    "cd /r && python3 -I scripts/review_status.py post 12", "env python3 scripts/review_status.py post",
                    "bash -c 'python3 scripts/review_status.py post 1'", "gh pr comment 12 --body-file f.md",
                    "gh -R o/r pr comment 1 -b x"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 2)
        for cmd in ["python3 -I scripts/review_status.py required 12", "python3 scripts/review_status.py required",
                    "cd /r && python3 -I scripts/review_status.py required 12"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(cmd), 0)

    def test_secrets_and_guard_files(self):
        self.assertEqual(call("Read", file_path="/r/.env.local"), 2)
        self.assertEqual(call("Grep", pattern="KEY", path="/r/.env"), 2)
        self.assertEqual(bash("cat .env.local"), 2)
        self.assertEqual(call("Read", file_path="/r/.env.local.example"), 0)
        self.assertEqual(bash("cat .env.local.example"), 0)
        self.assertEqual(call("Read", file_path="/r/src/env.py"), 0)
        self.assertEqual(bash("node -e process.env.NODE_ENV"), 0)
        self.assertEqual(call("Edit", file_path=f"{REPO}/.claude/./hooks/mcp-allow.txt"), 2)
        self.assertEqual(call("Write", file_path=f"{REPO}/.Claude/Settings.local.json"), 2)
        self.assertEqual(call("Write", file_path=f"{REPO}/.claude/agents/researcher.md"), 2)
        self.assertEqual(call("Write", file_path=f"{REPO}/.git/config"), 2)
        self.assertEqual(call("Write", file_path=f"{REPO}/workspace/worktrees/skunkworks/b/.claude/hooks/guard.py"), 0)
        self.assertEqual(call("Grep", pattern="KEY", path="/r", glob=".env*"), 2)
        self.assertEqual(call("Read", file_path="/r/.ENV"), 2)
        self.assertEqual(call("Grep", pattern="process\\.env\\.\\w*", path="/r/src"), 0)
        self.assertEqual(bash("echo x >> .claude/hooks/mcp-allow.txt"), 2)
        self.assertEqual(call("Edit", file_path="/r/src/app.py"), 0)

    def test_main_session_mcp_passes(self):
        self.assertEqual(run({"tool_name": "mcp__github__merge_pull_request", "tool_input": {}}), 0)

    def test_main_session_passes_any_tool(self):
        for tool in ["Artifact", "Monitor", "Skill", "Agent", "MadeUpTool"]:
            with self.subTest(tool=tool):
                self.assertEqual(run({"tool_name": tool, "tool_input": {}}), 0)

    def test_allowed_tools_pass(self):
        for tool, args in [("SubagentHandback", {"message": "done"}), ("ToolSearch", {"query": "x"}), ("TodoWrite", {"todos": []}),
                           ("LSP", {"operation": "hover", "filePath": "/r/a.py"}), ("SendMessage", {"to": "main", "message": "x"}),
                           ("WebFetch", {"url": "https://example.com", "prompt": "x"}), ("WebSearch", {"query": "x"})]:
            with self.subTest(tool=tool):
                self.assertEqual(call(tool, **args), 0)

    def test_other_tools_are_refused_by_name(self):
        for tool, args in [("Monitor", {"command": "tail -f log"}), ("Monitor", {"ws": {"url": "wss://example.com"}}),
                           *((t, {}) for t in ["PowerShell", "REPL", "Skill", "Artifact", "Agent", "Task", "EnterWorktree",
                                               "ExitWorktree", "TaskStop", "ListAgents", "ReadMcpResourceTool",
                                               "ListMcpResourcesTool", "RemoteTrigger", "CronCreate", "PushNotification",
                                               "MadeUpTool", "bash"])]:
            with self.subTest(tool=tool, args=args):
                result = run_hook({**AGENT, "tool_name": tool, "cwd": str(REPO), "tool_input": args})
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"{tool} is main-session only", result.stderr)

    def test_missing_or_malformed_tool_names_are_refused(self):
        for name in [{}, *({"tool_name": n} for n in [None, "", 5, ["Bash"]])]:
            with self.subTest(name=name):
                result = run_hook({**AGENT, **name, "tool_input": {}})
                self.assertEqual(result.returncode, 2)
                self.assertIn("main-session only", result.stderr)

    def test_registered_fail_closed_for_bash_and_mcp(self):
        hook = json.loads((HOOK.parents[1] / "settings.json").read_text())["hooks"]["PreToolUse"][0]
        self.assertEqual(hook["matcher"], "*")
        self.assertEqual(hook["hooks"][0]["onFailure"], "block")

    def test_fails_closed_on_bad_input(self):
        for payload in ['{"agent_id": broken', '["agent_id"]', '{"agent_id": "a", "tool_input": "x"}',
                        '{"agent_id": "a", "tool_name": "Bash", "tool_input": {"command": 5}}']:
            with self.subTest(payload=payload):
                self.assertEqual(run(payload), 2)
        self.assertEqual(run('{"agent_id": "a", "tool_name": null, "tool_input": {"command": null}}'), 2)


if __name__ == "__main__":
    unittest.main()
