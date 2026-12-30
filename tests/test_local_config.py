import contextlib
import io
import json
import os
import pathlib
import re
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

    def approve(self, n):
        with (self.folder / "item.md").open("a") as f:
            f.write(f"- 2026-01-01: host change approved: change {n}: x at y via z\n")

    def ok(self, command, *args):
        code, out, err = self.run_script(command, *map(str, args))
        self.assertEqual((code, err), (0, ""), out)
        return out

    def stops(self, command, *args):
        code, out, err = self.run_script(command, *map(str, args))
        self.assertEqual((code, err), (1, ""), out)
        return out

    def begun(self, kind, path=None, **change):
        """Plan, approve and begin a change; returns its number."""
        self.planned(kind, path, **change)
        n = self.record()["next"] - 1
        self.approve(n)
        self.ok("begin", n)
        return n

    def edited(self, path, old, new):
        n = self.begun("edit", path, old=old, new=new)
        self.replace(path, old, new)
        self.ok("end", n)
        return n

    def replace(self, path, old, new):
        text = path.read_bytes().decode()
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new).encode())

    def saved(self):
        """The content of each saved copy."""
        return [p.read_bytes().decode() for p in (self.folder / "local-config").glob("before/*")]

    def live_files(self):
        return {p: (p.read_bytes(), p.stat().st_mode) for p in self.home.rglob("*")
                if p.is_file() and self.workspace not in p.parents}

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

    def test_a_path_with_unprintable_characters_is_not_printed(self):
        for path in ("~/.claude/agents/a\nb.md", "~/.claude/agents/a\u202eb.md"):
            with self.subTest(path=path):
                result = self.plan("create", path, new="x")
                self.assert_refused(result, "the path: holds unprintable characters")
                self.assertNotIn(path, result[2])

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

    def test_a_flow_value_on_the_line_after_env_counts_at_any_indent(self):
        for value in ("{K: %s}}", "{\n  K: %s}}", "&a {K: %s}}", "!!map {K: %s}}", '"K: %s"}', "[K=%s]}", "%s}"):
            for before in ("mcp: {command: x, env:", "mcp: {\n      env:", 'mcp: {command: x, "headers": # c\n # c'):
                with self.subTest(before=before, value=value):
                    text = f"---\nname: a\n{before}\n  {value % VALUE}\n---\n"
                    path = self.write(".claude/agents/x.md", text)
                    self.assert_refused(self.plan("edit", path, old="name: a", new="name: b"), path, "`env` or `headers`")

    def test_an_empty_env_is_accepted_whatever_follows_it(self):
        for block in ("env:\nmodel: x", 'env:\n"my key": x', "env:\n'k': x", "mcp:\n  gh:\n    env:\n  web:\n    a: b",
                      "mcp:\n  - gh:\n      env:\n  - web", "mcp:\n  - gh:\n      env:\n  # c\nmodel: x", "env:",
                      "mcp: {\n  env:\n}", "mcp: {\n  env:\n  , a: b}"):
            with self.subTest(block=block):
                path = self.write(".claude/agents/x.md", f"---\nname: a\n{block}\n---\nBody\n")
                self.planned("edit", path, old="name: a", new="name: b")
                shutil.rmtree(self.folder / "local-config")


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
        for flags in ((), ("--keep-others",)):
            code, out, err = self.run_script("drop", str(n), *flags)
            self.assertEqual((code, out), (1, ""))
            self.assertIn(why, err)
            self.assertEqual(self.record(), before)

    def test_a_planned_change_goes_and_its_number_is_not_reused(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.assertEqual(self.run_script("drop", "1"), (0, "change 1 dropped\n", ""))
        self.planned("edit", self.settings, old='"a"', new='"d"')
        self.assertEqual([c["n"] for c in self.record()["changes"]], [2])
        self.assertEqual(self.ok("drop", 2, "--keep-others"), "change 2 dropped\n")

    def test_only_a_begun_change_that_is_not_in_place_goes(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.settings.write_text(SETTINGS.replace('"a"', '"c"'))
        self.refused(1, "already in place")
        self.settings.write_text(SETTINGS)
        self.assertEqual(self.run_script("drop", "1")[0], 0)

    def test_a_half_made_change_stops_until_its_target_is_put_back(self):
        path = self.write(".claude/skunkworks/run.sh", "one\n")
        self.begun("edit", path, old="one", new="1", executable=True)
        self.replace(path, "one", "1")
        before = self.record()
        out = self.stops("drop", 1)
        self.assertIn(f"stopped: change 1 at {path}: not in place", out)
        self.assertIn("--keep-others", out)
        self.assertIn("-one\n+1\n", out)
        self.assertEqual(self.record(), before)
        self.assertIn(" [begun]\n", self.ok("show"))
        self.replace(path, "1", "one")
        self.ok("drop", 1)
        self.assertEqual(self.ok("show"), "no changes planned\n")

    def test_someone_elses_edit_since_begin_stops(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.replace(self.settings, '"b"', '"z"')
        self.assertIn('-    "b"\n+    "z"\n', self.stops("drop", 1))
        self.assertIn(" [begun]\n", self.ok("show"))

    def test_a_server_stored_in_another_form_stops(self):
        self.begun("mcp", name="gh", scope="user", before=None, after={"command": "a"})
        self.write(".claude.json", json.dumps({"mcpServers": {"gh": {"command": "a", "type": "stdio"}}}))
        self.assertIn('+  "type": "stdio"\n', self.stops("drop", 1))
        self.assertIn(" [begun]\n", self.ok("show"))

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
        for flags in ((), ("--keep-others",)):
            code, out, err = self.run_script("drop", "1", *flags)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("`env` value", err)
            self.assertNotIn(VALUE, err)


class Begin(Case):
    def test_only_an_approval_of_exactly_that_change_counts(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.approve(12)
        self.approve("1 and more")
        code, out, err = self.run_script("begin", "1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("change 1: not approved", err)
        self.assertEqual((self.saved(), self.record()["changes"][0]["state"]), ([], "planned"))
        self.approve(1)
        self.assertEqual(self.ok("begin", 1), f"change 1 begun: edit at {self.settings} via the Edit tool\n")

    def test_the_prior_content_and_mode_are_saved_once(self):
        path = self.write(".claude/skunkworks/run.sh", "one\r\ntwo\r\n", 0o755)
        self.edited(path, "one", "1")
        n = self.begun("edit", path, old="two", new="2", executable=False)
        self.ok("begin", n)
        self.assertEqual(self.saved(), ["one\r\ntwo\r\n"])
        prior = self.record()["targets"][str(path)]
        self.assertEqual((self.folder / prior["copy"]).read_bytes().decode(), "one\r\ntwo\r\n")
        self.assertEqual(prior["mode"], "755")

    def test_a_file_that_did_not_exist_is_recorded_as_such(self):
        path = self.home / ".claude/agents/new.md"
        self.begun("create", path, new="x\n")
        self.write(".claude/agents/new.md", "x\n")
        self.ok("end", 1)
        self.begun("edit", path, old="x", new="y")
        self.assertEqual((self.saved(), self.record()["targets"][str(path)]["copy"]), ([], None))

    def test_only_the_servers_prior_entry_is_recorded(self):
        entry = {"command": "a"}
        self.write(".claude.json", json.dumps({"account": VALUE, "mcpServers": {"gh": entry, "x": {"command": "other"}}}))
        self.begun("mcp", name="gh", scope="user", before=entry, after=None)
        self.assertEqual(self.record()["targets"], {"mcp user gh": {"entry": entry, "seen": entry}})
        self.assertEqual([p.name for p in (self.folder / "local-config").iterdir()], ["changes.json"])

    def test_someone_elses_edit_is_kept_unless_it_touches_the_change(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.approve(1)
        self.replace(self.settings, '"a"', '"z"')
        out = self.stops("begin", 1)
        self.assertIn(f"stopped: change 1 at {self.settings}: the text to change isn't there", out)
        self.assertIn('-"a"\n', out)
        self.assertIn('+    "z",\n', out)
        self.assertEqual((self.saved(), self.record()["changes"][0]["state"]), ([], "planned"))
        self.settings.write_text(SETTINGS.replace('"b"', '"z"'))
        self.ok("begin", 1)

    def test_a_change_someone_already_made_stops(self):
        self.planned("edit", self.settings, old='"a"', new='"a",\n    "c"')
        self.approve(1)
        self.replace(self.settings, '"a"', '"a",\n    "c"')
        self.assertIn("already there", self.stops("begin", 1))

    def test_a_delete_of_a_file_made_executable_since_stops(self):
        path = self.write(".claude/skunkworks/x", "x\n")
        self.planned("delete", path, old="x\n")
        self.approve(1)
        path.chmod(0o755)
        out = self.stops("begin", 1)
        self.assertIn("the file is executable", out)

    def test_a_file_now_holding_a_secret_is_neither_shown_nor_saved(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.approve(1)
        self.replace(self.settings, '"b"', f'"{TOKEN}"')
        code, out, err = self.run_script("begin", "1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"{self.settings}: holds text that looks like a secret", err)
        self.assertNotIn(VALUE, err)
        self.assertEqual(self.saved(), [])

    def test_a_file_since_replaced_by_a_link_to_a_key_file_is_refused(self):
        path = self.write(".claude/skunkworks/x.txt", "a\n")
        self.planned("edit", path, old="a", new="b")
        self.approve(1)
        path.unlink()
        path.symlink_to(self.write("keys/site.pem", f"a\n{VALUE}\n"))
        code, out, err = self.run_script("begin", "1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn(f"{path}: named like a credential file", err)
        self.assertNotIn(VALUE, err)
        self.assertNotIn(VALUE, "".join(p.read_text() for p in self.folder.rglob("*") if p.is_file()))
        self.assertEqual(self.record()["changes"][0]["state"], "planned")

    def test_one_change_to_a_file_at_a_time(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.planned("edit", self.settings, old='"b"', new='"d"')
        self.approve(2)
        self.assertIn("change 1 to the same target is begun", self.run_script("begin", "2")[2])

    def test_an_earlier_change_no_longer_in_place_stops(self):
        self.edited(self.settings, '"a"', '"c"')
        self.planned("edit", self.settings, old='"b"', new='"d"')
        self.approve(2)
        self.replace(self.settings, '"c"', '"z"')
        out = self.stops("begin", 2)
        self.assertIn("change 1", out)
        self.assertIn('-    "c",\n+    "z",\n', out)

    def test_an_edit_since_the_last_change_is_shown(self):
        self.edited(self.settings, '"a"', '"c"')
        self.replace(self.settings, '"b"', '"z"')
        self.planned("executable", self.settings, executable=True)
        self.approve(2)
        out = self.ok("begin", 2)
        self.assertIn("other differences since the last `end`", out)
        self.assertIn('-    "b"\n+    "z"\n', out)


class End(Case):
    def test_a_change_must_be_begun_and_end_can_be_repeated(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.assertIn("change 1: not begun", self.run_script("end", "1")[2])
        self.approve(1)
        self.ok("begin", 1)
        self.replace(self.settings, '"a"', '"c"')
        self.assertEqual(self.ok("end", 1), f"change 1 made: edit at {self.settings}\n")
        self.assertEqual(self.ok("end", 1), "change 1 already made\n")
        self.assertIn("already made", self.run_script("begin", "1")[2])

    def test_a_change_not_in_place_is_never_accepted(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.replace(self.settings, '"a"', '"z"')
        for flags in ((), ("--keep-others",)):
            with self.subTest(flags=flags):
                out = self.stops("end", 1, *flags)
                self.assertIn("change 1", out)
                self.assertIn("not in place", out)
                self.assertIn('-    "c",\n+    "z",\n', out)
                self.assertEqual(self.record()["changes"][0]["state"], "begun")

    def test_another_difference_stops_until_it_is_put_back(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.settings.write_text(SETTINGS.replace('"a"', '"c"').replace('"b"', '"z\u202e"'))
        out = self.stops("end", 1)
        self.assertIn('-    "b"\n+    "z\\u202e"\n', out)
        self.assertNotIn('-    "a"', out)
        self.replace(self.settings, '"z\u202e"', '"b"')
        self.ok("end", 1)
        self.assertNotIn("kept", self.record()["changes"][0])

    def test_another_difference_the_user_keeps_is_recorded(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.settings.write_text(SETTINGS.replace('"a"', '"c"').replace('"b"', '"z"'))
        self.ok("end", 1, "--keep-others")
        self.assertIn('-    "b"\n+    "z"\n', self.record()["changes"][0]["kept"])
        self.assertNotIn("other differences", self.ok("status"))

    def test_losing_an_earlier_change_is_never_accepted(self):
        self.edited(self.settings, '"a"', '"c"')
        self.begun("edit", self.settings, old='"b"', new='"d"')
        self.settings.write_text(SETTINGS.replace('"b"', '"d"'))
        self.assertIn("change 1", self.stops("end", 2, "--keep-others"))

    def test_json_that_no_longer_parses_names_the_saved_copy(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.settings.write_text(SETTINGS.replace('"a",', '"c"'))
        code, out, err = self.run_script("end", "1", "--keep-others")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("doesn't parse as JSON", err)
        self.assertIn(self.record()["targets"][str(self.settings)]["copy"], err)

    def test_the_executable_bit_is_checked(self):
        path = self.write(".claude/skunkworks/run.sh", "one\n")
        self.begun("edit", path, old="one", new="1", executable=True)
        self.replace(path, "one", "1")
        self.assertIn("-(executable)\n+(not executable)\n", self.stops("end", 1))
        path.chmod(0o755)
        self.ok("end", 1)

    def test_a_server_stored_in_another_form_stops(self):
        self.begun("mcp", name="gh", scope="user", before=None, after={"command": "a"})
        self.write(".claude.json", json.dumps({"mcpServers": {"gh": {"command": "a", "type": "stdio"}}}))
        self.assertIn('+  "type": "stdio"\n', self.stops("end", 1))
        self.write(".claude.json", json.dumps({"mcpServers": {"gh": {"command": "a"}}}))
        self.ok("end", 1)


class Resume(Case):
    def test_killed_after_saving_the_copy_and_before_writing_the_state(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.approve(1)
        changes = self.folder / "local-config/changes.json"
        planned = changes.read_text()
        self.ok("begin", 1)
        changes.write_text(planned)
        self.replace(self.settings, '"b"', '"z"')
        self.ok("begin", 1)
        self.assertEqual(self.saved(), [SETTINGS])
        self.replace(self.settings, '"a"', '"c"')
        self.ok("end", 1)

    def test_killed_before_the_edit(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.replace(self.settings, '"b"', '"z"')
        self.assertIn('+    "z"\n', self.ok("begin", 1))
        self.replace(self.settings, '"a"', '"c"')
        self.assertIn('+    "z"\n', self.stops("end", 1))
        self.assertEqual(self.saved(), [SETTINGS])

    def test_killed_between_the_edit_and_end(self):
        self.begun("edit", self.settings, old='"a"', new='"a",\n    "c"')
        self.replace(self.settings, '"a"', '"a",\n    "c"')
        self.assertEqual(self.ok("begin", 1), "change 1 is already in place: run `end`\n")
        self.ok("end", 1)
        self.assertEqual(self.saved(), [SETTINGS])


class Status(Case):
    def change_id(self):
        return re.match(r"change id ([0-9a-f]{40})\n", self.ok("status")).group(1)

    def test_other_differences_are_listed_and_leave_the_change_id_alone(self):
        self.edited(self.settings, '"a"', '"c"')
        before = self.change_id()
        self.assertEqual(self.ok("status"), f"change id {before}\nchanges made and in place: 1\n")
        self.replace(self.settings, '"b"', '"z"')
        self.assertEqual(self.change_id(), before)
        out = self.ok("status")
        self.assertIn(f"other differences since the last `end`:\n{self.settings}:\n", out)
        self.assertIn('-    "b"\n+    "z"\n', out)

    def test_a_change_gone_from_the_file_stops_with_the_difference(self):
        self.edited(self.settings, '"a"', '"c"')
        self.replace(self.settings, '"c"', '"a"')
        out = self.stops("status")
        self.assertIn(f"stopped: change 1 at {self.settings}: no longer in place", out)
        self.assertIn('-    "c",\n+    "a",\n', out)
        self.assertNotIn("change id", out)

    def test_a_later_change_may_replace_an_earlier_ones_text(self):
        self.edited(self.settings, '"a"', '"c"')
        self.edited(self.settings, '"c"', '"d"')
        self.assertIn("in place: 2\n", self.ok("status"))

    def test_a_begun_change_stops(self):
        self.edited(self.settings, '"a"', '"c"')
        self.begun("edit", self.settings, old='"b"', new='"d"')
        self.replace(self.settings, '"b"', '"d"')
        self.assertIn("change 2 at", self.stops("status"))

    def test_nothing_made(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.assertEqual(self.ok("status"), "no changes made\n")

    def test_a_change_made_out_of_turn_comes_after_those_already_made(self):
        self.planned("edit", self.settings, old='"a"', new='"c"')
        self.edited(self.settings, '"b"', '"d"')
        first = self.change_id()
        self.approve(1)
        self.ok("begin", 1)
        self.replace(self.settings, '"a"', '"c"')
        self.ok("end", 1)
        changes = self.record()["changes"]
        self.assertEqual([c["n"] for c in changes], [2, 1])
        self.assertEqual(local_config.change_id(changes[:1]), first)

    def test_the_change_id_covers_exactly_the_changes(self):
        path = str(self.settings)
        edit = {"n": 1, "state": "made", "kind": "edit", "path": path, "old": "a", "new": "b", "executable": True}
        mcp = {"n": 2, "state": "made", "kind": "mcp", "name": "x", "scope": "user", "before": None, "after": {"a": 1, "b": 2}}
        same = [{**dict(reversed(edit.items())), "n": 7, "kept": "x"}, {**mcp, "after": {"b": 2, "a": 1}}]
        expected = local_config.change_id([edit, mcp])
        self.assertEqual(local_config.change_id(same), expected)
        link = self.home.parent / "link"
        link.symlink_to(self.home)
        with mock.patch.dict(os.environ, {"HOME": str(link)}):
            self.assertEqual(local_config.change_id([edit, mcp]), expected)
        self.assertEqual(local_config.change_id([{**edit, "path": str(link / ".claude/settings.json")}, mcp]), expected)
        others = [[mcp, edit], [edit]] + [[{**edit, **d}, mcp] for d in (
            {"kind": "create"}, {"path": path + "x"}, {"old": "x"}, {"new": "x"}, {"executable": False})] + [
            [edit, {**mcp, **d}] for d in ({"name": "y"}, {"scope": "local"}, {"before": {}}, {"after": None})]
        self.assertEqual(len({expected, *map(local_config.change_id, others)}), len(others) + 1)


class Review(Case):
    HOOK = "~/.claude/skunkworks/hook.py"

    def setUp(self):
        super().setUp()
        self.out = self.workspace / "reviews/p/001/1"

    def review(self):
        return self.ok("review", "--out", self.out)

    def change_id(self):
        return re.match(r"change id ([0-9a-f]{40})\n", self.ok("status")).group(1)

    def log(self, line):
        with (self.folder / "item.md").open("a") as f:
            f.write(f"- 2026-01-01: {line}\n")

    def written(self):
        return {str(p.relative_to(self.out)): p.read_bytes().decode() for p in self.out.rglob("*") if p.is_file()}

    def assert_nothing_written(self, code, out, err, *words):
        self.assertEqual(code, 1)
        for word in words:
            self.assertIn(str(word), out + err)
        self.assertFalse(self.out.exists())

    def created(self, path, text):
        n = self.begun("create", path, new=text)
        self.write(path[2:], text)
        self.ok("end", n)

    def test_a_first_review_covers_every_changed_file(self):
        self.edited(self.settings, '"a"', '"c"')
        self.edited(self.settings, '"b"', '"d"')
        self.created(self.HOOK, "pass\n")
        hook = self.home / self.HOOK[2:]
        self.assertEqual(self.review(), f"change id {self.change_id()}\nscope: all: 3 of 3 changes, 2 files\n")
        now = SETTINGS.replace('"a"', '"c"').replace('"b"', '"d"')
        self.assertEqual(self.written(), {
            "manifest.txt": f"{self.settings}\n{hook}\n",
            f"before{self.settings}": SETTINGS, f"after{self.settings}": now, f"after{hook}": "pass\n",
            "diff.txt": f"--- before: {self.settings}\n+++ after: {self.settings}\n@@ -1,6 +1,6 @@\n"
                        ' {\n   "allow": [\n-    "a",\n-    "b"\n+    "c",\n+    "d"\n   ]\n }\n\n'
                        f"--- before: {hook}\n+++ after: {hook}\n-(no file)\n+(not executable)\n@@ -0,0 +1 @@\n+pass\n"})

    def test_the_manifest_is_one_the_coverage_check_reads(self):
        self.edited(self.settings, '"a"', '"c"')
        self.created(self.HOOK, "pass\n")
        self.review()
        covered = self.write("covered.txt", f"{self.settings}\n")
        out = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/manifest.py"), "check",
                              str(self.out / "manifest.txt"), str(covered)], capture_output=True, text=True)
        self.assertEqual(out.stdout, f"coverage 1/2\nnot covered: {self.home / self.HOOK[2:]}\n")

    def test_a_deleted_file_has_no_after_copy(self):
        path = self.write(".claude/agents/x.md", "x\n")
        n = self.begun("delete", path, old="x\n")
        path.unlink()
        self.ok("end", n)
        self.review()
        self.assertEqual({p for p in self.written() if p.startswith(("before", "after"))}, {f"before{path}"})
        self.assertIn("-(not executable)\n+(no file)\n", self.written()["diff.txt"])

    def test_a_re_review_covers_only_the_changes_after_the_verdict(self):
        for verdict in ("passed", "failed: 1 blocking"):
            for length in (7, 40):
                with self.subTest(verdict=verdict, length=length):
                    self.doCleanups()
                    self.setUp()
                    self.created(self.HOOK, "pass\n")
                    self.edited(self.settings, '"a"', '"c"')
                    named = self.change_id()[:length]
                    self.log(f"review: {verdict} @{named} · coverage 2/2")
                    self.edited(self.settings, '"b"', '"d"')
                    self.assertEqual(self.review(), f"change id {self.change_id()}\n"
                                                    f"scope: after the verdict @{named}: 1 of 3 changes, 1 files\n")
                    written = self.written()
                    self.assertEqual(written["manifest.txt"], f"{self.settings}\n")
                    self.assertEqual(written[f"before{self.settings}"], SETTINGS.replace('"a"', '"c"'))
                    self.assertNotIn('"a"', written["diff.txt"])

    def test_an_incomplete_verdict_does_not_narrow_the_scope(self):
        self.edited(self.settings, '"a"', '"c"')
        self.log(f"review: failed: 1 blocking @{self.change_id()} · coverage 1/1")
        self.edited(self.settings, '"b"', '"d"')
        self.log(f"review: incomplete @{self.change_id()} · coverage 0/1")
        self.assertIn(": 1 of 2 changes", self.review())

    def test_a_verdict_naming_no_state_of_the_item_leaves_everything_to_review(self):
        self.edited(self.settings, '"a"', '"c"')
        self.log("review: passed @abcdef1 · coverage 1/1")
        self.assertIn("scope: all, since the last verdict's id abcdef1 isn't one of this item's: 1 of 1 changes",
                      self.review())
        self.assertEqual(self.written()[f"before{self.settings}"], SETTINGS)

    def test_someone_elses_edit_is_on_both_sides(self):
        self.edited(self.settings, '"a"', '"c"')
        self.replace(self.settings, '"b"', '"theirs"')
        self.review()
        written = self.written()
        self.assertEqual(written[f"before{self.settings}"], SETTINGS.replace('"b"', '"theirs"'))
        self.assertEqual(written[f"after{self.settings}"], self.settings.read_text())
        self.assertEqual(re.findall(r"^[-+] .*", written["diff.txt"], re.M), ['-    "a",', '+    "c",'])

    def test_a_changed_executable_bit_is_in_the_diff(self):
        hook = self.write(self.HOOK[2:], "pass\n")
        n = self.begun("executable", hook, executable=True)
        hook.chmod(0o755)
        self.ok("end", n)
        self.review()
        self.assertEqual(self.written()["diff.txt"],
                         f"--- before: {hook}\n+++ after: {hook}\n-(not executable)\n+(executable)\n")

    def test_a_target_put_back_by_a_later_change_is_still_covered(self):
        self.edited(self.settings, '"a"', '"c"')
        self.edited(self.settings, '"c"', '"a"')
        self.review()
        self.assertEqual(self.written()["manifest.txt"], f"{self.settings}\n")
        self.assertIn("(no net change)\n", self.written()["diff.txt"])

    def test_only_the_servers_entry_is_written(self):
        old, new = {"command": "x"}, {"command": "y"}
        servers = {"mcpServers": {"gh": old, "other": {"env": {"K": VALUE}}}, "account": VALUE}
        path = self.write(".claude.json", json.dumps(servers))
        n = self.begun("mcp", name="gh", scope="user", before=old, after=new)
        servers["mcpServers"]["gh"] = new
        path.write_text(json.dumps(servers))
        self.ok("end", n)
        self.review()
        name = "mcp/user/gh.json"
        self.assertEqual(self.written(), {
            "manifest.txt": f"{name}\n", f"before/{name}": '{\n  "command": "x"\n}\n',
            f"after/{name}": '{\n  "command": "y"\n}\n',
            "diff.txt": f'--- before: {name}\n+++ after: {name}\n@@ -1,3 +1,3 @@\n {{\n-  "command": "x"\n'
                        '+  "command": "y"\n }\n'})

    def test_it_stops_when_there_is_nothing_sound_to_review(self):
        def review():
            return self.run_script("review", "--out", str(self.out))
        self.assert_nothing_written(*review(), "no changes made")
        self.edited(self.settings, '"a"', '"c"')
        named = self.change_id()
        n = self.begun("edit", self.settings, old='"b"', new='"d"')
        self.assert_nothing_written(*review(), f"change {n} at {self.settings}: begun, not made")
        self.ok("drop", n)
        self.log(f"review: passed @{named} · coverage 1/1")
        self.assert_nothing_written(*review(), f"no change since the verdict @{named}")
        self.created(self.HOOK, "pass\n")
        self.replace(self.settings, '"c"', '"a"')
        self.assert_nothing_written(*review(), "change 1 at", "no longer in place", '-    "c",\n+    "a",\n')

    def test_a_secret_on_either_side_is_refused(self):
        hook = self.write(self.HOOK[2:], "a = 1\nb = 1\n")
        self.edited(self.settings, '"a"', '"c"')
        self.edited(hook, "a = 1", "a = 2")
        hook.write_text(f"a = 2\nb = '{TOKEN}'\n")
        result = self.run_script("review", "--out", str(self.out))
        self.assert_nothing_written(*result, hook, "looks like a secret")
        self.assertNotIn(VALUE, "".join(result[1:]))

    def test_a_secret_only_the_reversed_change_brings_back_is_refused(self):
        hook = self.write(self.HOOK[2:], "token 1\n")
        self.edited(hook, "token", "count")
        hook.write_text(f"count = '{VALUE}'\n")
        result = self.run_script("review", "--out", str(self.out))
        self.assert_nothing_written(*result, hook, "before the change")
        self.assertNotIn(VALUE, "".join(result[1:]))

    def test_a_folder_that_holds_a_review_is_left_alone(self):
        self.edited(self.settings, '"a"', '"c"')
        self.review()
        written = self.written()
        self.edited(self.settings, '"b"', '"d"')
        code, out, err = self.run_script("review", "--out", str(self.out))
        self.assertEqual((code, out, err), (1, "", f"refused: {self.out}: already holds a review: give a new folder\n"))
        self.assertEqual(self.written(), written)

    def test_it_writes_private_files_and_only_in_the_folder(self):
        self.edited(self.settings, '"a"', '"c"')
        def others():
            return {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file() and self.out not in p.parents}
        before = others()
        self.review()
        self.assertEqual(others(), before)
        self.assertEqual([p.stat().st_mode & 0o777 for p in self.out.rglob("*") if p.is_file()], [0o600] * 4)


class Undo(Case):
    def follow(self, out):
        """Run each printed undo or restore command from the item's folder."""
        for command in re.findall(r"^(?:undo|to restore[^:]*): `(.*)`$", out, re.M):
            self.assertNotIn("claude mcp", command)
            subprocess.run(command, shell=True, cwd=self.folder, check=True, capture_output=True)

    def test_following_the_steps_removes_only_the_items_changes(self):
        run = self.write(".claude/skunkworks/run.sh", "one\r\ntwo\r\n3\r\n4\r\n5\r\n6", 0o700)
        gone = self.write(".claude/skunkworks/my gone.sh", "gone", 0o744)
        bit = self.write(".claude/skunkworks/bit.sh", "x\n", 0o744)
        new = self.home / ".claude/agents/new.md"
        new.parent.mkdir()
        before = self.live_files()
        self.edited(self.settings, '    "a",\n', '    "c",\n')
        self.edited(self.settings, '    "c",\n', '    "c",\n    "d",\n')
        self.edited(run, "one", "1")
        self.edited(run, "6", "six\n")
        n = self.begun("executable", bit, executable=False)
        bit.chmod(0o644)
        self.ok("end", n)
        n = self.begun("delete", gone, old="gone")
        gone.unlink()
        self.ok("end", n)
        n = self.begun("create", new, new="x\n")
        new.write_text("x\n")
        self.ok("end", n)
        self.replace(self.settings, '"b"', '"theirs"')
        made = self.live_files()
        out = self.ok("undo")
        self.assertEqual(self.live_files(), made)
        self.follow(out)
        before[self.settings] = (SETTINGS.replace('"b"', '"theirs"').encode(), before[self.settings][1])
        self.assertEqual(self.live_files(), before)

    def test_each_file_names_its_saved_copy(self):
        self.edited(self.settings, '"a"', '"c"')
        copy = self.record()["targets"][str(self.settings)]["copy"]
        self.assertEqual((self.folder / copy).read_text(), SETTINGS)
        out = self.ok("undo")
        self.assertIn(f"{self.settings}\nsaved copy: {copy} (mode 644)\nundo: `patch ", out)
        self.assertNotIn(str(self.folder), out)

    def test_a_step_still_works_after_an_edit_nearby_and_leaves_no_backup(self):
        before = self.live_files()
        self.edited(self.settings, '"a"', '"c"')
        out = self.ok("undo")
        self.replace(self.settings, "\n}\n", "\n} \n")
        self.follow(out)
        before[self.settings] = (SETTINGS.replace("\n}\n", "\n} \n").encode(), before[self.settings][1])
        self.assertEqual(self.live_files(), before)

    def test_a_deleted_file_comes_back_with_an_edit_made_before_the_delete(self):
        path = self.write(".claude/skunkworks/x", "one\ntwo\n")
        self.edited(path, "one", "1")
        self.replace(path, "two", "theirs")
        n = self.begun("delete", path, old="1\ntheirs\n")
        path.unlink()
        self.ok("end", n)
        self.follow(self.ok("undo"))
        self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), ("one\ntheirs\n", 0o644))

    def test_a_change_in_place_but_not_ended_is_undone(self):
        self.begun("edit", self.settings, old='"a"', new='"c"')
        self.assertEqual(self.ok("undo"), "nothing to undo\n")
        self.replace(self.settings, '"a"', '"c"')
        self.follow(self.ok("undo"))
        self.assertEqual(self.settings.read_text(), SETTINGS)

    def test_an_earlier_change_is_undone_after_a_later_one_is_dropped_with_its_difference_kept(self):
        path = self.write(".claude/skunkworks/run.sh", "one\ntwo\n")
        self.edited(path, "one", "1")
        n = self.begun("edit", path, old="two", new="2", executable=True)
        self.replace(path, "two", "2")
        self.ok("drop", n, "--keep-others")
        out = self.ok("status")
        self.assertIn("in place: 1\n", out)
        self.assertIn("-two\n+2\n", out)
        self.follow(self.ok("undo"))
        self.assertEqual(path.read_text(), "one\n2\n")

    def test_a_replacement_for_a_dropped_change_keeps_the_copy_from_before_the_item(self):
        n = self.begun("edit", self.settings, old='"a"', new='"c"')
        self.replace(self.settings, '"b"', '"theirs"')
        self.ok("drop", n, "--keep-others")
        self.edited(self.settings, '"a"', '"d"')
        self.assertEqual(self.saved(), [SETTINGS])
        out = self.ok("undo")
        self.assertIn(f"saved copy: {self.record()['targets'][str(self.settings)]['copy']} (mode 644)\n", out)
        self.follow(out)
        self.assertEqual(self.settings.read_text(), SETTINGS.replace('"b"', '"theirs"'))

    def test_server_commands_are_shown_not_run(self):
        a, b = {"command": "a"}, {"command": "b"}
        for scope, before, after, command in (
                ("user", None, a, "claude mcp remove --scope user gh"),
                ("user", a, None, "claude mcp add-json --scope user gh '{\"command\": \"a\"}'"),
                ("local", a, b, f"cd {self.checkout} && claude mcp remove --scope local gh && "
                                "claude mcp add-json --scope local gh '{\"command\": \"a\"}'")):
            with self.subTest(scope=scope, before=before, after=after):
                def servers(entry):
                    entries = {"mcpServers": {"gh": entry} if entry else {}}
                    return json.dumps(entries if scope == "user" else {"projects": {str(self.checkout): entries}})
                self.write(".claude.json", servers(before))
                n = self.begun("mcp", name="gh", scope=scope, before=before, after=after)
                live = self.write(".claude.json", servers(after))
                self.ok("end", n)
                self.assertIn(f"undo: `{command}`\n", self.ok("undo"))
                self.assertEqual(live.read_text(), servers(after))
                shutil.rmtree(self.folder / "local-config")

    def test_a_file_now_holding_a_secret_gets_restore_steps_and_the_others_their_own(self):
        self.edited(self.settings, '"a"', '"c"')
        self.edited(self.project_settings, '"a"', '"c"')
        self.replace(self.settings, '"b"', f'"{TOKEN}"')
        out = self.stops("undo")
        copy = self.record()["targets"][str(self.settings)]["copy"]
        self.assertIn(f"{self.settings}\nsaved copy: {copy} (mode 644)\nrefused: {self.settings}: holds text", out)
        self.assertIn(f"`cp {copy} {self.settings} && chmod 644 {self.settings}`", out)
        self.assertNotIn(VALUE, out)
        self.assertEqual(len(list((self.folder / "local-config/undo").iterdir())), 1)
        self.follow(out)
        self.assertEqual((self.settings.read_text(), self.project_settings.read_text()), (SETTINGS, SETTINGS))

    def test_a_secret_only_the_undo_would_bring_back_gets_restore_steps(self):
        hook = self.write(".claude/skunkworks/x.py", "token 1\n")
        self.edited(hook, "token", "count")
        self.edited(self.settings, '"a"', '"c"')
        hook.write_text(f"count = '{VALUE}'\n")
        out = self.stops("undo")
        copy = self.record()["targets"][str(hook)]["copy"]
        self.assertIn(f"refused: {hook}: holds text", out)
        self.assertIn(f"`cp {copy} {hook} && chmod 644 {hook}`", out)
        self.assertNotIn(VALUE, out)
        undo = [p.name for p in (self.folder / "local-config/undo").iterdir()]
        self.assertEqual([name.endswith("-settings.json.patch") for name in undo], [True])
        self.assertNotIn(VALUE, "".join(p.read_text() for p in self.folder.rglob("*") if p.is_file()))
        self.follow(out)
        self.assertEqual((hook.read_text(), self.settings.read_text()), ("token 1\n", SETTINGS))

    def test_a_change_no_longer_in_place_gets_restore_steps(self):
        self.edited(self.settings, '"a"', '"c"')
        self.replace(self.settings, '"c"', '"z"')
        out = self.stops("undo")
        self.assertIn('-    "c",\n+    "z",\n', out)
        self.assertFalse((self.folder / "local-config/undo").exists())
        self.follow(out)
        self.assertEqual(self.settings.read_text(), SETTINGS)

    def test_a_created_file_edited_since_is_removed_to_restore(self):
        path = self.home / ".claude/agents/my new.md"
        path.parent.mkdir()
        n = self.begun("create", path, new="x\n")
        path.write_text("x\n")
        self.ok("end", n)
        path.write_text("theirs\n")
        out = self.stops("undo")
        self.assertIn(f"\nbefore the item: no such file\nstopped: change {n} at ", out)
        self.assertIn(f"edits: `rm '{path}'`\n", out)
        self.follow(out)
        self.assertFalse(path.exists())

    def test_a_target_gone_since_is_restored_only_if_the_item_did_not_add_it(self):
        entry = {"command": "a"}
        new = self.home / ".claude/agents/new.md"
        new.parent.mkdir()
        n = self.begun("create", new, new="x\n")
        new.write_text("x\n")
        self.ok("end", n)
        self.edited(self.settings, '"a"', '"c"')
        n = self.begun("mcp", name="gh", scope="user", before=None, after=entry)
        self.write(".claude.json", json.dumps({"mcpServers": {"gh": entry}}))
        self.ok("end", n)
        for path in (new, self.settings, self.home / ".claude.json"):
            path.unlink()
        out = self.stops("undo")
        copy = self.record()["targets"][str(self.settings)]["copy"]
        self.assertEqual(re.findall(r"^to restore.*edits: (.*)$", out, re.M), [
            "nothing to do, it's gone", f"`cp {copy} {self.settings} && chmod 644 {self.settings}`",
            "nothing to do, it's gone"])
        self.follow(out)
        self.assertEqual(self.settings.read_text(), SETTINGS)
        self.assertFalse(new.exists())

    def test_a_server_changed_since_gets_the_commands_that_restore_its_entry(self):
        a, b, theirs = {"command": "a"}, {"command": "b"}, {"command": "z"}
        remove, add = "claude mcp remove --scope user gh", "claude mcp add-json --scope user gh '{\"command\": \"a\"}'"
        for before, now, expected in ((None, theirs, remove), (a, theirs, f"{remove} && {add}"), (a, None, add)):
            with self.subTest(before=before, now=now):
                def live(entry):
                    self.write(".claude.json", json.dumps({"mcpServers": {"gh": entry} if entry else {}}))
                live(before)
                n = self.begun("mcp", name="gh", scope="user", before=before, after=b)
                live(b)
                self.ok("end", n)
                live(now)
                self.assertIn(f"to restore, dropping everyone's later edits: `{expected}`\n", self.stops("undo"))
                shutil.rmtree(self.folder / "local-config")

    def test_everything_written_is_private(self):
        self.edited(self.settings, '"a"', '"c"')
        self.ok("undo")
        files = [p for p in (self.folder / "local-config").rglob("*") if p.is_file()]
        self.assertEqual([p.stat().st_mode & 0o777 for p in files], [0o600] * 3)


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
