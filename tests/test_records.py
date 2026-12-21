import contextlib
import datetime
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import records  # noqa: E402

REGISTRY = ROOT / "tests/fixtures/records/kinds.md"
KINDS = records.kinds(REGISTRY)
NOW = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
VALID = {"scope": "p/001/deliver", "kind": "note", "text": "hi", "affects": ["p/002"], "until": None, "attrs": {"k": 1}}


def check(**changes):
    return records.validate({**VALID, **changes}, KINDS)


class Kinds(unittest.TestCase):
    def test_parses_registry_row(self):
        self.assertEqual(KINDS, {"note": {"level": "session", "required": ["text", "affects", "attrs"],
                                          "retention": "7", "pickup": "a test reader"}})


class Validate(unittest.TestCase):
    def test_valid_record_passes(self):
        self.assertIsNone(check())
        self.assertIsNone(check(until="2026-12-20", affects=["p/002", "q"]))

    def test_unregistered_kind_named(self):
        self.assertEqual(check(kind="other"), "kind: not registered: 'other'")
        self.assertEqual(check(kind=None), "kind: not registered: None")

    def test_empty_required_field_names_kind_and_field(self):
        for field, empty in (("text", None), ("text", ""), ("affects", []), ("attrs", {})):
            with self.subTest(field=field, empty=empty):
                self.assertEqual(check(**{field: empty}), f"note: required field empty: {field}")

    def test_wrong_type_names_field(self):
        cases = [("scope", ""), ("scope", "p//001"), ("scope", "/p"), ("scope", 1),
                 ("text", 5), ("affects", "p/002"), ("affects", ["p/"]),
                 ("until", "2026-13-01"), ("until", "20261220"), ("until", "2026-12-20T00:00"), ("until", 20261220),
                 ("attrs", ["k"])]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertEqual(check(**{field: value}).split(":")[0], field)

    def test_caller_supplied_at_refused(self):
        self.assertEqual(check(at="2026-12-20T00:00:00.000000+00:00"), "at: set by the helper, not the caller")



class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        self.file = self.ws / "records.jsonl"

    def add(self, scope="p/001", now=NOW, **fields):
        return records.append(self.ws, scope=scope, kind=fields.pop("kind", "note"), text=fields.pop("text", "hi"),
                              affects=fields.pop("affects", ["p/002"]), attrs=fields.pop("attrs", {"k": 1}),
                              registry=fields.pop("registry", REGISTRY), now=now, **fields)

    def scopes(self, prefix):
        return [r["scope"] for r in records.read(self.ws, prefix, registry=REGISTRY)]


class Append(Workspace):
    def test_writes_one_line_with_seven_fields_and_returns_at(self):
        at = records.append(self.ws, scope="p/001", kind="note", text="hi", affects=("p/002",), attrs={"k": 1},
                            registry=REGISTRY, now=NOW)
        self.assertEqual(at, "2026-12-20T12:00:00.000000+00:00")
        self.assertEqual(self.file.read_text().splitlines(), [json.dumps(
            {"at": at, "scope": "p/001", "kind": "note", "text": "hi", "affects": ["p/002"], "until": None,
             "attrs": {"k": 1}})])

    def test_optional_fields_stored_empty(self):
        records.append(self.ws, scope="p", kind="loose", text="hi", registry=self.loose_registry(), now=NOW)
        rec = json.loads(self.file.read_text())
        self.assertEqual((rec["affects"], rec["until"], rec["attrs"]), ([], None, {}))

    def loose_registry(self):
        path = self.ws / "kinds.md"
        path.write_text(REGISTRY.read_text() + "| `loose` | action | | 1 | a test reader |\n")
        return path

    def test_new_kind_needs_only_a_registry_row(self):
        registry = self.loose_registry()
        self.add(kind="loose", affects=[], attrs={}, until="2026-12-21", registry=registry)
        self.assertEqual([r["kind"] for r in records.read(self.ws, registry=registry)], ["loose"])

    def test_frozen_clock_still_increases(self):
        self.assertEqual([self.add(), self.add(), self.add()], [
            "2026-12-20T12:00:00.000000+00:00", "2026-12-20T12:00:00.000001+00:00",
            "2026-12-20T12:00:00.000002+00:00"])

    def test_backward_clock_still_increases(self):
        self.add()
        self.assertEqual(self.add(now=NOW - datetime.timedelta(hours=1)), "2026-12-20T12:00:00.000001+00:00")

    def test_mark_keeps_order_after_every_record_is_gone(self):
        self.add()
        self.file.unlink()
        self.assertEqual(self.add(now=NOW - datetime.timedelta(days=1)), "2026-12-20T12:00:00.000001+00:00")

    def test_stale_mark_loses_to_newest_record_in_file(self):
        self.add()
        (self.ws / "records.at").write_text("2026-01-01T00:00:00.000000+00:00\n")
        self.assertEqual(self.add(now=NOW - datetime.timedelta(days=1)), "2026-12-20T12:00:00.000001+00:00")

    def test_mark_ahead_of_file_wins(self):
        self.add()
        (self.ws / "records.at").write_text("2026-12-21T00:00:00.000000+00:00\n")
        self.assertEqual(self.add(), "2026-12-21T00:00:00.000001+00:00")

    def test_append_after_truncated_line_writes_its_own_line(self):
        self.file.write_text('{"at": "2026-12-20T12:00:00.000000+00:00", "sco')
        self.add(scope="p/9")
        lines = self.file.read_text().splitlines()
        self.assertEqual(lines[0], '{"at": "2026-12-20T12:00:00.000000+00:00", "sco')
        self.assertEqual(json.loads(lines[1])["scope"], "p/9")
        self.assertEqual(self.scopes(""), ["p/9"])

    def test_refusals_write_nothing(self):
        self.add()
        before = (self.file.read_bytes(), (self.ws / "records.at").read_bytes())
        for fields in ({"kind": "other"}, {"text": ""}, {"attrs": {}}, {"scope": "p//1"}, {"until": "tomorrow"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.add(**fields)
        self.assertEqual((self.file.read_bytes(), (self.ws / "records.at").read_bytes()), before)

    def test_missing_workspace(self):
        missing = self.ws / "missing"
        self.assertEqual(records.read(missing, registry=REGISTRY), [])
        with self.assertRaisesRegex(ValueError, "no workspace"):
            records.append(missing, scope="p", kind="note", text="hi", affects=["p"], attrs={"k": 1},
                           registry=REGISTRY, now=NOW)
        self.assertFalse(missing.exists())


class Read(Workspace):
    def test_prefix_matches_whole_segments_in_append_order(self):
        for scope in ("skunkworks/088/deliver/task-2", "skunkworks/08", "skunkworks/088", "other/1"):
            self.add(scope=scope)
        self.assertEqual(self.scopes("skunkworks/088"), ["skunkworks/088/deliver/task-2", "skunkworks/088"])
        self.assertEqual(self.scopes("skunkworks/08"), ["skunkworks/08"])
        self.assertEqual(self.scopes(""), ["skunkworks/088/deliver/task-2", "skunkworks/08", "skunkworks/088",
                                           "other/1"])

    def test_skips_last_line_without_newline(self):
        self.add()
        self.file.write_text(self.file.read_text().rstrip("\n"))
        self.assertEqual(self.scopes(""), [])

    def test_skips_unparseable_lines(self):
        self.file.write_text("not json\n[1]\n")
        self.add()
        self.assertEqual(self.scopes(""), ["p/001"])


class Cli(Workspace):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = records.main([*args, "--workspace", str(self.ws), "--registry", str(REGISTRY)])
        return code, out.getvalue(), err.getvalue()

    def test_append_prints_at_and_read_prints_json_lines(self):
        code, at, _ = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi",
                                   "--affects", "p/2", "p/3", "--until", "2026-12-21", "--attrs", '{"k": 1}')
        self.assertEqual(code, 0)
        self.assertEqual(self.run_cli("read", "--prefix", "p"), (0, json.dumps(
            {"at": at.strip(), "scope": "p/1", "kind": "note", "text": "hi", "affects": ["p/2", "p/3"],
             "until": "2026-12-21", "attrs": {"k": 1}}) + "\n", ""))

    def test_refusal_exits_1(self):
        code, out, err = self.run_cli("append", "--scope", "p/1", "--kind", "other", "--text", "hi")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("kind: not registered", err)

    def test_missing_workspace_exits_1(self):
        self.ws = self.ws / "missing"
        code, _, err = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi",
                                    "--affects", "p", "--attrs", '{"k": 1}')
        self.assertEqual(code, 1)
        self.assertIn("no workspace", err)


class NoLiveWorkspace(unittest.TestCase):
    def test_module_passes_without_the_live_workspace(self):
        tests = unittest.TestSuite(t for cls in (Kinds, Validate, Append, Read, Cli)
                                   for t in unittest.defaultTestLoader.loadTestsFromTestCase(cls))
        result = unittest.TestResult()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(board, "find_workspace", return_value=pathlib.Path(tmp) / "missing"):
            tests.run(result)
        self.assertEqual((result.testsRun, result.errors, result.failures), (tests.countTestCases(), [], []))


if __name__ == "__main__":
    unittest.main()
