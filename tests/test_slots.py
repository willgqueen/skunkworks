import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import slots  # noqa: E402

SCRIPT = ROOT / "scripts/slots.py"
TEMPLATE = (ROOT / "templates/workspace/grant.md").read_text()
COMMENT = "<!-- The owning session: <session id>, or <session id> (<name>); written by grant.py owner set. -->"
NAME = "sk-1 · 155 deliver"


def run(ws, *args, sid=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    return subprocess.run(["python3", "-I", str(SCRIPT), *args, "--workspace", str(ws)], capture_output=True,
                          text=True, env={**env, "CLAUDE_CODE_SESSION_ID": sid} if sid is not None else env)


def row(grant="g", owner="hq", project="skunkworks", number=1, **extra):
    return {"project": project, "number": number, "name": f"sk-{number} · 155 deliver", "item": "skunkworks/155",
            "owner": {"id": owner, "name": "hq one"}, "grant": grant, "listed": True, "replaced": False,
            "ending": False, **extra}


class SlotsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()
        self.grant("g", "2026-12-27 10:00", "hq (hq one)")

    def grant(self, stem, start, owner=None, ended=False):
        text = TEMPLATE.replace("{{words}}", "keep going").replace("{{start}}", start) \
            .replace("{{project}}", "skunkworks").replace("{{waives}}", "no")
        if owner:
            text = text.replace(COMMENT, f"{COMMENT}\n{owner}")
        (self.ws / f"grants/{stem}.md").write_text(text + ("\nended: 2026-12-27 12:00: run stop\n" if ended else ""))

    def end_grant(self, stem="g"):
        p = self.ws / f"grants/{stem}.md"
        p.write_text(p.read_text() + "\nended: 2026-12-27 12:00: run stop\n")

    def record(self, rows=None, relaunches=None, renames="on"):
        if rows is not None:
            slots.path(self.ws).write_text(json.dumps({"rows": rows, "relaunches": relaunches or {},
                                                       "renames": renames}))
        return json.loads(slots.path(self.ws).read_text())

    def add(self, listing, *args, sid="hq", **kw):
        lists = iter(listing) if isinstance(listing, tuple) else None
        return slots.add(self.ws, sid, NAME, "skunkworks/155", *args, wait=kw.pop("wait", 0),
                         listing=(lambda: next(lists)) if lists else (lambda: listing),
                         sleep=lambda s: None, **kw)


class Names(SlotsCase):
    def test_names(self):
        self.assertEqual(slots.slot_name("skunkworks", 2, "132", "define"), "sk-2 · 132 define")
        self.assertEqual(slots.slot_name("other", 1, "012", "discover"), "other-1 · 012 discover")
        self.assertEqual(slots.number("skunkworks", "sk-12 · 132 define"), 12)
        for project, name in (("skunkworks", "other-1 · 012 discover"), ("skunkworks", "sk-0 · 1 a"),
                              ("skunkworks", "sk-1 132 define"), ("other", "sk-1 · 012 discover")):
            with self.subTest(name=name):
                self.assertIsNone(slots.number(project, name))

    def test_lowest_number_free_among_live_rows(self):
        record = {"rows": {"a": row(number=1), "b": row(number=3), "c": row(number=2, replaced=True),
                           "d": row(number=4, ending=True), "e": row(project="other", number=5)}}
        self.assertEqual(slots.free_number(record, "skunkworks"), 2)
        record["rows"]["c"]["replaced"] = False
        self.assertEqual(slots.free_number(record, "skunkworks"), 5)
        self.assertEqual(slots.free_number(record, "other"), 1)
        self.assertEqual(slots.free_number({"rows": {}}, "skunkworks"), 1)

    def test_launch_wait_from_criteria(self):
        self.assertEqual(slots.numbers(), {"launch wait": 30})
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a launched slot must list within **2.5** seconds (launch wait).\n")
        self.assertEqual(slots.numbers(crit), {"launch wait": 2.5})
        crit.write_text("- **Sessions:** within **9** seconds (launch wait).\n")
        self.assertEqual(slots.numbers(crit), {"launch wait": 30})
        self.assertEqual(slots.numbers(self.ws / "missing.md"), {"launch wait": 30})


class Add(SlotsCase):
    def test_listed_records_the_row(self):
        listing = ([], [{"name": "other", "sessionId": "x"}], [{"name": NAME, "sessionId": "new", "state": "working"}])
        self.assertEqual(self.add(listing, wait=5), "new")
        self.assertEqual(self.record(), {"rows": {"new": row()}, "relaunches": {}, "renames": "on"})

    def test_cli_prints_the_id_or_not_listed(self):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "hq"}
        for listing, code, out in (([{"name": NAME, "sessionId": "new"}], 0, "new\n"), ([], 4, "not listed\n")):
            with self.subTest(out=out), mock.patch.dict(os.environ, env), \
                    mock.patch.object(slots.sessions, "agents", return_value=listing), \
                    mock.patch.object(slots, "numbers", return_value={"launch wait": 0}), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(slots.main(["add", NAME, "skunkworks/155", "--workspace", str(self.ws)]), code)
                self.assertEqual(stdout.getvalue(), out)

    def test_not_listed_records_no_row(self):
        for listing in ([], None, {"name": NAME, "sessionId": "new"}, [NAME], [{"name": NAME}],
                        [{"name": NAME, "sessionId": "-bad"}], [{"name": "sk-1", "sessionId": "new"}]):
            with self.subTest(listing=listing):
                self.assertIsNone(self.add(listing))
                self.assertFalse(slots.path(self.ws).exists())

    def test_waits_the_launch_wait(self):
        now, naps, calls = [0], [], []

        def sleep(s):
            naps.append(s)
            now[0] += s
        self.assertIsNone(slots.add(self.ws, "hq", NAME, "skunkworks/155", listing=lambda: calls.append(1) or [],
                                    wait=2.5, sleep=sleep, clock=lambda: now[0]))
        self.assertEqual((naps, len(calls)), ([1, 1, 0.5], 4))

    def test_known_sid_skipped(self):
        self.record({"old": row(name=NAME)})
        self.assertIsNone(self.add([{"name": NAME, "sessionId": "old"}]))
        self.assertEqual(set(self.record()["rows"]), {"old"})
        self.assertEqual(self.add([{"name": NAME, "sessionId": "old"}, {"name": NAME, "sessionId": "new"}]), "new")
        self.assertEqual(set(self.record()["rows"]), {"old", "new"})

    def test_replaces_counts_the_attempt_listed_or_not(self):
        self.record({"old": row()})
        self.assertIsNone(self.add([], replaces="old"))
        self.assertEqual(len(self.record()["relaunches"]["skunkworks/1"]), 1)
        self.assertFalse(self.record()["rows"]["old"]["replaced"])
        self.assertEqual(self.add([{"name": NAME, "sessionId": "new"}], replaces="old"), "new")
        record = self.record()
        self.assertEqual(len(record["relaunches"]["skunkworks/1"]), 2)
        self.assertTrue(record["rows"]["old"]["replaced"])
        self.assertEqual(record["rows"]["new"], row())

    def test_renames_count_nothing(self):
        self.record({"old": row()})
        self.assertEqual(self.add([{"name": NAME, "sessionId": "new"}], renames="old"), "new")
        record = self.record()
        self.assertEqual(record["relaunches"], {})
        self.assertFalse(record["rows"]["old"]["replaced"])
        self.assertIn("new", record["rows"])

    def test_bad_arguments_exit_2(self):
        self.record({"old": row()})
        before = slots.path(self.ws).read_bytes()
        for args in ([NAME, "skunkworks/15"], [NAME, "skunkworks"], ["other-1 · 155 deliver", "skunkworks/155"],
                     [NAME, "skunkworks/155", "--replaces", "gone"], [NAME, "skunkworks/155", "--renames", "gone"],
                     [NAME, "skunkworks/155", "--replaces", "old", "--renames", "old"]):
            with self.subTest(args=args):
                out = run(self.ws, "add", *args, sid="hq")
                self.assertEqual((out.returncode, out.stdout), (2, ""))
        self.assertEqual(slots.path(self.ws).read_bytes(), before)

    def test_needs_the_active_grant(self):
        self.record({"old": row()})
        self.end_grant()
        out = run(self.ws, "add", NAME, "skunkworks/155", sid="hq")
        self.assertEqual((out.returncode, out.stdout), (3, ""))
        self.assertEqual(run(self.ws, "adopt", sid="hq").returncode, 3)


class OwnerOnly(SlotsCase):
    def refused(self, code, *args, sid=None):
        before = slots.path(self.ws).read_bytes()
        out = run(self.ws, *args, sid=sid)
        self.assertEqual((out.returncode, out.stdout), (code, ""))
        self.assertTrue(out.stderr)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)

    def test_non_owner_session_flag_and_unset_variable_refused(self):
        self.record({"a": row()})
        writes = (("add", NAME, "skunkworks/155"), ("drop", "a"), ("end", "a"), ("end", "all"), ("adopt",))
        for args in writes:
            with self.subTest(args=args):
                self.refused(1, *args, sid="slot")
                self.refused(2, *args, "--session", "hq", sid="hq")
                self.refused(2, *args)
                self.refused(2, *args, sid="-bad")
        self.refused(2, "owner", "--session", "a", sid="a")
        self.grant("g", "2026-12-27 10:00")
        self.refused(1, "drop", "a", sid="hq")

    def test_newest_ended_grants_owner_passes_while_its_rows_remain(self):
        self.record({"a": row(), "b": row(number=2), "c": row(number=3)})
        self.end_grant()
        self.refused(1, "drop", "a", sid="slot")
        self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 0)
        self.assertTrue(all(r["ending"] for r in self.record()["rows"].values()))
        self.assertEqual(run(self.ws, "drop", "a", sid="hq").returncode, 0)
        self.assertEqual(run(self.ws, "drop", "b", sid="hq").returncode, 0)
        self.record({"c": row(number=3, owner="successor")})
        self.refused(1, "drop", "c", sid="hq")
        self.record({})
        self.refused(1, "end", "all", sid="hq")

    def test_older_grants_rows_refused_after_the_end(self):
        self.grant("old", "2026-12-26 10:00", "hq (hq one)", ended=True)
        self.end_grant()
        self.record({"x": row(grant="old")})
        self.refused(1, "drop", "x", sid="hq")
        self.refused(1, "end", "all", sid="hq")
        self.record({"x": row(grant="old"), "a": row()})
        self.refused(1, "drop", "x", sid="hq")
        self.refused(1, "end", "x", sid="hq")
        self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 0)
        self.assertEqual({k: r["ending"] for k, r in self.record()["rows"].items()}, {"x": False, "a": True})

    def test_active_owner_writes_any_grants_rows(self):
        self.grant("old", "2026-12-26 10:00", "other (o)", ended=True)
        self.record({"x": row(grant="old", owner="other"), "a": row()})
        self.assertEqual(run(self.ws, "end", "x", sid="hq").returncode, 0)
        self.assertEqual(run(self.ws, "drop", "x", sid="hq").returncode, 0)
        self.assertEqual(set(self.record()["rows"]), {"a"})
        self.refused(2, "drop", "x", sid="hq")


class Rows(SlotsCase):
    def test_drop_and_end(self):
        self.record({"a": row(), "b": row(number=2)})
        self.assertEqual(run(self.ws, "end", "a", sid="hq").returncode, 0)
        self.assertEqual({k: r["ending"] for k, r in self.record()["rows"].items()}, {"a": True, "b": False})
        self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 0)
        self.assertEqual({k: r["ending"] for k, r in self.record()["rows"].items()}, {"a": True, "b": True})
        self.assertEqual(run(self.ws, "drop", "a", sid="hq").returncode, 0)
        self.assertEqual(self.record()["rows"], {"b": row(number=2, ending=True)})
        self.assertEqual(run(self.ws, "end", "gone", sid="hq").returncode, 2)

    def test_adopt_moves_every_row_to_the_new_owner(self):
        self.record({"a": row(), "x": row(grant="old")})
        self.grant("g", "2026-12-27 10:00", "succ (hq two)")
        before = slots.path(self.ws).read_bytes()
        self.assertEqual(run(self.ws, "adopt", sid="hq").returncode, 1)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        self.assertEqual(run(self.ws, "adopt", sid="succ").returncode, 0)
        self.assertEqual({r["owner"]["id"] for r in self.record()["rows"].values()}, {"succ"})
        self.assertEqual({r["owner"]["name"] for r in self.record()["rows"].values()}, {"hq two"})
        self.assertEqual(run(self.ws, "drop", "a", sid="succ").returncode, 0)

    def test_owner_reads_the_callers_own_row(self):
        b = row(number=2)
        b["owner"] = {"id": "hq2", "name": None}
        self.record({"a": row(), "b": b})
        for stage in ("stale owner", "ended"):
            with self.subTest(stage=stage):
                if stage == "stale owner":
                    self.grant("g", "2026-12-27 10:00")
                else:
                    self.end_grant()
                self.assertEqual(run(self.ws, "owner", sid="a").stdout, "hq hq one\n")
                self.assertEqual(run(self.ws, "owner", sid="b").stdout, "hq2 hq2\n")
        out = run(self.ws, "owner", sid="c")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertEqual(run(self.ws, "owner").returncode, 2)

    def test_unreadable_record_exits_2(self):
        for text in ("{", "[]", '{"rows": {}}', '{"rows": [], "relaunches": {}, "renames": "on"}'):
            with self.subTest(text=text):
                slots.path(self.ws).write_text(text)
                self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 2)
                self.assertEqual(slots.path(self.ws).read_text(), text)


class Atomic(SlotsCase):
    def test_writes_replace_the_file_whole(self):
        self.record({"a": row(), "b": row(number=2)})
        before = slots.path(self.ws).read_bytes()
        with mock.patch("os.replace", side_effect=OSError("disk")), self.assertRaises(OSError):
            slots.drop(self.ws, "hq", "a")
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.ws.iterdir()), [".lock", "grants", "slots.json"])
        real, calls = os.replace, []
        with mock.patch("os.replace", side_effect=lambda a, b: (calls.append(b), real(a, b))):
            slots.drop(self.ws, "hq", "a")
        self.assertEqual(calls, [slots.path(self.ws)])
        self.assertEqual(set(self.record()["rows"]), {"b"})

    def test_write_waits_for_the_workspace_lock(self):
        self.record({"a": row()})
        with slots.reserve_id.workspace_lock(self.ws):
            proc = subprocess.Popen(["python3", "-I", str(SCRIPT), "drop", "a", "--workspace", str(self.ws)],
                                    env={**os.environ, "CLAUDE_CODE_SESSION_ID": "hq"})
            with self.assertRaises(subprocess.TimeoutExpired):
                proc.wait(0.5)
            self.assertIn("a", self.record()["rows"])
        self.assertEqual(proc.wait(10), 0)
        self.assertEqual(self.record()["rows"], {})


if __name__ == "__main__":
    unittest.main()
