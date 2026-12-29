import contextlib
import datetime
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import records  # noqa: E402
import reserve_id  # noqa: E402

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


    def test_table_read_from_the_first_exact_heading(self):
        table = lambda kind: f"\n| K | S | R | D | P |\n|---|---|---|---|---|\n| `{kind}` | session | `text` | 7 | x |\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "kinds.md"
            for text, found in ((f"## Record kinds{table('a')}## Record kinds{table('b')}", ["a"]),
                                (f"## Record kinds {table('a')}## Record kinds{table('b')}", ["b"]),
                                (f"<!--\n## Record kinds{table('a')}-->\n", ["a"]),
                                ("## Record kinds", [])):
                with self.subTest(text=text):
                    path.write_text(text)
                    self.assertEqual(list(records.kinds(path)), found)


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

    def scopes(self, prefix, now=NOW, registry=REGISTRY):
        return [r["scope"] for r in records.read(self.ws, prefix, registry=registry, now=now)]

    def loose_registry(self):
        path = self.ws / "kinds.md"
        path.write_text(REGISTRY.read_text() + "| `loose` | action | | 1 | a test reader |\n")
        return path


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

    def test_new_kind_needs_only_a_registry_row(self):
        registry = self.loose_registry()
        self.add(kind="loose", affects=[], attrs={}, until="2026-12-21", registry=registry)
        self.assertEqual([r["kind"] for r in records.read(self.ws, registry=registry, now=NOW)], ["loose"])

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

    def test_caller_at_refused(self):
        with self.assertRaises(TypeError):
            records.append(self.ws, at="2026-12-20T12:00:00.000000+00:00", scope="p", kind="note", text="hi",
                           affects=["p"], attrs={"k": 1}, registry=REGISTRY, now=NOW)
        self.assertFalse(self.file.exists())

    def test_compaction_failure_still_returns_at(self):
        expired = json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00"))
        self.file.write_text(expired + "\n")
        err = io.StringIO()
        with mock.patch.object(records.os, "replace", side_effect=OSError("disk")), contextlib.redirect_stderr(err):
            at = self.add()
        self.assertEqual(self.file.read_text().splitlines(),
                         [expired, json.dumps({"at": at, **VALID, "scope": "p/001"})])
        self.assertIn("compaction failed: disk", err.getvalue())

    def test_unbumpable_at_skipped(self):
        self.file.write_text(json.dumps(stored(at="9999-12-31T23:59:59.999999+00:00")) + "\n")
        self.assertEqual(self.add(), "2026-12-20T12:00:00.000000+00:00")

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

    def test_trailing_slash_in_prefix_ignored(self):
        for scope in ("p", "p/1", "pq"):
            self.add(scope=scope)
        self.assertEqual(self.scopes("p/"), ["p", "p/1"])

    def test_invalid_utf8_and_deeply_nested_lines(self):
        self.file.write_bytes(b"\xff\xfe\n" + b"[" * 100000 + b"\n")
        self.add()
        self.assertEqual(self.scopes(""), ["p/001"])

    def test_skips_last_line_without_newline(self):
        self.add()
        self.file.write_text(self.file.read_text().rstrip("\n"))
        self.assertEqual(self.scopes(""), [])

    def test_skips_unparseable_lines(self):
        self.file.write_text("not json\n[1]\n")
        self.add()
        self.assertEqual(self.scopes(""), ["p/001"])


def stored(**changes):
    return {"at": NOW.isoformat(timespec="microseconds"), **VALID, **changes}


class Expiry(Workspace):
    DAY = datetime.timedelta(days=1)
    MICRO = datetime.timedelta(microseconds=1)

    def test_retention_boundary(self):
        self.add()
        self.assertEqual(self.scopes("", NOW + 7 * self.DAY), ["p/001"])
        self.assertEqual(self.scopes("", NOW + 7 * self.DAY + self.MICRO), [])

    def test_each_kind_keeps_its_own_retention(self):
        registry = self.loose_registry()
        self.add(scope="loose", kind="loose", registry=registry)
        self.add(scope="note", registry=registry)
        self.assertEqual(self.scopes("", NOW + self.DAY, registry), ["loose", "note"])
        self.assertEqual(self.scopes("", NOW + self.DAY + self.MICRO, registry), ["note"])

    def test_until_lasts_to_the_end_of_its_utc_day(self):
        self.add(scope="today", until="2026-12-20")
        self.add(scope="tomorrow", until="2026-12-21")
        end_of_day = datetime.datetime(2026, 12, 20, 23, 59, 59, 999999, tzinfo=datetime.timezone.utc)
        self.assertEqual(self.scopes("", end_of_day), ["today", "tomorrow"])
        self.assertEqual(self.scopes("", end_of_day + self.MICRO), ["tomorrow"])
        east = datetime.timezone(datetime.timedelta(hours=5))
        self.assertEqual(self.scopes("", datetime.datetime(2026, 12, 21, 3, tzinfo=east)), ["today", "tomorrow"])

    def test_retention_expires_before_a_later_until(self):
        self.add(until="2027-06-01")
        self.assertEqual(self.scopes("", NOW + 7 * self.DAY + self.MICRO), [])

    def test_non_positive_or_infinite_retention_keeps(self):
        for retention in ("0", "-1", "inf", "1e400"):
            with self.subTest(retention=retention):
                registry = self.ws / "kinds.md"
                registry.write_text(REGISTRY.read_text().replace("| 7 |", f"| {retention} |"))
                self.file.unlink(missing_ok=True)
                self.add(registry=registry)
                self.assertEqual(self.scopes("", NOW + 3650 * self.DAY, registry), ["p/001"])

    def test_bad_lines_skipped(self):
        missing_at = stored(scope="missing-at")
        del missing_at["at"]
        lines = ["not json", "[1]", '"text"', json.dumps(missing_at),
                 json.dumps(stored(scope="naive-at", at="2026-12-20T12:00:00")),
                 json.dumps(stored(scope="bad-at", at="yesterday")),
                 json.dumps(stored(scope="unregistered", kind="other")),
                 json.dumps(stored(scope="invalid", text="")),
                 json.dumps(stored(scope="bad-until", until="soon")),
                 json.dumps(stored(scope="kept"))]
        self.file.write_text("\n".join(lines) + "\n")
        self.assertEqual(self.scopes(""), ["kept"])


class DefaultRegistry(Workspace):
    def setUp(self):
        super().setUp()
        (self.ws / "docs").mkdir()
        (self.ws / "docs/workspace.md").write_text(
            REGISTRY.read_text().replace("`note`", "`live`").replace("| 7 |", "| 1 |"))
        self.live = self.ws / "workspace"
        self.live.mkdir()

    def test_registry_comes_from_the_workspaces_repo(self):
        records.append(self.live, scope="p", kind="live", text="hi", affects=["p"], attrs={"k": 1}, now=NOW)
        self.assertEqual([r["kind"] for r in records.read(self.live, now=NOW)], ["live"])
        self.assertEqual(records.read(self.live, registry=REGISTRY, now=NOW), [])
        self.assertEqual(records.compact(self.live, now=NOW + 2 * Expiry.DAY), 1)

    def test_falls_back_to_this_checkout(self):
        self.assertEqual(records._registry(self.ws, None), records.REGISTRY)
        self.assertEqual(records._registry(self.live, REGISTRY), REGISTRY)


class Compaction(Workspace):
    def test_removes_exactly_the_expired_records_in_order(self):
        registry = self.loose_registry()
        self.add(scope="loose-old", kind="loose", registry=registry)
        self.add(scope="kept-1", registry=registry)
        self.add(scope="until-old", until="2026-12-20", registry=registry)
        self.add(scope="kept-2", until="2026-12-21", registry=registry)
        later = NOW + datetime.timedelta(days=1, hours=1)
        before = self.file.read_text().splitlines()
        self.assertEqual(records.compact(self.ws, registry, later), 2)
        self.assertEqual(self.file.read_text().splitlines(), [before[1], before[3]])
        self.assertEqual(self.scopes("", later, registry), ["kept-1", "kept-2"])

    def test_keeps_bad_lines_unchanged(self):
        bad = ["not json", "[1]", json.dumps(stored(at="2000-01-01T00:00:00")),
               json.dumps(stored(kind="other", at="2000-01-01T00:00:00.000000+00:00")),
               json.dumps(stored(text="", at="2000-01-01T00:00:00.000000+00:00"))]
        expired = json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00"))
        self.file.write_text("\n".join(bad[:2] + [expired] + bad[2:]) + "\n" + '{"trunc')
        records.compact(self.ws, REGISTRY, NOW)
        self.assertEqual(self.file.read_text(), "\n".join(bad) + "\n" + '{"trunc')

    def test_keeps_undecodable_and_deeply_nested_lines(self):
        bad = b"\xff\xfe\n" + b"[" * 100000 + b"\n"
        self.file.write_bytes(bad + json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00")).encode() + b"\n")
        self.assertEqual(records.compact(self.ws, REGISTRY, NOW), 1)
        self.assertEqual(self.file.read_bytes(), bad)

    def test_keeps_records_whose_retention_does_not_parse(self):
        registry = self.ws / "kinds.md"
        registry.write_text(REGISTRY.read_text().replace("| 7 |", "| a week |"))
        self.add(registry=registry)
        before = self.file.read_bytes()
        self.assertEqual(records.compact(self.ws, registry, NOW + datetime.timedelta(days=3650)), 0)
        self.assertEqual(self.file.read_bytes(), before)

    def test_append_compacts(self):
        self.add(scope="old")
        self.add(scope="new", now=NOW + datetime.timedelta(days=8))
        self.assertEqual([json.loads(line)["scope"] for line in self.file.read_text().splitlines()], ["new"])

    def test_at_still_increases_after_compaction_empties_the_file(self):
        first = self.add()
        records.compact(self.ws, REGISTRY, NOW + datetime.timedelta(days=8))
        self.assertEqual(self.file.read_text(), "")
        self.assertEqual(self.add(now=NOW - datetime.timedelta(days=1)), "2026-12-20T12:00:00.000001+00:00")
        self.assertGreater(self.add(now=NOW - datetime.timedelta(days=1)), first)

    def test_failed_replace_leaves_the_file_intact(self):
        self.add()
        before = self.file.read_bytes()
        with mock.patch.object(records.os, "replace", side_effect=OSError("disk")), self.assertRaises(OSError):
            records.compact(self.ws, REGISTRY, NOW + datetime.timedelta(days=8))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.ws.iterdir()), [".lock", "records.at", "records.jsonl"])

    def test_missing_workspace(self):
        with self.assertRaisesRegex(ValueError, "no workspace"):
            records.compact(self.ws / "missing", REGISTRY, NOW)


WORKER = """
import datetime, json, pathlib, sys
sys.path.insert(0, sys.argv[1])
import records
mode, ws, registry = sys.argv[2], pathlib.Path(sys.argv[3]), sys.argv[4]
utc = datetime.timezone.utc
if mode == "append":
    for i in range(int(sys.argv[6])):
        if i % 20 == 0:
            records.append(ws, scope="gone", kind="note", text="x", affects=["p"], attrs={"k": 1},
                           until=datetime.datetime.now(utc).date().isoformat(), registry=registry)
        records.append(ws, scope=f"p/{sys.argv[5]}/{i}", kind="note", text="x", affects=["p"], attrs={"k": 1},
                       registry=registry)
    sys.exit()
dropped = 0
while not (ws / "stop").exists():
    if mode == "compact":
        dropped += records.compact(ws, registry, datetime.datetime.now(utc) + datetime.timedelta(days=2))
        continue
    records.read(ws, registry=registry)
    data = (ws / "records.jsonl").read_bytes() if (ws / "records.jsonl").exists() else b""
    for line in data.split(b"\\n")[:-1]:
        try:
            assert "at" in json.loads(line)
        except (ValueError, AssertionError):
            sys.exit(f"partial line: {line!r}")
if mode == "compact":
    print(dropped)
"""


class Concurrency(Workspace):
    def test_concurrent_appends_keep_every_record_once_in_order(self):
        procs, count = 8, 200
        cmd = ["python3", "-I", "-c", WORKER, str(ROOT / "scripts")]
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        watchers = [subprocess.Popen([*cmd, mode, str(self.ws), str(REGISTRY)], **pipes)
                    for mode in ("read", "compact")]
        writers = [subprocess.Popen([*cmd, "append", str(self.ws), str(REGISTRY), str(n), str(count)], **pipes)
                   for n in range(procs)]
        try:
            writes = [w.communicate(timeout=300) + (w.returncode,) for w in writers]
            (self.ws / "stop").touch()
            watched = [w.communicate(timeout=60) + (w.returncode,) for w in watchers]
        finally:
            (self.ws / "stop").touch()
            for proc in watchers + writers:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
        self.assertEqual(writes + watched[:1], [(b"", b"", 0)] * (procs + 1))
        self.assertEqual((watched[1][1:], int(watched[1][0]) > 0), ((b"", 0), True))
        records.compact(self.ws, REGISTRY, datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2))
        data = self.file.read_text()
        self.assertTrue(data.endswith("\n"))
        lines = [json.loads(line) for line in data.splitlines()]
        self.assertEqual(sorted(r["scope"] for r in lines),
                         sorted(f"p/{n}/{i}" for n in range(procs) for i in range(count)))
        ats = [records._at(r["at"]) for r in lines]
        self.assertTrue(all(a < b for a, b in zip(ats, ats[1:])))


HOLDER = "import fcntl, sys; f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); sys.stdin.read()"


@contextlib.contextmanager
def lock_held_elsewhere(ws):
    proc = subprocess.Popen(["python3", "-I", "-c", HOLDER, str(ws / ".lock")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        proc.stdout.readline()
        yield proc
    finally:
        proc.stdin.close()
        proc.stdout.close()
        proc.wait(timeout=10)


def in_thread(fn):
    result = []

    def run():
        try:
            result.append(fn())
        except Exception as err:
            result.append(err)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


class LockWait(Workspace):
    def written(self):
        return [p.name for p in self.ws.iterdir() if p.name != ".lock"]

    def test_held_lock_with_a_wait_raises_and_writes_nothing(self):
        with lock_held_elsewhere(self.ws):
            thread, result = in_thread(lambda: self.add(lock_wait=0.1))
            thread.join(10)
        self.assertIsInstance(result[0], TimeoutError)
        self.assertEqual(self.written(), [])

    def test_held_lock_without_a_wait_blocks_until_released_then_writes(self):
        with lock_held_elsewhere(self.ws) as holder:
            thread, result = in_thread(self.add)
            thread.join(0.3)
            self.assertEqual((thread.is_alive(), self.written()), (True, []))
            holder.stdin.close()
            thread.join(10)
        self.assertEqual(result, ["2026-12-20T12:00:00.000000+00:00"])
        self.assertEqual(self.scopes(""), ["p/001"])

    def test_append_locked_writes_under_the_callers_lock(self):
        with reserve_id.workspace_lock(self.ws):
            thread, result = in_thread(lambda: records.append_locked(
                self.ws, scope="p/001", kind="note", text="hi", affects=["p/002"], attrs={"k": 1},
                registry=REGISTRY, now=NOW))
            thread.join(10)
            self.assertEqual(result, ["2026-12-20T12:00:00.000000+00:00"])
        self.assertEqual(self.scopes(""), ["p/001"])


class Cli(Workspace):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = records.main([*args, "--workspace", str(self.ws), "--registry", str(REGISTRY)])
        return code, out.getvalue(), err.getvalue()

    def test_append_prints_at_and_read_prints_json_lines(self):
        until = "9999-12-31"
        code, at, _ = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi",
                                   "--affects", "p/2", "p/3", "--until", until, "--attrs", '{"k": 1}')
        self.assertEqual(code, 0)
        self.assertEqual(self.run_cli("read", "--prefix", "p"), (0, json.dumps(
            {"at": at.strip(), "scope": "p/1", "kind": "note", "text": "hi", "affects": ["p/2", "p/3"],
             "until": until, "attrs": {"k": 1}}) + "\n", ""))

    def test_read_drops_expired_and_bad_lines(self):
        self.file.write_text("not json\n" + json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00")) + "\n"
                             + json.dumps(stored(kind="other")) + "\n")
        at = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi", "--affects", "p",
                          "--attrs", '{"k": 1}')[1].strip()
        self.assertEqual([json.loads(line)["at"] for line in self.run_cli("read")[1].splitlines()], [at])

    def test_caller_at_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as exit, contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi", "--affects", "p",
                         "--attrs", '{"k": 1}', "--at", "2026-12-20T12:00:00.000000+00:00")
        self.assertEqual(exit.exception.code, 2)
        self.assertFalse(self.file.exists())

    def test_compaction_failure_after_append_still_prints_at(self):
        self.file.write_text(json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00")) + "\n")
        with mock.patch.object(records.os, "replace", side_effect=OSError("disk")):
            code, at, err = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi",
                                         "--affects", "p", "--attrs", '{"k": 1}')
        self.assertEqual((code, len(self.file.read_text().splitlines())), (0, 2))
        self.assertEqual(json.loads(self.file.read_text().splitlines()[1])["at"], at.strip())
        self.assertIn("compaction failed: disk", err)

    def test_compact(self):
        self.file.write_text(json.dumps(stored(at="2000-01-01T00:00:00.000000+00:00")) + "\n")
        self.assertEqual(self.run_cli("compact"), (0, "", ""))
        self.assertEqual(self.file.read_text(), "")

    def test_default_workspace(self):
        self.add(now=datetime.datetime.now(datetime.timezone.utc))
        out = io.StringIO()
        with mock.patch.object(board, "find_workspace", return_value=self.ws), contextlib.redirect_stdout(out):
            self.assertEqual(records.main(["read", "--registry", str(REGISTRY)]), 0)
        self.assertEqual(json.loads(out.getvalue())["scope"], "p/001")

    def test_refusal_exits_1(self):
        code, out, err = self.run_cli("append", "--scope", "p/1", "--kind", "other", "--text", "hi")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("kind: not registered", err)

    def test_lock_wait_passed_exits_1_writing_nothing(self):
        with lock_held_elsewhere(self.ws):
            proc = subprocess.run(
                ["python3", "-I", str(ROOT / "scripts/records.py"), "append", "--scope", "p/1", "--kind", "note",
                 "--text", "hi", "--affects", "p", "--attrs", '{"k": 1}', "--lock-wait", "0.1",
                 "--workspace", str(self.ws), "--registry", str(REGISTRY)],
                capture_output=True, text=True, timeout=10)
        self.assertEqual((proc.returncode, proc.stdout), (1, ""))
        self.assertIn("workspace lock busy", proc.stderr)
        self.assertEqual(sorted(p.name for p in self.ws.iterdir()), [".lock"])

    def test_missing_workspace_exits_1(self):
        self.ws = self.ws / "missing"
        code, _, err = self.run_cli("append", "--scope", "p/1", "--kind", "note", "--text", "hi",
                                    "--affects", "p", "--attrs", '{"k": 1}')
        self.assertEqual(code, 1)
        self.assertIn("no workspace", err)


ROW = "| `note` | session | `text`, `affects` | 7 | a test reader |"
HEAD = "## Record kinds\n\n| Kind | Scope level | Required fields | Retention (days) | Pick-up point |\n|---|---|---|---|---|\n"
LINE = json.dumps(stored())


class Lint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)

    def lint(self, registry=HEAD + ROW + "\n", lines=None, beside=None):
        (self.dir / "kinds.md").write_text(registry)
        if lines is None:
            return records.lint(self.dir / "kinds.md", [])
        fixture = self.dir / "fixture"
        fixture.mkdir(exist_ok=True)
        (fixture / "records.jsonl").write_text("".join(line + "\n" for line in lines))
        (fixture / "kinds.md").unlink(missing_ok=True)
        if beside is not None:
            (fixture / "kinds.md").write_text(beside)
        return records.lint(self.dir / "kinds.md", [fixture / "records.jsonl"])

    def test_repo_registry_and_fixtures_pass(self):
        self.assertEqual(records.lint(), [])

    def test_valid_registry_and_records_pass(self):
        self.assertEqual(self.lint(lines=[LINE]), [])
        self.assertEqual(self.lint(HEAD), [])

    def test_records_use_the_registry_beside_them_else_the_main_one(self):
        self.assertEqual(self.lint(HEAD, [LINE], beside=HEAD + ROW + "\n"), [])
        problems = self.lint(HEAD, [LINE])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(":1: kind: not registered: 'note'", problems[0])

    def test_bad_registry(self):
        cases = [
            ("no ## Record kinds section", "## Log vocabulary\n"),
            ("must start with", HEAD.replace("Pick-up point", "Pickup") + ROW + "\n"),
            ("must start with", HEAD.replace("|---|---|---|---|---|\n", "") + ROW + "\n"),
            ("row must have 5 cells", HEAD + "| `note` | session | `text` | 7 |\n"),
            ("empty name", HEAD + ROW.replace("`note`", "") + "\n"),
            ("listed twice", HEAD + ROW + "\n" + ROW + "\n"),
            ("scope level must be", HEAD + ROW.replace("session", "item") + "\n"),
            ("required fields must be from", HEAD + ROW.replace("`affects`", "`owner`") + "\n"),
            ("empty pick-up point", HEAD + ROW.replace("a test reader", "") + "\n"),
        ] + [("retention must be a positive number of days", HEAD + ROW.replace("| 7 |", f"| {r} |") + "\n")
             for r in ("0", "-1", "a week", "inf", "nan", "")]
        for expected, registry in cases:
            with self.subTest(registry=registry):
                problems = self.lint(registry)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(expected, problems[0])

    def test_bad_records(self):
        missing = stored()
        del missing["until"]
        cases = [
            ("not JSON", "not json"),
            ("fields must be exactly", json.dumps([1])),
            ("fields must be exactly", json.dumps(missing)),
            ("fields must be exactly", json.dumps(stored(extra=1))),
            ("at: must be", json.dumps(stored(at="2026-12-20T12:00:00.000000"))),
            ("at: must be", json.dumps(stored(at="2026-12-20T12:00:00+00:00"))),
            ("kind: not registered", json.dumps(stored(kind="other"))),
            ("note: required field empty: affects", json.dumps(stored(affects=[]))),
            ("until: must be", json.dumps(stored(until="soon"))),
        ]
        for expected, line in cases:
            with self.subTest(line=line):
                problems = self.lint(lines=[LINE, line])
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(":2: " + expected, problems[0])

    def test_at_cannot_be_required(self):
        problems = self.lint(HEAD + ROW.replace("`affects`", "`at`") + "\n")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("required fields must be from scope,", problems[0])

    def test_records_without_final_newline(self):
        self.lint(lines=[])
        path = self.dir / "fixture/records.jsonl"
        path.write_text(LINE)
        problems = records.lint(self.dir / "kinds.md", [path])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("no newline at the end", problems[0])

    def test_records_not_checked_against_a_broken_registry(self):
        problems = self.lint(HEAD, [LINE], beside=HEAD + ROW.replace("session", "item") + "\n")
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("scope level must be", problems[0])
        self.assertIn("not checked", problems[1])

    def test_cli_exit_codes(self):
        (self.dir / "bad.md").write_text(HEAD + ROW.replace("| 7 |", "| 0 |") + "\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(records.main(["lint"]), 0)
            with mock.patch.object(records, "ROOT", self.dir):
                self.assertEqual(records.main(["lint", "--registry", str(self.dir / "bad.md")]), 1)
        self.assertEqual(out.getvalue().splitlines()[0], "records lint: 0 problems")
        self.assertEqual(out.getvalue().splitlines()[-1], "records lint: 1 problems")

    def test_cli_lint_never_looks_for_the_workspace(self):
        with mock.patch.object(board, "find_workspace", side_effect=AssertionError("workspace read")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(records.main(["lint"]), 0)


class NoLiveWorkspace(unittest.TestCase):
    def test_module_passes_without_the_live_workspace(self):
        classes = (Kinds, Validate, Append, Read, Expiry, DefaultRegistry, Compaction, Cli, Lint)
        tests = unittest.TestSuite(t for cls in classes
                                   for t in unittest.defaultTestLoader.loadTestsFromTestCase(cls))
        result = unittest.TestResult()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(board, "find_workspace", return_value=pathlib.Path(tmp) / "missing"):
            tests.run(result)
        self.assertEqual((result.testsRun, result.errors, result.failures), (tests.countTestCases(), [], []))


if __name__ == "__main__":
    unittest.main()
