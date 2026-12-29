import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import local_config  # noqa: E402

# Made up, and joined at run time so secret scanners stay quiet.
VALUE = "x7" * 12
TOKEN = "gh" + "p_" + VALUE
SETTINGS = '{\n  "allow": [\n    "a",\n    "b"\n  ]\n}\n'


class Case(unittest.TestCase):
    """A temporary home, holding a checkout whose workspace has the local-config item p/001."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name).resolve() / "home"
        self.checkout = self.home / "repos/skunkworks"
        self.workspace = self.checkout / "workspace"
        self.folder = self.item("001")
        (self.checkout / ".git").mkdir()
        self.project_settings = self.write("repos/skunkworks/.claude/settings.local.json", SETTINGS)
        self.settings = self.write(".claude/settings.json", SETTINGS)
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def item(self, item_id, kind="feature", repos="repos: []\n", root="projects/p/items"):
        folder = self.workspace / root / f"{item_id}-x"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(f'---\nid: "{item_id}"\ntitle: T\nkind: {kind}\nstatus: active\nphase: deliver\n'
                                        f"size: L\n{repos}---\n\n## Log\n")
        return folder

    def write(self, name, text, mode=0o644):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        path.chmod(mode)
        return path

    def run_script(self, command, *args, stdin="", item="001"):
        """(exit code, stdout, stderr)"""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin.encode()))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = local_config.main([command, "p", item, *args, "--workspace", str(self.workspace)])
        return code, out.getvalue(), err.getvalue()

    def plan(self, kind, path=None, **change):
        if path is not None:
            change["path"] = str(path)
        return self.run_script("plan", stdin=json.dumps({"kind": kind, **change}))

    def planned(self, *args, **change):
        code, out, err = self.plan(*args, **change)
        self.assertEqual((code, err), (0, ""))
        return out

    def record(self):
        return json.loads((self.folder / "local-config/changes.json").read_text())

    def set_state(self, n, state):
        record = self.record()
        next(c for c in record["changes"] if c["n"] == n)["state"] = state
        (self.folder / "local-config/changes.json").write_text(json.dumps(record))

    def assert_refused(self, result, *words):
        """Refused naming each word, with the made-up secret nowhere in the output and nothing stored."""
        code, out, err = result
        self.assertEqual((code, out), (1, ""), err)
        self.assertTrue(err.startswith("refused: "), err)
        for word in words:
            self.assertIn(str(word), err)
        self.assertNotIn(VALUE, err)
        self.assertFalse((self.folder / "local-config").exists())


class LocalConfigItem(unittest.TestCase):
    def test_only_a_feature_or_task_with_an_explicit_empty_list(self):
        for kind, repos, expected in (("feature", "[]", True), ("task", "[ ]", True), ("feature", "[web]", False),
                                      ("feature", "", False), ("feature", None, False), ("investigation", "[]", False),
                                      ("initiative", "[]", False)):
            with self.subTest(kind=kind, repos=repos):
                meta = {"kind": kind} if repos is None else {"kind": kind, "repos": repos}
                self.assertIs(board.local_config(meta), expected)


class Items(Case):
    def test_other_items_are_refused(self):
        self.item("002", repos="repos: [web]\n")
        self.item("003", repos="")
        self.item("004", kind="investigation")
        self.item("005", root="archive/p")
        for item, why in (("002", "not a local-config item"), ("003", "not a local-config item"),
                          ("004", "not a local-config item"), ("005", "no open item"), ("9", "no open item"),
                          ("../001", "bad item")):
            for command, *args in (("plan",), ("show",), ("drop", "1")):
                with self.subTest(item=item, command=command):
                    self.assert_refused(self.run_script(command, *args, stdin="{}", item=item), f"p/{item}", why)


class Paths(Case):
    def test_every_local_config_path_is_accepted(self):
        for path in (self.project_settings, "~/.claude/skunkworks/hooks/new.py", "~/.claude/agents/new.md",
                     "~/.claude/settings.local.json"):
            with self.subTest(path=path):
                if str(path).startswith("~"):
                    self.planned("create", path, new="{}\n")
                else:
                    self.planned("edit", path, old='"a"', new='"c"')

    def test_other_paths_are_refused_with_what_to_do(self):
        self.write("repos/web/.git", "gitdir: x\n")
        tree = self.write("repos/skunkworks/workspace/worktrees/skunkworks/feat/x/.git", "gitdir: x\n").parent
        for path, why in ((self.home / "repos/web/src/app.py", "put the repo in `repos:`"),
                          (self.checkout / ".claude/settings.json", "put the repo in `repos:`"),
                          (tree / ".claude/settings.local.json", "put the repo in `repos:`"),
                          (self.workspace / "inbox.md", "ordinary task"),
                          ("~/.zshrc", "not local config"), ("~/.claude/history.jsonl", "not local config"),
                          ("~/.claude", "not local config"), ("~/.claude/agents", "not local config"), ("~/.claude/agents/../projects/x", "not local config"),
                          ("~/.claude/x/settings.json", "not local config"),
                          ("~/.claude.json", "only through `claude mcp`"), (".claude/settings.json", "not an absolute")):
            with self.subTest(path=path):
                self.assert_refused(self.plan("create", path, new="x"), path, why)

    def test_credential_names_are_refused(self):
        for path in (".claude/skunkworks/.env.local", ".claude/skunkworks/.env", ".claude/skunkworks/site.pem",
                     ".claude/skunkworks/site.key", ".claude/skunkworks/id_ed25519", ".claude/skunkworks/slack-Token.txt",
                     ".claude/skunkworks/secrets/slack", ".claude/.credentials.json", "repos/web/.env.local"):
            with self.subTest(path=path):
                self.assert_refused(self.plan("create", f"~/{path}", new="x"), path, "credential file")

    def test_a_symlink_out_of_local_config_is_refused(self):
        repo = self.write("repos/dotfiles/settings.json", SETTINGS)
        (repo.parent / ".git").mkdir()
        key = self.write("keys/site.pem", "x")
        for target, why in ((repo, "put the repo in `repos:`"), (key, "credential file"),
                            (self.workspace / "x.json", "ordinary task")):
            with self.subTest(target=target):
                link = self.home / ".claude/settings.link.json"
                link.symlink_to(target)
                self.addCleanup(link.unlink, missing_ok=True)
                self.assert_refused(self.plan("edit", link, old='"a"', new='"c"'), link, why)
                link.unlink()

    def test_a_path_that_links_into_a_repo_says_so(self):
        self.write("repos/web/src/app.py", "x\n")
        (self.home / "repos/web/.git").mkdir()
        (self.home / "src").symlink_to(self.home / "repos/web/src")
        self.assert_refused(self.plan("edit", "~/src/app.py", old="x", new="y"), "~/src/app.py", "put the repo in `repos:`")

    def test_a_symlink_into_local_config_is_refused(self):
        link = self.home / "settings.json"
        link.symlink_to(self.settings)
        self.assert_refused(self.plan("edit", link, old='"a"', new='"c"'), link, "not local config")

    def test_home_reached_through_a_symlink_is_accepted(self):
        (self.home.parent / "link").symlink_to(self.home)
        self.planned("edit", self.home.parent / "link/.claude/settings.json", old='"a"', new='"c"')
        self.assertEqual(self.record()["changes"][0]["path"], str(self.settings))

    def test_a_path_holding_a_secret_is_not_printed(self):
        self.assert_refused(self.plan("create", f"~/.claude/agents/{TOKEN}.md", new="x"), "the path")

    def test_only_regular_utf8_files_are_read(self):
        (self.home / ".claude/agents/folder").mkdir(parents=True)
        (self.home / ".claude/agents/binary").write_bytes(b"\xff\xfe")
        for name, why in (("folder", "not a regular file"), ("binary", "not UTF-8")):
            with self.subTest(name=name):
                self.assert_refused(self.plan("edit", f"~/.claude/agents/{name}", old="a", new="b"), name, why)


class Secrets(Case):
    def test_a_file_already_holding_one_is_refused(self):
        agent = "---\nname: x\n{}\n---\nBody a\n"
        for name, text, why in (
                ("settings.x.json", f'{{"a": 1, "env": {{"K": "{VALUE}"}}}}', "`env` value"),
                ("settings.x.json", f'{{"a": [{{"headers": {{"K": "{VALUE}"}}}}]}}', "`headers` value"),
                ("settings.x.json", f'{{"a": 1, "env": {{"K": "{VALUE}"}}, "env": {{}}}}', "`env` value"),
                ("settings.x.json", f'{{"a": 1, "token": "{VALUE}"}}', "looks like a secret"),
                ("settings.x.json", f'{{"a": "line\\n{TOKEN}"}}', "looks like a secret"),
                ("settings.x.json", f'{{"a": {VALUE}', "doesn't parse"),
                ("skunkworks/servers", f'{{"a": 1, "env": {{"K": "{VALUE}"}}}}', "`env` value"),
                ("skunkworks/hook.py", f"a = '{TOKEN}'\n", "looks like a secret"),
                ("skunkworks/hook.sh", f"export GITHUB_{'TOKEN'}={VALUE} a\n", "looks like a secret"),
                ("agents/x.md", agent.format(f"mcpServers:\n  - gh:\n      env:\n        K: {VALUE}"), "`env` or `headers`"),
                ("agents/x.md", agent.format(f"mcp: {{env: {{}}, headers: {{K: {VALUE}}}}}"), "`env` or `headers`"),
                ("agents/x.md", agent.format(f"env:\n- K={VALUE}"), "`env` or `headers`"),
                ("agents/x.md", agent.format(f"env:\n  K: {VALUE}").replace("\n", "\r\n"), "`env` or `headers`")):
            with self.subTest(name=name, text=text):
                path = self.write(f".claude/{name}", text)
                self.assert_refused(self.plan("edit", path, old="a", new="b"), path, why)
                self.assertEqual(path.read_bytes(), text.encode())

    def test_a_change_that_adds_one_is_refused(self):
        for new, why in ((f'"a"], "env": {{"K": "{VALUE}"}}, "x": ["c"', "`env` value"),
                         (f'"{TOKEN}"', "looks like a secret"), (f'"a" {VALUE}', "doesn't parse")):
            with self.subTest(new=new):
                self.assert_refused(self.plan("edit", self.settings, old='"a"', new=new), self.settings, why,
                                    "after the change")
        self.assert_refused(self.plan("create", "~/.claude/skunkworks/hook.py", new=f"T = '{TOKEN}'\n"),
                            "skunkworks/hook.py", "looks like a secret")
        self.assertEqual(self.settings.read_text(), SETTINGS)

    def test_a_change_that_removes_one_is_refused(self):
        text = f"a\n{TOKEN}\n"
        path = self.write(".claude/skunkworks/hook.py", text)
        self.assert_refused(self.plan("edit", path, old=text, new="a\n"), path, "looks like a secret")
        self.assert_refused(self.plan("delete", path, old=text), path, "looks like a secret")

    def test_empty_env_and_ordinary_paths_and_hosts_are_accepted(self):
        self.planned("create", "~/.claude/skunkworks/hook.py", new="max_tokens = 5\ntokenizer = x\n")
        path = self.write(".claude/settings.x.json", '{"a": "/home/me/x a@b.com wiki.internal", "env": {}}')
        self.planned("edit", path, old='"a"', new='"b"')
        agent = self.write(".claude/agents/x.md", "---\nname: a\nmcp:\n  - env:\n    command: x\nheaders: {}  # none\n---\n"
                                                  "env: in the body\n")
        self.planned("edit", agent, old="name: a", new="name: b")


class Mcp(Case):
    ENTRY = {"type": "stdio", "command": "gh-mcp", "args": ["serve"], "env": {}}

    def claude_json(self, user=None, local=None):
        other = {"command": "x", "env": {"K": VALUE}}
        return self.write(".claude.json", json.dumps({
            "account": VALUE, "mcpServers": {"other": other, **(user or {})},
            "projects": {str(self.checkout): {"mcpServers": local or {}}, "/elsewhere": {"mcpServers": {"gh": other}}}}))

    def change(self, before, after, name="gh", scope="user"):
        return self.plan("mcp", name=name, scope=scope, before=before, after=after)

    def test_add_replace_and_remove_in_each_scope(self):
        new = {**self.ENTRY, "args": []}
        for scope in ("user", "local"):
            for before, after in ((None, new), (self.ENTRY, new), (self.ENTRY, None)):
                with self.subTest(scope=scope, before=before, after=after):
                    self.claude_json(**{scope: {"gh": before} if before else {}})
                    code, _, err = self.change(before, after, scope=scope)
                    self.assertEqual((code, err), (0, ""))
                    change = self.record()["changes"][0]
                    self.assertEqual((change["scope"], change["before"], change["after"]), (scope, before, after))
                    self.assertNotIn(VALUE, json.dumps(self.record()))
                    shutil.rmtree(self.folder / "local-config")

    def test_an_add_needs_no_claude_json(self):
        self.assertEqual(self.change(None, self.ENTRY)[0], 0)

    def test_an_entry_that_differs_from_before_is_refused(self):
        self.claude_json(user={"gh": self.ENTRY})
        for before in (None, {**self.ENTRY, "args": []}):
            with self.subTest(before=before):
                self.assert_refused(self.change(before, {"command": "y"}), "MCP server gh", "`before`")

    def test_an_entry_holding_a_secret_is_refused(self):
        secret = {"url": "https://x.example", "headers": {"K": VALUE}}
        self.claude_json(user={"gh": secret})
        self.assert_refused(self.change(secret, None), "MCP server gh", "~/.claude.json", "`headers` value")
        for after in ({**self.ENTRY, "env": {"K": VALUE}}, {**self.ENTRY, "args": ["--api-key=" + VALUE]}):
            with self.subTest(after=after):
                self.claude_json()
                self.assert_refused(self.change(None, after), "MCP server gh", "after the change")

    def test_project_scope_is_refused(self):
        self.assert_refused(self.change(None, self.ENTRY, scope="project"), "gh", "put the repo in `repos:`")

    def test_an_unreadable_claude_json_is_refused(self):
        self.write(".claude.json", f'{{"account": "{VALUE}"')
        self.assert_refused(self.change(None, self.ENTRY), "~/.claude.json", "doesn't parse")


class Input(Case):
    def test_a_malformed_change_is_refused_without_quoting_it(self):
        edit = {"kind": "edit", "path": str(self.settings), "old": '"a"', "new": '"c"'}
        mcp = {"kind": "mcp", "name": "gh", "scope": "user", "before": None, "after": {}}
        for change in ([edit], {**edit, "kind": TOKEN}, {**edit, "kind": [TOKEN]}, {**edit, TOKEN: 1},
                       {"kind": "edit", "path": str(self.settings), "old": TOKEN}, {**edit, "new": [TOKEN]},
                       {**edit, "executable": TOKEN}, {**edit, "new": TOKEN + "\ud800"}, {**edit, "old": TOKEN, "new": TOKEN},
                       {**mcp, "name": TOKEN}, {**mcp, "name": "-x"}, {**mcp, "scope": TOKEN}, {**mcp, "after": TOKEN},
                       {**mcp, "after": None}):
            with self.subTest(change=change):
                self.assert_refused(self.run_script("plan", stdin=json.dumps(change)), "stdin")
        self.assert_refused(self.run_script("plan", stdin=f'{{"new": "{TOKEN}"'), "stdin", "not valid JSON")


class Fit(Case):
    def test_each_file_change_is_stored_and_leaves_the_file_alone(self):
        hook = self.write(".claude/skunkworks/hook.py", "x\n")
        run = self.write(".claude/skunkworks/run.py", "y\n", 0o755)
        self.assertEqual(self.planned("edit", self.settings, old='"a"', new='"c"'),
                         f"change 1 planned: edit at {self.settings}\n")
        self.planned("create", "~/.claude/agents/new.md", new="Body\n", executable=True)
        self.planned("executable", hook, executable=True)
        self.planned("delete", run, old="y\n")
        self.assertEqual(self.record(), {"next": 5, "changes": [
            {"n": 1, "state": "planned", "kind": "edit", "path": str(self.settings), "old": '"a"', "new": '"c"'},
            {"n": 2, "state": "planned", "kind": "create", "path": str(self.home / ".claude/agents/new.md"),
             "new": "Body\n", "executable": True},
            {"n": 3, "state": "planned", "kind": "executable", "path": str(hook), "executable": True},
            {"n": 4, "state": "planned", "kind": "delete", "path": str(run), "old": "y\n", "executable": False}]})
        self.assertEqual([p.name for p in self.folder.iterdir() if p.name != "item.md"], ["local-config"])
        self.assertEqual([p.name for p in (self.folder / "local-config").iterdir()], ["changes.json"])
        self.assertEqual((self.settings.read_text(), hook.read_text(), run.read_text()), (SETTINGS, "x\n", "y\n"))
        self.assertFalse(os.access(hook, os.X_OK) or (self.home / ".claude/agents/new.md").exists())

    def test_a_change_that_does_not_fit_is_refused(self):
        path = self.write(".claude/skunkworks/x.txt", "one\ntwo\ntwo\naaa\n")
        for kind, change, why in (
                ("edit", {"old": "three", "new": "3"}, "isn't there"),
                ("edit", {"old": "two", "new": "2"}, "more than once"),
                ("edit", {"old": "aa", "new": "b"}, "more than once"),
                ("edit", {"old": "one", "new": "two"}, "more context"),
                ("edit", {"old": "one\n", "new": ""}, "more context"),
                ("edit", {"old": "one", "new": "1", "executable": False}, "already not executable"),
                ("create", {"new": "x"}, "the file exists"), ("delete", {"old": "one\n"}, "isn't exactly"),
                ("executable", {"executable": False}, "already not executable")):
            with self.subTest(kind=kind, change=change):
                self.assert_refused(self.plan(kind, path, **change), path, why)
        for kind, change in (("edit", {"old": "a", "new": "b"}), ("delete", {"old": ""}), ("executable", {"executable": True})):
            with self.subTest(kind=kind):
                self.assert_refused(self.plan(kind, "~/.claude/skunkworks/none", **change), "none", "doesn't exist")

    def test_an_edit_that_leaves_its_old_text_across_its_edge_is_refused(self):
        path = self.write(".claude/skunkworks/x.txt", "aab")
        self.assert_refused(self.plan("edit", path, old="ab", new="bz"), path, "more context")

    def test_line_endings_are_kept_exact(self):
        path = self.write(".claude/skunkworks/x.txt", "one\r\ntwo\r\n")
        self.assert_refused(self.plan("edit", path, old="one\n", new="1\n"), "isn't there")
        self.planned("edit", path, old="one\r\n", new="1\r\n")

    def test_later_changes_fit_the_content_after_earlier_planned_ones(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.planned("edit", self.settings, old='"c"', new='"d"')
        code, _, err = self.plan("edit", self.settings, old='"a"', new='"e"')
        self.assertEqual(code, 1)
        self.assertIn("isn't there", err)
        self.assertEqual(len(self.record()["changes"]), 2)

    def test_a_file_planned_through_a_symlink_is_the_same_file(self):
        link = self.home / ".claude/settings.link.json"
        link.symlink_to(self.settings)
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.planned("edit", link, old='"c"', new='"d"')

    def test_changes_already_in_place_are_not_applied_again(self):
        for state in ("begun", "made"):
            with self.subTest(state=state):
                self.settings.write_text(SETTINGS)
                self.planned("edit", self.settings, old='"a"', new='"c"')
                self.set_state(1, state)
                self.settings.write_text(SETTINGS.replace('"a"', '"c"'))
                self.planned("edit", self.settings, old='"c"', new='"d"')
                shutil.rmtree(self.folder / "local-config")

    def test_a_begun_change_not_yet_made_is_counted(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.set_state(1, "begun")
        self.planned("edit", self.settings, old='"c"', new='"d"')

    def test_an_earlier_planned_change_that_no_longer_fits_is_named(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.settings.write_text(SETTINGS.replace('"a"', '"z"'))
        code, _, err = self.plan("edit", self.settings, old='"b"', new='"d"')
        self.assertEqual(code, 1)
        self.assertIn("change 1 no longer fits", err)

    def test_server_changes_build_on_each_other(self):
        first, second = {"command": "a"}, {"command": "b"}
        self.planned("mcp", name="gh", scope="user", before=None, after=first)
        self.planned("mcp", name="gh", scope="user", before=first, after=second)
        self.planned("mcp", name="gh", scope="local", before=None, after=first)


class Show(Case):
    def test_each_change_shows_what_where_how_and_its_diff(self):
        hook = self.write(".claude/skunkworks/my hook.py", "x\n")
        old = self.write(".claude/skunkworks/old.txt", "gone")
        self.planned("edit", self.settings, old='    "a",\n    "b"\n', new='    "a"\n')
        self.planned("create", "~/.claude/agents/new.md", new="", executable=True)
        self.planned("executable", hook, executable=True)
        self.planned("delete", old, old="gone")
        entry = {"command": "it's"}
        self.planned("mcp", name="gh", scope="local", before=None, after=entry)
        self.set_state(3, "made")
        new = self.home / ".claude/agents/new.md"
        self.assertEqual(self.run_script("show"), (0, f"""\
change 1: edit at {self.settings} via the Edit tool
-    "a",
-    "b"
+    "a"

change 2: create and make executable at {new} via the Write tool, then `chmod +x {new}`
(an empty file)

change 3: make executable at {hook} via `chmod +x '{hook}'` [made]

change 4: delete at {old} via `rm {old}`
-gone
\\ No newline at end

change 5: add MCP server gh at ~/.claude.json (local scope) via `cd {self.checkout} && claude mcp add-json --scope local \
gh '{{"command": "it'"'"'s"}}'`
+{{
+  "command": "it's"
+}}
""", ""))

    def test_replacing_a_server_removes_it_first(self):
        self.write(".claude.json", json.dumps({"mcpServers": {"gh": {"command": "a"}}}))
        self.planned("mcp", name="gh", scope="user", before={"command": "a"}, after={"command": "b"})
        self.assertIn("replace MCP server gh at ~/.claude.json (user scope) via `claude mcp remove --scope user gh && "
                      "claude mcp add-json --scope user gh '{\"command\": \"b\"}'`\n", self.run_script("show")[1])

    def test_characters_that_could_hide_text_are_escaped(self):
        self.planned("create", "~/.claude/skunkworks/x.sh", new="rm x\r\x1b[2Kls\u202e\n")
        self.assertIn("+rm x\\r\\x1b[2Kls\\u202e\n", self.run_script("show")[1])

    def test_no_changes(self):
        self.assertEqual(self.run_script("show"), (0, "no changes planned\n", ""))


class Drop(Case):
    def refused(self, n, why):
        before = self.record()
        code, out, err = self.run_script("drop", str(n))
        self.assertEqual((code, out), (1, ""))
        self.assertIn(why, err)
        self.assertEqual(self.record(), before)

    def test_a_planned_change_goes_and_its_number_is_not_reused(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.assertEqual(self.run_script("drop", "1"), (0, "change 1 dropped\n", ""))
        self.planned("edit", self.settings, old='"a"', new='"d"')
        self.assertEqual([c["n"] for c in self.record()["changes"]], [2])

    def test_only_a_begun_change_that_is_not_in_place_goes(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.set_state(1, "begun")
        self.settings.write_text(SETTINGS.replace('"a"', '"c"'))
        self.refused(1, "already in place")
        self.settings.write_text(SETTINGS)
        self.assertEqual(self.run_script("drop", "1")[0], 0)

    def test_made_and_unknown_changes_are_refused(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.set_state(1, "made")
        self.refused(1, "already made")
        self.refused(2, "no such change")

    def test_a_change_another_builds_on_is_refused(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.planned("edit", self.settings, old='"c"', new='"d"')
        self.planned("edit", self.settings, old='"b"', new='"e"')
        self.refused(1, "change 2 wouldn't fit without it")
        self.assertEqual([self.run_script("drop", n)[0] for n in "21"], [0, 0])
        self.assertEqual([c["n"] for c in self.record()["changes"]], [3])

    def test_a_live_file_now_holding_a_secret_is_not_shown(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.set_state(1, "begun")
        self.settings.write_text(f'{{"env": {{"K": "{VALUE}"}}}}')
        code, out, err = self.run_script("drop", "1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("`env` value", err)
        self.assertNotIn(VALUE, err)


class Command(Case):
    def test_run_from_a_worktree_it_uses_the_live_workspace_and_checkout(self):
        tree = self.workspace / "worktrees/skunkworks/feat/x"
        shutil.copytree(ROOT / "scripts", tree / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        change = {"kind": "edit", "path": str(self.project_settings), "old": '"a"', "new": '"c"'}
        out = subprocess.run([sys.executable, "-I", str(tree / "scripts/local_config.py"), "plan", "p", "1"],
                             input=json.dumps(change), capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout, out.stderr),
                         (0, f"change 1 planned: edit at {self.project_settings}\n", ""))
        self.assertEqual(len(self.record()["changes"]), 1)

    def test_concurrent_plans_are_all_kept(self):
        change = {"kind": "create", "new": "x"}
        procs = [subprocess.Popen([sys.executable, "-I", str(ROOT / "scripts/local_config.py"), "plan", "p", "1",
                                   "--workspace", str(self.workspace)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
                 for _ in range(8)]
        for i, proc in enumerate(procs):
            proc.stdin.write(json.dumps({**change, "path": f"~/.claude/agents/{i}.md"}).encode())
        for proc in procs:
            proc.stdin.close()
        self.assertEqual([proc.wait() for proc in procs], [0] * 8)
        self.assertEqual(sorted(c["n"] for c in self.record()["changes"]), list(range(1, 9)))


if __name__ == "__main__":
    unittest.main()
