import contextlib
import datetime
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import grant  # noqa: E402
import reserve_id  # noqa: E402
import sessions  # noqa: E402
import slots  # noqa: E402
from tests.test_grant import GrantCase, Runs  # noqa: E402

SCRIPT = ROOT / "scripts/slots.py"
SESSIONS = ROOT / "scripts/sessions.py"
TEMPLATE = (ROOT / "templates/workspace/grant.md").read_text()
COMMENT = GrantCase.COMMENT
NAME = "sk-1 · 155 deliver"
NUMBERS = {"launch wait": 30, "rename wait": 30, "restart budget": 3, "restart window": 60, "slot total": 3,
           "place limit": 10}


def run(ws, *args, sid=None, script=SCRIPT):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    return subprocess.run(["python3", "-I", str(script), *args, "--workspace", str(ws)], capture_output=True,
                          text=True, env={**env, "CLAUDE_CODE_SESSION_ID": sid} if sid is not None else env)


def row(grant="g", owner="hq", project="skunkworks", number=1, **extra):
    return {"project": project, "number": number, "name": f"sk-{number} · 155 deliver", "item": "skunkworks/155",
            "owner": {"id": owner, "name": "hq one"}, "grant": grant, "listed": True, "replaced": False,
            "ending": False, **extra}


def entries(relaunches=None, renames="on", run="g"):
    return {run: {"relaunches": relaunches or {}, "renames": renames}}


class SlotsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = pathlib.Path(tmp.name)
        (self.ws / "grants").mkdir()
        self.grant("g", "2026-12-27 10:00", "hq (hq one)")

    def grant(self, stem, start, owner=None, ended=False, project="skunkworks"):
        text = TEMPLATE.replace("{{words}}", "keep going").replace("{{start}}", start) \
            .replace("{{project}}", project).replace("{{waives}}", "no")
        if owner:
            text = text.replace(COMMENT, f"{COMMENT}\n{owner}")
        (self.ws / f"grants/{stem}.md").write_text(text + ("\nended: 2026-12-27 12:00: run stop\n" if ended else ""))

    def end_grant(self, stem="g"):
        p = self.ws / f"grants/{stem}.md"
        p.write_text(p.read_text() + "\nended: 2026-12-27 12:00: run stop\n")

    def record(self, rows=None, relaunches=None, renames="on", run="g"):
        if rows is not None:
            slots.path(self.ws).write_text(json.dumps({"rows": rows, "runs": entries(relaunches, renames, run)}))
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
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a launched slot must list within **2.5** seconds (launch wait).\n")
        self.assertEqual(slots.numbers(crit), {**NUMBERS, "launch wait": 2.5})
        crit.write_text("- **Sessions:** within **9** seconds (launch wait).\n")
        self.assertEqual(slots.numbers(crit), NUMBERS)
        self.assertEqual(slots.numbers(self.ws / "missing.md"), NUMBERS)

    def test_restart_budget_from_criteria(self):
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a launched slot must list within **30** seconds (launch wait); a slot "
                        "number gets **2** replacements (restart budget) per **15** minutes (restart window) "
                        "*(provisional)*.\n")
        self.assertEqual(slots.numbers(crit), {**NUMBERS, "restart budget": 2, "restart window": 15})

    def test_rename_wait_from_criteria(self):
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a launched slot must list within **30** seconds (launch wait), a renamed copy "
                        "within **45** seconds (rename wait); a slot number gets **3** replacements (restart budget) "
                        "per **60** minutes (restart window).\n")
        self.assertEqual(slots.numbers(crit)["rename wait"], 45)

    def test_slot_total_and_place_limit_from_criteria(self):
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a start needs fewer than **4** items taken, over all runs (slot total); a place "
                        "is free again after **12** minutes (place limit) *(provisional)*.\n")
        self.assertEqual(slots.numbers(crit), {**NUMBERS, "slot total": 4, "place limit": 12})


class Add(SlotsCase):
    def test_listed_records_the_row(self):
        listing = ([], [{"name": "other", "sessionId": "x"}], [{"name": NAME, "sessionId": "new", "state": "working"}])
        self.assertEqual(self.add(listing, wait=5), "new")
        self.assertEqual(self.record(), {"rows": {"new": row()}, "runs": {}})

    def test_cli_prints_the_id_or_not_listed(self):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "hq"}
        for listing, code, out in (([{"name": NAME, "sessionId": "new"}], 0, "new\n"), ([], 4, "not listed\n")):
            with self.subTest(out=out), mock.patch.dict(os.environ, env), \
                    mock.patch.object(slots.sessions, "agents", return_value=listing), \
                    mock.patch.object(slots, "numbers", return_value={**NUMBERS, "launch wait": 0}), \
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
        self.record({"old": row(name=NAME, item="skunkworks/154")})
        self.assertIsNone(self.add([{"name": NAME, "sessionId": "old"}]))
        self.assertEqual(set(self.record()["rows"]), {"old"})
        self.assertEqual(self.add([{"name": NAME, "sessionId": "old"}, {"name": NAME, "sessionId": "new"}]), "new")
        self.assertEqual(set(self.record()["rows"]), {"old", "new"})

    def test_replaces_counts_the_attempt_listed_or_not(self):
        self.record({"old": row()})
        self.assertIsNone(self.add([], replaces="old"))
        self.assertEqual(len(self.record()["runs"]["g"]["relaunches"]["skunkworks/1"]), 1)
        self.assertFalse(self.record()["rows"]["old"]["replaced"])
        self.assertEqual(self.add([{"name": NAME, "sessionId": "new"}], replaces="old"), "new")
        record = self.record()
        self.assertEqual(len(record["runs"]["g"]["relaunches"]["skunkworks/1"]), 2)
        self.assertTrue(record["rows"]["old"]["replaced"])
        self.assertEqual(record["rows"]["new"], row())

    def test_an_attempt_prunes_only_its_runs_times_outside_the_window(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        old, recent = [(now - datetime.timedelta(minutes=m)).isoformat() for m in (61, 59)]
        self.record({"old": row()}, {"skunkworks/1": [old, recent], "skunkworks/2": [old]})
        self.add([], replaces="old")
        times = self.record()["runs"]["g"]["relaunches"]
        self.assertEqual((list(times), times["skunkworks/1"][0], len(times["skunkworks/1"])),
                         (["skunkworks/1"], recent, 2))
        self.grant("other", "2026-12-27 09:00", "hq2", project="demo")
        self.record({"old": row()}, {"skunkworks/1": [old, recent]}, run="other")
        self.add([], replaces="old")
        found = self.record()["runs"]
        self.assertEqual(found["other"]["relaunches"], {"skunkworks/1": [old, recent]})
        self.assertEqual(len(found["g"]["relaunches"]["skunkworks/1"]), 1)

    def test_renames_count_nothing(self):
        self.record({"old": row()})
        self.assertEqual(self.add([{"name": NAME, "sessionId": "new"}], renames="old"), "new")
        record = self.record()
        self.assertEqual(record["runs"], entries())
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
        self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 0)

    def test_older_grants_rows_only_by_name_after_the_end(self):
        self.grant("old", "2026-12-26 10:00", "hq (hq one)", ended=True)
        self.end_grant()
        self.record({"x": row(grant="old"), "a": row()})
        self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 0)
        self.assertEqual({k: r["ending"] for k, r in self.record()["rows"].items()}, {"x": False, "a": True})
        self.assertEqual(run(self.ws, "end", "x", sid="hq").returncode, 0)
        self.assertTrue(self.record()["rows"]["x"]["ending"])
        self.assertEqual(run(self.ws, "drop", "x", sid="hq").returncode, 0)
        self.assertEqual(set(self.record()["rows"]), {"a"})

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

    def test_adopt_moves_its_runs_rows_to_the_new_owner(self):
        self.record({"a": row(), "x": row(grant="old")})
        self.grant("g", "2026-12-27 10:00", "succ (hq two)")
        before = slots.path(self.ws).read_bytes()
        self.assertEqual(run(self.ws, "adopt", sid="hq").returncode, 1)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        self.assertEqual(run(self.ws, "adopt", sid="succ").returncode, 0)
        self.assertEqual({k: r["owner"] for k, r in self.record()["rows"].items()},
                         {"a": {"id": "succ", "name": "hq two"}, "x": {"id": "hq", "name": "hq one"}})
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
        for text in ("{", "[]", '{"rows": {}}', '{"rows": [], "relaunches": {}, "renames": "on"}',
                     '{"rows": [], "runs": {}}', '{"rows": {}, "runs": []}', '{"rows": {}, "runs": {"g": {}}}',
                     '{"rows": {}, "runs": {}, "places": []}',
                     '{"rows": {}, "runs": {"g": {"relaunches": {}, "renames": "maybe"}}}'):
            with self.subTest(text=text):
                slots.path(self.ws).write_text(text)
                self.assertEqual(run(self.ws, "end", "all", sid="hq").returncode, 2)
                self.assertEqual(slots.path(self.ws).read_text(), text)


class Picks(SlotsCase):
    NOW = datetime.datetime(2026, 12, 27, 11, 0)

    def setUp(self):
        super().setUp()
        (self.ws / "projects/skunkworks").mkdir(parents=True)
        (self.ws / "projects/skunkworks/project.md").write_text("# skunkworks\n\n## Mode\nAutonomy allowed: yes\n")
        self.criteria = self.ws / "criteria.md"
        self.criteria.write_text("- **Run limits:** stops after **12** hours (T). It starts at most **3** backlog "
                                 "items (starts cap).\n")
        self.record({})

    def item(self, n, status="active", line="created", phase="develop", project="skunkworks"):
        folder = self.ws / f"projects/{project}/items/{n}-x"
        folder.mkdir(parents=True)
        (folder / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: {phase}\n'
                                        f"size: S\ncreated: 2026-12-01\n---\n\n## Log\n- 2026-12-01: {line}\n")

    def also_grant(self, *projects):
        p = self.ws / "grants/g.md"
        p.write_text(p.read_text().replace("- skunkworks\n", "- skunkworks\n" + "".join(f"- {x}\n" for x in projects)))

    def claim(self, sid, *scopes):
        seen = (self.NOW - datetime.timedelta(minutes=5)).astimezone(datetime.timezone.utc).isoformat()
        (self.ws / "sessions").mkdir(exist_ok=True)
        (self.ws / f"sessions/{sid}.json").write_text(json.dumps(
            {"id": sid, "started": seen, "seen": seen, "projects": [], "items": [{"scope": s} for s in scopes]}))

    def started(self, *refs):
        p = self.ws / "grants/g.md"
        marker = "## Run log\n<!-- - YYYY-MM-DD HH:MM: <project>/<id> <advanced|closed|parked|started|blocked|failed> -->\n"
        p.write_text(p.read_text().replace(marker, marker + "".join(f"- 2026-12-27 10:30: {r} started\n" for r in refs)))

    def plan(self, n, project="skunkworks", now=None):
        """The lines planned from the record as it is, which is then put back."""
        before = slots.path(self.ws).read_bytes()
        try:
            return slots.plan(self.ws, "hq", project, n, now or self.NOW, self.criteria)
        finally:
            slots.path(self.ws).write_bytes(before)

    def assign(self, target, sid="hq", now=None):
        return slots.assign(self.ws, sid, target, now or self.NOW, self.criteria)


class Plan(Picks):
    def test_active_items_in_board_order_then_a_proposed_one(self):
        self.item("003")
        self.item("001")
        self.item("002", status="proposed", phase="discover")
        self.item("004", line="waiting on you: which store?")
        self.assertEqual(self.plan(2), ["skunkworks/001 active sk-1 · 001 develop",
                                        "skunkworks/003 active sk-2 · 003 develop"])
        self.assertEqual(self.plan(3)[2], "skunkworks/002 proposed sk-3 · 002 discover")

    def test_a_proposed_item_only_with_no_active_one_left(self):
        self.item("001", status="proposed", phase="discover")
        self.item("002")
        self.assertEqual(self.plan(1), ["skunkworks/002 active sk-1 · 002 develop"])
        self.record({"a": row(item="skunkworks/002")})
        self.assertEqual(self.plan(1), ["skunkworks/001 proposed sk-2 · 001 discover"])

    def test_skips_items_claimed_elsewhere_and_assigned(self):
        for n in ("001", "002", "003", "004"):
            self.item(n)
        self.claim("other", "skunkworks/001")
        self.claim("hq", "skunkworks/003")
        self.record({"a": row(item="skunkworks/002"), "b": row(number=3, item="skunkworks/009")})
        self.assertEqual(self.plan(3), ["skunkworks/003 active sk-2 · 003 develop",
                                        "skunkworks/004 active sk-4 · 004 develop",
                                        "only 2 of 3: no other item in skunkworks waits on Claude or can start"])

    def test_unpadded_item_ids(self):
        self.item("5")
        self.item("6")
        self.claim("other", "skunkworks/005")
        self.assertEqual(self.plan(1), ["skunkworks/006 active sk-1 · 006 develop"])

    def test_starts_cap_counts_the_plans_picks_and_the_run_log(self):
        for n in ("001", "002", "003", "004"):
            self.item(n, status="proposed", phase="discover")
        self.started("skunkworks/100")
        self.assertEqual(self.plan(4), ["skunkworks/001 proposed sk-1 · 001 discover",
                                        "skunkworks/002 proposed sk-2 · 002 discover",
                                        "only 2 of 4: the starts cap (3) is reached"])
        self.started("skunkworks/101", "skunkworks/102")
        self.assertEqual(self.plan(1), ["only 0 of 1: the starts cap (3) is reached"])

    def test_fewer_items_than_n_say_why(self):
        self.assertEqual(self.plan(2), ["only 0 of 2: no other item in skunkworks waits on Claude or can start"])
        self.item("001", status="proposed", phase="discover")
        with self.assertRaisesRegex(slots.grant.NoGrant, "no active run for 'elsewhere'"):
            self.plan(2, project="elsewhere")
        self.assertEqual(self.plan(2, now=self.NOW + datetime.timedelta(hours=12)),
                         ["only 0 of 2: the grant has lapsed (12 h since the grant started)"])

    def test_no_item_under_a_lapsed_grant(self):
        self.item("001")
        self.item("002", status="proposed", phase="discover")
        self.assertEqual(self.plan(2, now=self.NOW + datetime.timedelta(hours=10, minutes=59)),
                         ["skunkworks/001 active sk-1 · 001 develop", "skunkworks/002 proposed sk-2 · 002 discover"])
        lapsed = self.NOW + datetime.timedelta(hours=11)
        self.assertEqual(self.plan(2, now=lapsed),
                         ["only 0 of 2: the grant has lapsed (12 h since the grant started)"])
        with self.assertRaises(slots.grant.NoGrant):
            self.plan(2, project="elsewhere", now=lapsed)

    def test_another_grant_projects_free_active_item_comes_before_a_proposed_one(self):
        self.also_grant("pilot")
        self.item("001")
        self.item("002", status="proposed", phase="discover")
        first = "skunkworks/001 active sk-1 · 001 develop"
        both = [first, "skunkworks/002 proposed sk-2 · 002 discover"]
        generic = "only 2 of 3: no other item in skunkworks waits on Claude or can start"
        self.assertEqual(self.plan(3), [*both, generic])
        self.item("007", project="pilot")
        self.assertEqual(self.plan(1), [first])
        self.assertEqual(self.plan(3), [first, "only 1 of 3: an active item in pilot comes first"])
        self.record({"p": row(project="pilot", item="pilot/007")})
        self.assertEqual(self.plan(3), [*both, generic])
        self.record({})
        self.claim("other", "pilot/007")
        self.assertEqual(self.plan(3), [*both, generic])

    def test_only_active_items_waiting_on_claude_in_the_grants_projects_come_first(self):
        self.also_grant("pilot")
        self.item("001", status="proposed", phase="discover")
        self.item("001", project="elsewhere")
        self.item("007", project="pilot", line="waiting on you: which store?")
        self.item("008", project="pilot", status="proposed", phase="discover")
        self.assertEqual(self.plan(2), ["skunkworks/001 proposed sk-1 · 001 discover",
                                        "only 1 of 2: no other item in skunkworks waits on Claude or can start"])

    def test_the_first_reason_that_applies_is_given(self):
        self.also_grant("pilot", "atlas")
        self.item("001", status="proposed", phase="discover")
        self.item("007", project="pilot")
        self.item("009", project="atlas")
        self.assertEqual(self.plan(1), ["only 0 of 1: an active item in atlas comes first"])
        self.started("skunkworks/100", "skunkworks/101", "skunkworks/102")
        self.assertEqual(self.plan(1), ["only 0 of 1: the starts cap (3) is reached"])
        lapsed = self.NOW + datetime.timedelta(hours=11)
        self.assertEqual(self.plan(1, now=lapsed),
                         ["only 0 of 1: the grant has lapsed (12 h since the grant started)"])
        with self.assertRaises(slots.grant.NoGrant):
            self.plan(1, project="elsewhere", now=lapsed)

    def test_cli_is_owner_only_and_needs_the_active_grant(self):
        self.grant("g", (datetime.datetime.now() - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
                   "hq (hq one)")
        self.item("001")
        before = slots.path(self.ws).read_bytes()
        for args, sid, code in ((("2",), "slot", 1), (("2",), None, 2), (("0",), "hq", 2),
                                (("2", "--total", "0"), "hq", 2)):
            with self.subTest(args=args, sid=sid):
                out = run(self.ws, "plan", "skunkworks", *args, sid=sid)
                self.assertEqual((out.returncode, out.stdout), (code, ""))
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        out = run(self.ws, "plan", "skunkworks", "2", sid="hq")
        self.assertEqual((out.returncode, out.stdout), (0, "skunkworks/001 active sk-1 · 001 develop\n"
                         "only 1 of 2: no other item in skunkworks waits on Claude or can start\n"))
        self.end_grant()
        self.assertEqual(run(self.ws, "plan", "skunkworks", "2", sid="hq").returncode, 3)


class Next(Picks):
    def test_assigns_the_pick_at_once_then_none(self):
        self.item("001")
        self.item("002")
        self.record({"a": row(item="skunkworks/155"), "b": row(number=2, item="skunkworks/001")})
        self.assertEqual(self.assign("a"), "skunkworks/002 active sk-1 · 002 develop")
        self.assertEqual(self.record()["rows"]["a"]["item"], "skunkworks/002")
        self.assertEqual(self.plan(1), ["only 0 of 1: no other item in skunkworks waits on Claude or can start"])
        self.assertIsNone(self.assign("a"))
        self.assertEqual(self.record()["rows"], {"a": row(item=None), "b": row(number=2, item="skunkworks/001")})

    def test_none_under_a_lapsed_grant(self):
        self.item("001")
        self.item("002", status="proposed", phase="discover")
        self.record({"a": row()})
        self.assertIsNone(self.assign("a", now=self.NOW + datetime.timedelta(hours=11)))
        self.assertEqual(self.record()["rows"], {"a": row(item=None)})

    def test_a_proposed_item_only_once_another_grant_projects_active_one_is_taken(self):
        self.also_grant("pilot")
        self.item("002", status="proposed", phase="discover")
        self.item("007", project="pilot")
        self.record({"a": row()})
        self.assertIsNone(self.assign("a"))
        self.assertEqual(self.record()["rows"], {"a": row(item=None)})
        self.record({"a": row(item=None), "p": row(project="pilot", item="pilot/007")})
        self.assertEqual(self.assign("a"), "skunkworks/002 proposed sk-1 · 002 discover")
        self.assertEqual(self.record()["rows"]["a"]["item"], "skunkworks/002")

    def test_cli_prints_the_line_or_none_and_is_owner_only(self):
        self.grant("g", (datetime.datetime.now() - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
                   "hq (hq one)")
        self.item("001")
        self.record({"a": row()})
        before = slots.path(self.ws).read_bytes()
        for sid, code in (("slot", 1), (None, 2)):
            out = run(self.ws, "next", "a", sid=sid)
            self.assertEqual((out.returncode, out.stdout), (code, ""))
        self.assertEqual(run(self.ws, "next", "gone", sid="hq").returncode, 2)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        self.assertEqual(run(self.ws, "next", "a", sid="hq").stdout, "skunkworks/001 active sk-1 · 001 develop\n")
        self.assertEqual(run(self.ws, "next", "a", sid="hq").stdout, "none\n")
        self.end_grant()
        self.assertEqual(run(self.ws, "next", "a", sid="hq").returncode, 3)


class Table(Picks):
    def stamp(self, sid, minutes_ago):
        seen = (self.NOW - datetime.timedelta(minutes=minutes_ago)).astimezone(datetime.timezone.utc).isoformat()
        (self.ws / f"sessions/{sid}.json").write_text(json.dumps({"id": sid, "started": seen, "seen": seen}))

    def table(self, listing):
        return slots.table(self.ws, listing, self.NOW, self.criteria, "hq")

    def test_joins_the_listing_session_files_and_board_items(self):
        self.item("001")
        self.item("002", line="waiting on you: which store?", phase="define")
        self.claim("a", "skunkworks/001")
        self.claim("b", "skunkworks/002")
        self.stamp("c", 40)
        self.claim("d")
        self.claim("e")
        self.record({"a": row(name="sk-1 · 001 develop", item="skunkworks/001"),
                     "b": row(number=2, name="sk-2 · 002 define", item="skunkworks/002"),
                     "c": row(number=3, item="skunkworks/155"),
                     "d": row(number=4, item=None, ending=True),
                     "e": row(number=5, item="skunkworks/099"),
                     "old": row(number=1, item="skunkworks/001", replaced=True),
                     "x": row(grant="other", number=6)})
        listing = [{"sessionId": "a", "name": "sk-1 · 001 develop", "state": "working", "status": "busy"},
                   {"sessionId": "b", "name": "sk-2 · 002 define", "state": "idle", "status": "waiting"},
                   {"sessionId": "d", "state": "stopped", "status": "done"},
                   {"sessionId": "e", "state": "failed"},
                   {"sessionId": "f", "name": "stray", "state": "working", "status": "busy"}]
        self.assertEqual(self.table(listing).splitlines(), [
            "| Slot | Item | Phase | State | Status | Seen | Waiting on |",
            "|---|---|---|---|---|---|---|",
            "| sk-1 · 001 develop | skunkworks/001 | develop | working | busy | 5m ago | claude |",
            "| sk-2 · 002 define | skunkworks/002 | define | idle | waiting | 5m ago | you |",
            "| sk-3 · 155 deliver | skunkworks/155 | not open | missing | missing | 40m ago (stale) | - |",
            "| sk-4 · 155 deliver (ending) | - | - | stopped | done | 5m ago | - |",
            "| sk-5 · 155 deliver | skunkworks/099 | not open | failed | - | 5m ago | - |"])
        (self.ws / "sessions/a.json").unlink()
        self.assertIn("| sk-1 · 001 develop | skunkworks/001 | develop | missing | missing | missing | claude |",
                      self.table([]))

    def test_stopped_session_left_the_listing_shows_missing(self):
        self.item("001")
        self.claim("a", "skunkworks/001")
        self.record({"a": row(name="sk-1 · 001 develop", item="skunkworks/001")})
        self.assertEqual(self.table([{"sessionId": "z", "state": "working"}]).splitlines()[2],
                         "| sk-1 · 001 develop | skunkworks/001 | develop | missing | missing | 5m ago | claude |")

    def test_the_ended_grants_rows_and_no_slots(self):
        self.assertEqual(self.table([]), "No slots.")
        self.record({"a": row(item=None)})
        self.end_grant()
        self.assertIn("| sk-1 · 155 deliver | - | - | missing | missing | missing | - |", self.table([]))
        self.grant("next", "2026-12-27 10:30", "hq (hq one)")
        self.assertEqual(self.table([]), "No slots.")

    def test_cli_is_read_only_needs_no_session_and_fails_without_a_listing(self):
        self.record({"a": row()})
        before = slots.path(self.ws).read_bytes()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for listing, code in (([{"sessionId": "a", "state": "working", "status": "busy"}], 0), (None, 2)):
            with self.subTest(listing=listing), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(slots.sessions, "agents", return_value=listing), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(slots.main(["table", "--workspace", str(self.ws)]), code)
                self.assertEqual("| working | busy |" in stdout.getvalue(), code == 0)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)

    def test_renames_off_reported_once_below_the_table(self):
        off = "renames off: slot rename doesn't take effect"
        self.record({"a": row()})
        self.assertNotIn(off, self.table([]))
        self.record({"a": row()}, renames="off")
        lines = self.table([]).splitlines()
        self.assertEqual((lines[-1], lines.count(off)), (off, 1))
        self.record({}, renames="off")
        self.assertEqual(self.table([]), f"No slots.\n{off}")

    def test_another_runs_renames_off_not_reported(self):
        self.record({"a": row()}, renames="off", run="other")
        self.assertNotIn("renames off", self.table([]))
        self.record({}, renames="off", run="other")
        self.assertEqual(self.table([]), "No slots.")


HELD = {"scope": "skunkworks/155", "phase": "deliver"}


class Slots(Picks):
    def hold(self, sid, *scopes, ago=5):
        seen = self.ago(ago)
        items = [{"scope": s, "phase": "deliver"} for s in scopes]
        (self.ws / "sessions").mkdir(exist_ok=True)
        (self.ws / f"sessions/{sid}.json").write_text(json.dumps(
            {"id": sid, "started": seen, "seen": seen, "projects": [], "items": items}))

    def items(self, sid):
        p = self.ws / f"sessions/{sid}.json"
        return json.loads(p.read_text())["items"] if p.exists() else None

    def notices(self):
        return [(r["scope"], r["text"], r["attrs"]["session"], r["attrs"]["event"])
                for r in sessions.notices(self.ws, None, self.NOW, full=True)]

    def holders(self):
        return [r["attrs"].get("holder") for r in sessions.notices(self.ws, None, self.NOW, full=True)]

    def snapshot(self):
        return {p.name: p.read_bytes() for p in [slots.path(self.ws), *self.ws.glob("sessions/*.json")]
                } | {"records": [r["text"] for r in sessions.notices(self.ws, None, self.NOW, full=True)]}

    def check(self, listing, now=None, sid="hq"):
        return slots.check(self.ws, listing, now or self.NOW, self.criteria, sid)

    def ago(self, minutes):
        return (self.NOW - datetime.timedelta(minutes=minutes)).astimezone(datetime.timezone.utc).isoformat()


class Check(Slots):
    def test_dead_or_alive_per_state(self):
        self.item("001")
        rows = {sid: row(number=k, item="skunkworks/001") for k, sid in enumerate("abcdefg", 1)}
        self.record({**rows, "h": row(number=8, item="skunkworks/001", listed=False),
                     "i": row(number=9, item="skunkworks/001", replaced=True)})
        listing = [{"sessionId": "a", "state": "working"}, {"sessionId": "b", "state": "blocked"},
                   {"sessionId": "c", "state": "done"}, {"sessionId": "d", "state": "failed"},
                   {"sessionId": "e", "state": "stopped"}, {"sessionId": "f"}, {"sessionId": "i", "state": "stopped"}]
        self.assertEqual(self.check(listing), ["remove d", "replace d skunkworks/001", "remove e",
                                               "replace e skunkworks/001", "remove g", "replace g skunkworks/001"])
        listing += [{"sessionId": "g", "state": "working"}, {"sessionId": "h", "state": "failed"}]
        self.assertEqual(self.check(listing)[4:], ["remove h", "replace h skunkworks/001"])

    def test_dead_rows_decided_from_the_assigned_item(self):
        for n in ("001", "002", "003"):
            self.item(n)
        self.hold("b", "skunkworks/002")
        self.hold("c", "skunkworks/003")
        self.record({"a": row(item="skunkworks/001"), "b": row(number=2, item="skunkworks/002", ending=True),
                     "c": row(number=3, item=None), "d": row(number=4, item="skunkworks/003", ending=True)})
        self.assertEqual(self.check([]), ["remove a", "replace a skunkworks/001",
                                          "remove b", "release b skunkworks/002", "drop b",
                                          "remove c", "release c skunkworks/003", "drop c",
                                          "remove d", "drop d"])

    def test_item_another_fresh_session_holds_drops_the_row(self):
        self.item("001")
        self.hold("a", "skunkworks/001")
        self.record({"a": row(item="skunkworks/001")})
        self.assertEqual(self.check([]), ["remove a", "replace a skunkworks/001"])
        self.hold("other", "skunkworks/001", ago=40)
        self.assertEqual(self.check([]), ["remove a", "replace a skunkworks/001"])
        self.hold("other", "skunkworks/001")
        self.assertEqual(self.check([]), ["remove a", "drop a"])

    def test_item_no_longer_waiting_on_claude_released_and_dropped(self):
        self.item("001", line="waiting on you: which store?")
        self.item("002", status="done")
        self.item("003", status="blocked", line="blocked: no store")
        self.hold("a", "skunkworks/001")
        self.record({"a": row(item="skunkworks/001"), "b": row(number=2, item="skunkworks/002"),
                     "c": row(number=3, item="skunkworks/099"), "d": row(number=4, item="skunkworks/003")})
        self.assertEqual(self.check([]), ["remove a", "release a skunkworks/001", "drop a", "remove b", "drop b",
                                          "remove c", "drop c", "remove d", "drop d"])

    def test_restart_budget_under_at_and_over(self):
        self.item("001")
        old = [self.ago(61), self.ago(120)]
        for times, last in (([self.ago(1), self.ago(59)], "replace a skunkworks/001"),
                            ([self.ago(1), self.ago(30), self.ago(59)], "escalate a skunkworks/001 failed"),
                            ([self.ago(1), self.ago(2), self.ago(30), self.ago(59)],
                             "escalate a skunkworks/001 failed"),
                            ([self.ago(1), "bad", None], "escalate a skunkworks/001 failed")):
            with self.subTest(times=times):
                self.record({"a": row(item="skunkworks/001")},
                            {"skunkworks/1": times + old, "skunkworks/2": [self.ago(1)] * 3,
                             "other/1": [self.ago(1)] * 3})
                self.assertEqual(self.check([{"sessionId": "a", "state": "failed"}]), ["remove a", last])

    def test_a_lapsed_grant_releases_and_drops_under_and_at_the_budget(self):
        self.item("001")
        self.hold("a", "skunkworks/001")
        now = self.NOW + datetime.timedelta(hours=11)
        for times, live in (([], "replace a skunkworks/001"),
                            ([self.ago(-659)] * 3, "escalate a skunkworks/001 unlisted")):
            with self.subTest(live=live):
                self.record({"a": row(item="skunkworks/001")}, {"skunkworks/1": times})
                self.assertEqual(self.check([], now - datetime.timedelta(minutes=1)), ["remove a", live])
                self.assertEqual(self.check([], now), ["remove a", "release a skunkworks/001", "drop a"])

    def test_an_ended_grant_past_the_time_limit_isnt_lapsed(self):
        self.item("001")
        self.record({"a": row(item="skunkworks/001")})
        self.end_grant()
        self.assertEqual(self.check([], self.NOW + datetime.timedelta(hours=11)),
                         ["remove a", "replace a skunkworks/001"])

    def test_another_runs_attempts_dont_count(self):
        self.item("001")
        self.record({"a": row(item="skunkworks/001")}, {"skunkworks/1": [self.ago(1)] * 3}, run="other")
        self.assertEqual(self.check([{"sessionId": "a", "state": "failed"}]), ["remove a", "replace a skunkworks/001"])

    def test_cli_is_read_only_needs_no_session_and_fails_without_a_listing(self):
        self.record({"a": row()})
        before = slots.path(self.ws).read_bytes()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for listing, code, out in (([{"sessionId": "a", "state": "working"}], 0, ""),
                                   ([{"sessionId": "a", "state": "stopped"}], 0, "remove a\ndrop a\n"), (None, 2, "")):
            with self.subTest(listing=listing), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(slots.sessions, "agents", return_value=listing), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(slots.main(["check", "--workspace", str(self.ws)]), code)
                self.assertEqual(stdout.getvalue(), out)
        self.assertEqual(slots.path(self.ws).read_bytes(), before)


class RunEntries(Slots):
    OFF = "renames off: slot rename doesn't take effect"

    def one_run_record(self, rows, **top):
        slots.path(self.ws).write_text(json.dumps({"rows": rows, "renames": "off",
                                                   "relaunches": {"skunkworks/1": [self.ago(1)] * 3}, **top}))

    def read(self, sid="hq"):
        """The dead slot's action and whether the table reports renames off, in sid's run."""
        return (self.check([], sid=sid)[-1].split()[0],
                self.OFF in slots.table(self.ws, [], self.NOW, self.criteria, sid))

    def test_a_one_run_record_is_read_as_its_runs_and_written_as_an_entry(self):
        self.item("001")
        self.grant("other", "2026-12-27 09:00", "hq2", project="demo")
        rows = {"a": row(item="skunkworks/001")}
        kept = {"relaunches": {"skunkworks/1": [self.ago(1)] * 3}, "renames": "off"}
        for top, read, runs in (({"run": "g"}, ("escalate", True), {"g": kept}),
                                ({"run": "other"}, ("replace", False), {"other": kept}),
                                ({"run": None}, ("replace", False), {}), ({}, ("replace", False), {})):
            with self.subTest(top=top):
                self.one_run_record(rows, later=1, **top)
                before = slots.path(self.ws).read_bytes()
                self.assertEqual(self.read(), read)
                self.assertEqual(slots.path(self.ws).read_bytes(), before)
                slots.end(self.ws, "hq", "a")
                self.assertEqual(self.record(), {"rows": {"a": {**rows["a"], "ending": True}}, "runs": runs,
                                                 "later": 1})
                slots.path(self.ws).write_text(json.dumps({**self.record(), "rows": rows}))
                self.assertEqual(self.read(), read)

    def test_two_runs_counts_and_switches_stay_apart(self):
        self.item("001")
        mine = {"relaunches": {"skunkworks/1": [self.ago(1)] * 3}, "renames": "off"}
        self.record({"a": row(item="skunkworks/001")}, **mine)
        self.assertEqual(self.read(), ("escalate", True))

        self.grant("demo", "2026-12-27 10:30", "hq2", project="demo")
        self.item("002", project="demo")
        slots.add(self.ws, "hq2", "demo-1 · 002 develop", "demo/002", wait=0,
                  listing=lambda: [{"name": "demo-1 · 002 develop", "sessionId": "b"}])
        self.assertEqual(self.record()["runs"], {"g": mine})
        self.assertEqual((self.read(), self.read("hq2")), (("escalate", True), ("replace", False)))
        slots.add(self.ws, "hq2", "demo-1 · 002 develop", "demo/002", replaces="b", wait=0, listing=lambda: [])
        found = self.record()["runs"]
        self.assertEqual((found["g"], list(found["demo"]["relaunches"]), found["demo"]["renames"]),
                         (mine, ["demo/1"], "on"))

        self.end_grant("demo")
        self.assertEqual(self.read(), ("escalate", True))
        slots.add(self.ws, "hq", NAME, "skunkworks/155", replaces="a", wait=0, listing=lambda: [])
        after = self.record()["runs"]
        self.assertEqual(after["demo"], found["demo"])
        self.assertEqual((len(after["g"]["relaunches"]["skunkworks/1"]), after["g"]["renames"]), (1, "off"))

    def test_an_entry_goes_once_its_run_is_over(self):
        def ended(**kw):
            self.grant("g", "2026-12-27 10:00", "hq (hq one)", ended=True, **kw)
        gone = self.ws / "grants/g.md"
        for case, change, start, rows, stays in (
                ("a later run holds its project", ended, "2026-12-27 10:30", {}, False),
                ("its file is gone", gone.unlink, "2026-12-27 10:30", {}, False),
                ("still active", lambda: None, "2026-12-27 10:30", {}, True),
                ("a row names it", ended, "2026-12-27 10:30", {"a": row()}, True),
                ("its file is gone, a row names it", gone.unlink, "2026-12-27 10:30", {"a": row()}, True),
                ("no later run on its project", lambda: ended(project="demo"), "2026-12-27 10:30", {}, True),
                ("the other run started earlier", ended, "2026-12-27 09:30", {}, True),
                ("its file is unreadable", lambda: gone.write_bytes(b"\xff"), "2026-12-27 10:30", {}, True)):
            with self.subTest(case=case):
                self.grant("g", "2026-12-27 10:00", "hq (hq one)")
                change()
                self.grant("next", start, "hq (hq one)")
                self.record({**rows, "n": row("next", number=2)}, renames="off")
                slots.end(self.ws, "hq", "n")
                self.assertEqual(self.record()["runs"], entries(renames="off") if stays else {})

    def test_renames_off_still_shows_once_an_ended_runs_last_slot_has_gone(self):
        self.record({"a": row()}, renames="off")
        self.end_grant()
        slots.drop(self.ws, "hq", "a")
        self.assertEqual(slots.table(self.ws, [], self.NOW, self.criteria, "hq"), f"No slots.\n{self.OFF}")


class Move(Slots):
    def setUp(self):
        super().setUp()
        self.item("155")
        self.record({"old": row(replaced=True), "new": row()})

    def move(self, caller="hq", old="old", new="new", item="skunkworks/155"):
        return sessions.move(caller, old, new, item, now=self.NOW, workspace=self.ws)

    def test_move_before_go_with_the_old_claim_fresh(self):
        self.hold("old", "skunkworks/155")
        self.hold("new")
        self.assertEqual(sessions.claim("new", "skunkworks/155", now=self.NOW, workspace=self.ws)[0], 3)
        seen = json.loads((self.ws / "sessions/new.json").read_text())["seen"]
        self.assertEqual(self.move(), (0, []))
        self.assertEqual((self.items("old"), self.items("new")), ([], [HELD]))
        self.assertEqual(json.loads((self.ws / "sessions/new.json").read_text())["seen"], seen)
        self.assertEqual(self.notices(),
                         [("skunkworks/155", "moved skunkworks/155 from old to new", "hq", "take-over")])
        self.assertEqual(self.holders(), ["new"])

    def test_move_with_the_old_claim_already_released(self):
        self.assertEqual(self.move(), (0, []))
        self.assertIsNone(self.items("old"))
        self.assertEqual(self.items("new"), [{"scope": "skunkworks/155", "phase": None}])
        self.assertFalse(sessions.read(self.ws, self.NOW)[0]["stale"])
        self.assertEqual(len(self.notices()), 1)

    def test_refused_when_another_session_holds_the_item(self):
        self.hold("old", "skunkworks/155")
        for ago, code in ((5, 3), (40, 4)):
            with self.subTest(ago=ago):
                self.hold("other", "skunkworks/155", ago=ago)
                before = self.snapshot()
                got = self.move()
                self.assertEqual((got[0], [h["id"] for h in got[1]]), (code, ["other"]))
                self.assertEqual(self.snapshot(), before)

    def test_refused_for_a_non_owner_or_rows_not_the_owners_replacement(self):
        self.hold("old", "skunkworks/155")
        before = self.snapshot()
        with self.assertRaises(slots.Refused):
            self.move(caller="slot")
        for args in ({"old": "gone"}, {"new": "gone"}, {"old": "new", "new": "old"}, {"item": "skunkworks/156"},
                     {"item": "skunkworks"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.move(**args)
        self.record({"old": row(), "new": row()})
        with self.assertRaises(ValueError):
            self.move()
        self.record({"old": row(replaced=True), "new": row()})
        self.assertEqual(self.snapshot(), before)

    def test_cli_refuses_the_session_flag_an_unset_variable_and_a_non_owner(self):
        self.hold("old", "skunkworks/155")
        before = self.snapshot()
        move = ("claim", "skunkworks/155", "--replace", "old", "--to", "new")
        for args, sid, code in ((move + ("--session", "hq"), "hq", 2), (move, None, 2), (move, "slot", 1),
                                (move + ("--take-over",), "hq", 2), (move[:4], "hq", 2),
                                (("release", "skunkworks/155", "--holder", "old", "--to", "new"), "hq", 2),
                                (("release", "skunkworks/155", "--holder", "gone"), "hq", 2),
                                (("release", "skunkworks/155", "--holder", "old", "--session", "hq"), "hq", 2),
                                (("release", "skunkworks/155", "--holder", "old"), "slot", 1)):
            with self.subTest(args=args, sid=sid):
                out = run(self.ws, *args, sid=sid, script=SESSIONS)
                self.assertEqual((out.returncode, out.stdout), (code, ""))
                self.assertTrue(out.stderr)
        self.assertEqual(self.snapshot(), before)
        out = run(self.ws, *move, sid="hq", script=SESSIONS)
        self.assertEqual((out.returncode, out.stdout), (0, "moved skunkworks/155 to new\n"))
        self.assertEqual(self.items("new"), [HELD])

    def test_replacement_flow_and_the_record_after_each_step(self):
        self.record({"old": row()})
        self.hold("old", "skunkworks/155")
        self.assertEqual(self.check([]), ["remove old", "replace old skunkworks/155"])
        self.assertEqual(self.add([{"name": NAME, "sessionId": "new"}], replaces="old"), "new")
        self.assertEqual({k: r["replaced"] for k, r in self.record()["rows"].items()}, {"old": True, "new": False})
        self.assertEqual(self.check([{"sessionId": "new", "state": "working"}]), [])
        self.assertEqual(self.move(), (0, []))
        self.assertEqual((self.items("old"), self.items("new")), ([], [HELD]))
        slots.drop(self.ws, "hq", "old")
        self.assertEqual(self.record()["rows"], {"new": row()})
        self.assertEqual(len(self.record()["runs"]["g"]["relaunches"]["skunkworks/1"]), 1)

    def test_every_other_take_over_unchanged(self):
        self.hold("old", "skunkworks/155")
        for caller in ("hq", "x"):
            with self.subTest(caller=caller):
                self.assertEqual(sessions.claim(caller, "skunkworks/155", now=self.NOW, workspace=self.ws)[0], 3)
                late = self.NOW + datetime.timedelta(minutes=40)
                self.assertEqual(sessions.claim(caller, "skunkworks/155", now=late, workspace=self.ws)[0], 4)
        self.assertEqual(self.items("old"), [HELD])
        self.assertEqual(sessions.claim("hq", "skunkworks/155", take_over=True, now=late, workspace=self.ws)[0], 0)
        self.assertEqual(self.items("old"), [])
        self.assertIn(("skunkworks/155", "took over skunkworks/155 from old", "hq", "take-over"), self.notices())
        self.assertEqual(self.record()["rows"], {"old": row(replaced=True), "new": row()})


class ReleaseHolder(Slots):
    def setUp(self):
        super().setUp()
        self.record({"a": row()})
        self.hold("a", "skunkworks/155", "skunkworks/156")

    def test_releases_the_slots_claim_with_a_notice(self):
        sessions.release_holder("hq", "a", "skunkworks/155", now=self.NOW, workspace=self.ws)
        self.assertEqual(self.items("a"), [{"scope": "skunkworks/156", "phase": "deliver"}])
        self.assertEqual(self.notices(), [("skunkworks/155", "released skunkworks/155 from a", "hq", "release")])
        self.assertEqual(self.holders(), ["a"])
        before = self.snapshot()
        sessions.release_holder("hq", "a", "skunkworks/155", now=self.NOW, workspace=self.ws)
        self.assertEqual(self.snapshot(), before)

    def test_refused_for_a_non_owner_and_a_sid_not_in_the_record(self):
        before = self.snapshot()
        with self.assertRaises(slots.Refused):
            sessions.release_holder("slot", "a", "skunkworks/155", now=self.NOW, workspace=self.ws)
        self.hold("b", "skunkworks/157")
        before = self.snapshot()
        with self.assertRaises(ValueError):
            sessions.release_holder("hq", "b", "skunkworks/157", now=self.NOW, workspace=self.ws)
        self.assertEqual(self.snapshot(), before)


class Stop(Slots):
    def setUp(self):
        super().setUp()
        self.record({"a": row(), "b": row(number=2, item="skunkworks/156")})
        self.hold("a", "skunkworks/155")
        self.hold("b", "skunkworks/156")
        self.calls = []
        agents = mock.patch.object(slots.sessions, "agents", return_value=[])
        agents.start()
        self.addCleanup(agents.stop)

    def stop(self, target, sid="hq", run=None, listing=None):
        slots.stop(self.ws, sid, target, run=run or (lambda *args: self.calls.append(args)), listing=listing)

    def test_stop_one(self):
        self.stop("a")
        self.assertEqual(self.calls, [("stop", "a"), ("rm", "a")])
        self.assertEqual(self.record()["rows"], {"b": row(number=2, item="skunkworks/156")})
        self.assertEqual((self.items("a"), len(self.items("b"))), ([], 1))
        self.assertEqual(self.notices(), [("skunkworks/155", "released skunkworks/155 from a", "hq", "release")])

    def test_stop_all(self):
        self.stop("all")
        self.assertEqual(self.calls, [("stop", "a"), ("rm", "a"), ("stop", "b"), ("rm", "b")])
        self.assertEqual(self.record()["rows"], {})
        self.assertEqual((self.items("a"), self.items("b")), ([], []))
        self.assertEqual(len(self.notices()), 2)

    def test_stop_all_after_the_end_takes_only_that_grants_rows(self):
        self.grant("old", "2026-12-26 10:00", "hq (hq one)", ended=True)
        self.end_grant()
        self.record({"x": row(grant="old"), "a": row()})
        self.stop("all")
        self.assertEqual(self.calls, [("stop", "a"), ("rm", "a")])
        self.assertEqual(set(self.record()["rows"]), {"x"})

    def test_refused_for_a_non_owner_the_session_flag_and_a_sid_not_in_the_record(self):
        before = self.snapshot()
        with self.assertRaises(slots.Refused):
            self.stop("all", sid="slot")
        with self.assertRaises(ValueError):
            self.stop("gone")
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for args, sid, code in ((("a",), "slot", 1), (("a", "--session", "hq"), "hq", 2), (("a",), None, 2),
                                (("gone",), "hq", 2)):
            with self.subTest(args=args, sid=sid), mock.patch.dict(
                    os.environ, {**env, **({"CLAUDE_CODE_SESSION_ID": sid} if sid else {})}, clear=True), \
                    mock.patch.object(slots, "claude", side_effect=lambda *a: self.calls.append(a)), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(slots.main(["stop", *args, "--workspace", str(self.ws)]), code)
        self.assertEqual((self.calls, self.snapshot()), ([], before))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "hq"}), \
                mock.patch.object(slots, "claude", side_effect=lambda *a: self.calls.append(a)):
            self.assertEqual(slots.main(["stop", "a", "--workspace", str(self.ws)]), 0)
        self.assertEqual(self.calls, [("stop", "a"), ("rm", "a")])

    def test_claude_that_cant_run_releases_nothing(self):
        before = self.snapshot()
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("claude")), self.assertRaises(ValueError):
            slots.stop(self.ws, "hq", "a")
        self.assertEqual(self.record()["rows"], {"a": row(item=None, ending=True),
                                                 "b": row(number=2, item="skunkworks/156")})
        self.assertEqual({**self.snapshot(), "slots.json": None}, {**before, "slots.json": None})

    def test_every_target_is_ending_before_the_first_claude_call(self):
        self.item("155")
        self.item("156")
        rows = self.record()["rows"]
        for err in (ValueError("claude stop: timed out"), KeyboardInterrupt()):
            with self.subTest(err=err):
                self.record(rows)
                seen = []

                def fail(*args):
                    seen.append(self.record()["rows"])
                    raise err
                with self.assertRaises(type(err)):
                    self.stop("all", run=fail)
                self.assertEqual(seen[0], {k: {**r, "ending": True} for k, r in rows.items()})
                self.assertEqual(self.check([]), ["remove a", "release a skunkworks/155", "drop a",
                                                  "remove b", "release b skunkworks/156", "drop b"])

    def test_a_failed_slot_keeps_its_row_and_claims_while_the_rest_go(self):
        for case in ("timeout", "still listed"):
            with self.subTest(case=case):
                self.record({k: row(number=n, item=f"skunkworks/{154 + n}") for n, k in enumerate("abc", 1)})
                for n, k in enumerate("abc", 155):
                    self.hold(k, f"skunkworks/{n}")
                removed, failing = set(), True

                def claude(argv, **kw):
                    if failing and case == "timeout" and argv[2] == "b":
                        raise subprocess.TimeoutExpired(argv, 60)
                    if argv[1] == "rm" and not (failing and argv[2] == "b"):
                        removed.add(argv[2])

                def stop_all():
                    with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "hq"}), \
                            mock.patch("subprocess.run", side_effect=claude), \
                            mock.patch.object(slots.sessions, "agents", side_effect=lambda: [
                                {"sessionId": k, "state": "working"} for k in "abc" if k not in removed]), \
                            contextlib.redirect_stderr(io.StringIO()) as stderr:
                        return slots.main(["stop", "all", "--workspace", str(self.ws)]), stderr.getvalue()
                code, err = stop_all()
                self.assertEqual(code, 2)
                self.assertRegex(err, r"^slots: not stopped: b \([^()]*\)\n$")
                self.assertEqual(self.record()["rows"], {"b": row(number=2, item=None, ending=True)})
                self.assertEqual((self.items("a"), self.items("b"), self.items("c")),
                                 ([], [{"scope": "skunkworks/156", "phase": "deliver"}], []))
                failing = False
                self.assertEqual(stop_all(), (0, ""))
                self.assertEqual((self.record()["rows"], self.items("b")), ({}, []))

    def test_a_failed_slots_item_goes_to_another_slot_once_unclaimed(self):
        self.item("156")
        self.hold("b")
        self.assertIsNone(self.assign("a"))
        self.hold("b", "skunkworks/156")
        with self.assertRaises(ValueError):
            self.stop("b", listing=lambda: [{"sessionId": "b", "state": "blocked"}])
        self.assertIsNone(self.assign("a"))
        rows, offered = self.record()["rows"], "skunkworks/156 active sk-1 · 156 develop"
        with self.subTest("stale"):
            self.assertEqual(self.assign("a", now=self.NOW + datetime.timedelta(minutes=26)), offered)
        with self.subTest("released"):
            self.record(rows)
            sessions.release_holder("hq", "b", "skunkworks/156", now=self.NOW, workspace=self.ws)
            self.assertEqual(self.assign("a"), offered)

    def test_an_unreadable_listing_or_a_dead_state_counts_as_stopped(self):
        for listing in (None, [{"sessionId": "a", "state": "failed"}], [{"sessionId": "a", "state": "stopped"}]):
            with self.subTest(listing=listing):
                self.record({"a": row()})
                self.hold("a", "skunkworks/155")
                self.stop("a", listing=lambda: listing)
                self.assertEqual((self.record()["rows"], self.items("a")), ({}, []))


NEW = "sk-1 · 156 define"
RESUME = ("--resume", "a", "--bg", "--name", NEW, "--permission-mode", "auto", "/hq slot skunkworks/156")


class Rename(Slots):
    def setUp(self):
        super().setUp()
        self.item("155", phase="deliver")
        self.item("156", phase="define")
        self.record({"a": row(item="skunkworks/156"), "b": row(number=2)})
        self.calls, self.slept, self.listed = [], [], 0
        self.alive = {"sessionId": "a", "name": NAME, "state": "idle"}
        self.copy = {"sessionId": "c", "name": NEW, "state": "working"}
        self.failing, self.stuck, self.removed = {}, False, set()

    def claude(self, *args):
        self.calls.append(args)
        if args[0] in self.failing:
            raise self.failing[args[0]]
        if args[0] == "rm" and not self.stuck:
            self.removed.add(args[1])

    def listing(self, *listings):
        def read():
            self.listed += 1
            found = listings[min(self.listed, len(listings)) - 1]
            return found and [e for e in found if e["sessionId"] not in self.removed]
        return read

    def rename(self, *listings, target="a", item="skunkworks/156", sid="hq", wait=5):
        return slots.rename(self.ws, sid, target, item, listing=self.listing(*listings), run=self.claude,
                            wait=wait, sleep=self.slept.append, clock=lambda: sum(self.slept),
                            criteria_path=self.criteria)

    def cli(self, *args, listings):
        """The exit code, stdout and stderr, with no rename wait."""
        self.listed = 0
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "hq"}), \
                mock.patch.object(slots, "numbers", return_value={**slots.DEFAULTS, "rename wait": 0}), \
                mock.patch.object(slots.sessions, "agents", side_effect=self.listing(*listings)), \
                mock.patch.object(slots, "claude", side_effect=self.claude), \
                contextlib.redirect_stdout(io.StringIO()) as stdout, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = slots.main([*args, "--workspace", str(self.ws)])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_a_new_id_records_the_copy_and_removes_the_old_session(self):
        copy = {"sessionId": "c", "name": NEW, "state": "working"}
        self.assertEqual(self.rename([self.alive], [self.alive], [self.alive, copy]), "c")
        self.assertEqual(self.calls, [RESUME, ("rm", "a")])
        self.assertEqual(self.record(), {"rows": {"b": row(number=2), "c": row(name=NEW, item="skunkworks/156")},
                                         "runs": entries()})

    def test_the_same_id_renames_the_row_and_removes_nothing(self):
        self.assertEqual(self.rename([self.alive], [{**self.alive, "name": NEW}]), "renamed in place; renames off")
        self.assertEqual(self.calls, [RESUME])
        self.assertEqual(self.record(), {"rows": {"a": row(name=NEW, item="skunkworks/156"), "b": row(number=2)},
                                         "runs": entries(renames="off")})

    def test_not_listed_in_the_rename_wait_removes_the_copy_and_turns_renames_off(self):
        before = self.record()
        self.criteria.write_text(self.criteria.read_text() + "- **Slots:** a renamed copy must list within **4** "
                                                             "seconds (rename wait).\n")
        stray = {"sessionId": "b", "name": NEW, "state": "working"}
        self.assertEqual(self.rename([self.alive, stray], wait=None), "rename failed")
        self.assertEqual((self.calls, sum(self.slept)), ([RESUME, ("rm", NEW)], 4))
        self.assertEqual(self.record(), {**before, "runs": entries(renames="off")})

    def test_a_failed_launch_still_waits_and_records_what_lists(self):
        before, timeout = self.record()["rows"], ValueError("claude --resume: timed out")
        for found, out, calls, rows, renames in (
                (self.copy, "c", [RESUME, ("rm", "a")],
                 {"b": row(number=2), "c": row(name=NEW, item="skunkworks/156")}, "on"),
                ({**self.alive, "name": NEW}, "renamed in place; renames off", [RESUME],
                 {"a": row(name=NEW, item="skunkworks/156"), "b": row(number=2)}, "off")):
            with self.subTest(out=out), contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.record(before)
                self.calls, self.slept, self.listed, self.removed = [], [], 0, set()
                self.failing = {"--resume": timeout}
                self.assertEqual(self.rename([self.alive], [self.alive], [self.alive, found]), out)
                self.assertEqual((self.calls, stderr.getvalue()), (calls, ""))
                self.assertEqual((self.record()["rows"], self.record()["runs"]), (rows, entries(renames=renames)))

    def test_a_failed_rename_warns_when_a_copy_may_still_run(self):
        before = self.record()
        launch, rm = ({c: ValueError(f"claude {c}: timed out")} for c in ("--resume", "rm"))
        removal = ("rm", NEW)
        for failing, last, calls, warned in (
                (launch, [self.alive], [RESUME, removal], True), (launch, None, [RESUME], True),
                ({**launch, **rm}, [self.alive], [RESUME, removal], True), (rm, [self.alive], [RESUME, removal], True),
                ({}, None, [RESUME], True), ({}, [self.alive], [RESUME, removal], False)):
            with self.subTest(failing=list(failing), last=last):
                self.record(before["rows"])
                self.calls, self.failing = [], failing
                code, out, err = self.cli("rename", "a", "skunkworks/156", listings=([self.alive], last))
                self.assertEqual((code, out), (4, "rename failed\n"))
                self.assertRegex(err, rf"^slots: a copy named '{NEW}' may still be running \([^()]*\)\n$"
                                 if warned else r"^$")
                self.assertEqual(self.calls, calls)
                self.assertEqual(self.record(), {**before, "runs": entries(renames="off")})

    def test_an_old_session_not_removed_stays_ending_until_stopped(self):
        before = self.record()["rows"]
        kept = {"b": row(number=2), "c": row(name=NEW, item="skunkworks/156")}
        listings = [self.alive], [self.alive, self.copy]
        for failing, stuck in (({"rm": ValueError("claude rm: timed out")}, False), ({}, True)):
            with self.subTest(stuck=stuck):
                self.record(before)
                self.failing, self.stuck, self.removed = failing, stuck, set()
                code, out, err = self.cli("rename", "a", "skunkworks/156", listings=listings)
                self.assertEqual((code, out), (0, "c\n"))
                self.assertRegex(err, r"^slots: not removed: a \([^()]*\)\n$")
                self.assertEqual(self.record(), {"rows": {**kept, "a": row(item=None, ending=True)},
                                                 "runs": entries()})
                self.failing, self.stuck = {}, False
                self.assertEqual(self.cli("stop", "a", listings=listings[1:]), (0, "", ""))
                self.assertEqual(self.record()["rows"], kept)

    def test_a_rename_cut_short_at_the_removal_never_relaunches_the_old_slot(self):
        self.failing = {"rm": KeyboardInterrupt()}
        with self.assertRaises(KeyboardInterrupt):
            self.rename([self.alive], [self.alive, self.copy])
        self.assertEqual(self.check([self.copy, {"sessionId": "b", "state": "idle"}]), ["remove a", "drop a"])

    def test_renames_off_on_a_later_call_does_nothing(self):
        self.record({"a": row(item="skunkworks/156")}, renames="off")
        before = self.snapshot()
        self.assertEqual(self.rename([self.alive]), "renames off")
        self.assertEqual((self.calls, self.listed, self.snapshot()), ([], 0, before))

    def test_renames_off_in_another_run_renames_normally(self):
        self.assertEqual(self.rename([self.alive], wait=0), "rename failed")
        self.end_grant()
        self.grant("other", "2026-12-27 11:00", "hq (hq one)")
        record = self.record()
        self.assertEqual(record["runs"], entries(renames="off"))
        record["rows"] = {"a": row(grant="other", item="skunkworks/156")}
        slots.path(self.ws).write_text(json.dumps(record))
        copy = {"sessionId": "c", "name": NEW, "state": "working"}
        self.calls, self.listed = [], 0
        self.assertEqual(self.rename([self.alive, copy]), "c")
        self.assertEqual(self.calls, [RESUME, ("rm", "a")])
        record = self.record()
        self.assertEqual((record["runs"], list(record["rows"])), ({}, ["c"]))
        self.assertNotIn("renames off", slots.table(self.ws, [copy], self.NOW, self.criteria, "hq"))

    def test_a_dead_or_unlisted_slot_or_another_item_refused_with_nothing_run(self):
        before = self.snapshot()
        for listing, item in (([{**self.alive, "state": "failed"}], "skunkworks/156"),
                              ([{**self.alive, "state": "stopped"}], "skunkworks/156"),
                              ([{"sessionId": "b", "state": "idle"}], "skunkworks/156"),
                              ([self.alive], "skunkworks/155"), ([self.alive], "skunkworks/15")):
            with self.subTest(listing=listing, item=item), self.assertRaises(ValueError):
                self.rename(listing, item=item)
        with self.assertRaises(ValueError):
            self.rename([self.alive], target="gone")
        with self.assertRaises(slots.Refused):
            self.rename([self.alive], sid="slot")
        self.assertEqual((self.calls, self.snapshot()), ([], before))

    def test_cli_prints_the_outcome_and_is_owner_only(self):
        copy = {"sessionId": "c", "name": NEW, "state": "working"}
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        for sid, args, code, out in (("slot", (), 1, ""), ("hq", ("--session", "hq"), 2, ""), (None, (), 2, ""),
                                     ("hq", (), 0, "c\n"), ("hq", (), 2, "")):
            with self.subTest(sid=sid, args=args, code=code), mock.patch.dict(
                    os.environ, {**env, **({"CLAUDE_CODE_SESSION_ID": sid} if sid else {})}, clear=True), \
                    mock.patch.object(slots.sessions, "agents", side_effect=self.listing([self.alive, copy])), \
                    mock.patch.object(slots, "claude", side_effect=self.claude), \
                    contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(slots.main(["rename", "a", "skunkworks/156", *args, "--workspace", str(self.ws)]),
                                 code)
                self.assertEqual(stdout.getvalue(), out)
        self.assertEqual(self.calls, [RESUME, ("rm", "a")])
        self.record({"c": row(item="skunkworks/156")}, renames="off")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "hq"}), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(slots.main(["rename", "c", "skunkworks/156", "--workspace", str(self.ws)]), 4)
        self.assertEqual(stdout.getvalue(), "renames off\n")


class SeveralRuns(Runs):
    """Run a, of project p and owned by ha, with slot sa on p/001; run b, of q and owned by hb, with sb on q/001. Each
    project also has the active items 002 and 003."""

    HQS = (("ha", "a", "p", "sa", "sb"), ("hb", "b", "q", "sb", "sa"))

    def setUp(self):
        super().setUp()
        for project in "pq":
            for n in ("001", "002", "003"):
                self.item(project, n)
            (self.ws / f"projects/{project}/project.md").write_text("## Mode\nAutonomy allowed: yes\n")
        self.calls, self.listing = [], []
        for name, value in (("claude", self.claude),
                            ("numbers", lambda *args: {**NUMBERS, "launch wait": 0, "rename wait": 0})):
            patch = mock.patch.object(slots, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(sessions, "agents", side_effect=lambda: self.listing)
        self.agents = patch.start()
        self.addCleanup(patch.stop)

    def claude(self, *args):
        self.calls.append(args)
        if args[0] == "rm":
            self.listing = [e for e in self.listing or [] if e["sessionId"] != args[1]]

    def item(self, project, n, status="active", meta="", log="created"):
        folder = self.ws / f"projects/{project}/items/{n}-x"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "item.md").write_text(f'---\nid: "{n}"\ntitle: t\nkind: feature\nstatus: {status}\nphase: develop\n'
                                        f"size: S\ncreated: 2026-12-01\n{meta}---\n\n## Log\n- 2026-12-01: {log}\n")

    def both(self, hours, **b):
        sessions._unlink(*self.ws.glob("sessions/*.json"))
        self.run_file("a", "p", owner="ha", hours=hours["a"])
        self.run_file("b", "q", owner="hb", hours=hours["b"], **b)
        self.record(sa=self.row("a"), sb=self.row("b"))
        self.hold("sa", "p/001")
        self.hold("sb", "q/001")
        self.listing = [self.lists("sa", "p-1 · 001 develop"), self.lists("sb", "q-1 · 001 develop")]
        self.calls.clear()

    def row(self, run, project=None, number=1, item="001", owner=None, **extra):
        project = project or {"a": "p", "b": "q"}[run]
        return {"project": project, "number": number, "name": f"{project}-{number} · {item or '001'} develop",
                "item": item and f"{project}/{item}", "owner": {"id": owner or f"h{run}", "name": None}, "grant": run,
                "listed": True, "replaced": False, "ending": False, **extra}

    def record(self, runs=None, places=None, **rows):
        slots.path(self.ws).write_text(json.dumps({"rows": rows, "runs": runs or {},
                                                   **({"places": places} if places else {})}))

    def rows(self):
        return json.loads(slots.path(self.ws).read_text())["rows"]

    def hold(self, sid, *items, minutes=1):
        seen = self.ago(minutes=minutes).isoformat()
        (self.ws / "sessions").mkdir(exist_ok=True)
        (self.ws / f"sessions/{sid}.json").write_text(json.dumps(
            {"id": sid, "started": seen, "seen": seen, "projects": [],
             "items": [{"scope": i, "phase": "develop"} for i in items]}))

    def held(self, sid):
        return [i["scope"] for i in json.loads((self.ws / f"sessions/{sid}.json").read_text())["items"]]

    @staticmethod
    def lists(sid, name="x", state="working"):
        return {"sessionId": sid, "name": name, "state": state}

    def cli(self, sid, *args):
        """(exit code, stdout, stderr) of the slots.py, or for claim and release sessions.py, command run by sid."""
        out, err = io.StringIO(), io.StringIO()
        module = sessions if args[0] in ("claim", "release") else slots
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
            if sid:
                os.environ["CLAUDE_CODE_SESSION_ID"] = sid
            code = module.main([*args, "--workspace", str(self.ws)])
        return code, out.getvalue(), err.getvalue()

    def state(self):
        return self.files(), slots.path(self.ws).read_bytes(), {
            p.name: p.read_bytes() for p in self.ws.glob("sessions/*.json")}

    def refused(self, code, sid, *args):
        """Runs the command, which must exit with code, changing nothing, and returns its stderr."""
        before = self.state()
        self.calls.clear()
        got, out, err = self.cli(sid, *args)
        self.assertEqual((got, out), (code, ""), err)
        self.assertTrue(err)
        self.assertEqual((self.state(), self.calls), (before, []))
        return err

    def does(self, sid, *args):
        """Runs the command, which must exit 0 with nothing on stderr, and returns its stdout."""
        code, out, err = self.cli(sid, *args)
        self.assertEqual((code, err), (0, ""))
        return out


class OwnRun(SeveralRuns):
    def each(self):
        """Each hq with its run, project and slot, and the other run's slot; both runs as set up, either the newer."""
        for hours in self.ORDERS:
            for case in self.HQS:
                self.both(hours)
                others = self.rows()[case[4]]
                yield case
                self.assertEqual((self.rows()[case[4]], self.held(case[4])), (others, [others["item"]]), (hours, case))

    def test_table_and_check_cover_the_callers_run(self):
        for hq, run, p, mine, other in self.each():
            for sid in (hq, mine):
                lines = self.does(sid, "table").splitlines()
                self.assertEqual((lines[0].split(" | ")[0], len(lines)), ("| Slot", 3))
                self.assertIn(f"| {p}-1 · 001 develop | {p}/001 |", lines[2])
            self.listing = []
            for sid in (hq, mine):
                self.assertEqual(self.does(sid, "check"), f"remove {mine}\nreplace {mine} {p}/001\n")
            self.assertEqual(self.does(mine, "owner"), f"{hq} {hq}\n")

    def test_plan_add_next_and_rename(self):
        for hq, run, p, mine, _ in self.each():
            self.assertEqual(self.does(hq, "plan", p, "1"), f"{p}/002 active {p}-2 · 002 develop\n")
            self.listing.append(self.lists("new", f"{p}-2 · 002 develop"))
            self.assertEqual(self.does(hq, "add", f"{p}-2 · 002 develop", f"{p}/002"), "new\n")
            self.assertEqual(self.rows()["new"], self.row(run, number=2, item="002"))
            self.assertEqual(self.does(hq, "next", mine), f"{p}/003 active {p}-1 · 003 develop\n")
            self.assertEqual(self.rows()[mine]["item"], f"{p}/003")
            self.listing = [self.lists("copy", f"{p}-1 · 003 develop"), self.lists(mine)]
            self.assertEqual(self.does(hq, "rename", mine, f"{p}/003"), "copy\n")
            self.assertEqual(self.rows()["copy"], self.row(run, item="003", name=f"{p}-1 · 003 develop"))
            self.assertNotIn(mine, self.rows())

    def test_replacing_a_slot(self):
        for hq, run, p, mine, _ in self.each():
            self.listing = [self.lists("new", f"{p}-1 · 001 develop")]
            self.does(hq, "add", f"{p}-1 · 001 develop", f"{p}/001", "--replaces", mine)
            self.does(hq, "claim", f"{p}/001", "--replace", mine, "--to", "new")
            self.assertEqual((self.held(mine), self.held("new")), ([], [f"{p}/001"]))
            self.does(hq, "drop", mine)
            self.assertEqual(self.rows()["new"], self.row(run))
            runs = json.loads(slots.path(self.ws).read_text())["runs"]
            self.assertEqual({k: list(v["relaunches"]) for k, v in runs.items()}, {run: [f"{p}/1"]})

    def test_end_release_and_stop_one_slot(self):
        for hq, _, p, mine, _ in self.each():
            self.does(hq, "end", mine)
            self.assertTrue(self.rows()[mine]["ending"])
            self.does(hq, "release", f"{p}/001", "--holder", mine)
            self.assertEqual(self.held(mine), [])
            self.does(hq, "stop", mine)
            self.assertEqual(self.calls, [("stop", mine), ("rm", mine)])
            self.assertNotIn(mine, self.rows())

    def test_adopt_end_all_and_stop_all_take_only_the_callers_rows(self):
        for hq, run, _, mine, other in self.each():
            self.record(**{mine: self.row(run, owner="before"), other: self.rows()[other]})
            self.does(hq, "adopt")
            self.assertEqual(self.rows()[mine]["owner"]["id"], hq)
            self.does(hq, "end", "all")
            self.assertTrue(self.rows()[mine]["ending"])
            self.does(hq, "stop", "all")
            self.assertEqual((self.calls, list(self.rows())), ([("stop", mine), ("rm", mine)], [other]))

    def test_another_active_runs_slot_is_refused(self):
        for hq, _, p, mine, other in self.each():
            q = "q" if p == "p" else "p"
            for state in ("in charge", "silent"):
                self.seen(f"h{'b' if hq == 'ha' else 'a'}", self.SEEN[state])
                self.listing = []
                for args in (("next", other), ("rename", other, f"{q}/001"), ("end", other), ("stop", other),
                             ("drop", other), ("add", f"{q}-1 · 001 develop", f"{q}/001", "--replaces", other),
                             ("add", f"{q}-1 · 001 develop", f"{q}/001", "--renames", other),
                             ("add", f"{q}-2 · 002 develop", f"{q}/002"),
                             ("release", f"{q}/001", "--holder", other),
                             ("claim", f"{q}/001", "--replace", other, "--to", mine)):
                    with self.subTest(args=args, state=state):
                        self.assertIn("is in charge" if state == "in charge" else "take it over first",
                                      self.refused(1, hq, *args))

    def test_a_replacement_stays_in_its_slots_project_and_run(self):
        self.both(self.ORDERS[0])
        self.assertIn("sa isn't a slot of q",
                      self.refused(2, "ha", "add", "q-1 · 001 develop", "q/001", "--replaces", "sa"))
        self.run_file("b", "q", owner="ha")
        self.record(sa=self.row("a", replaced=True), new={**self.row("b", owner="ha"), "item": "p/001"})
        self.refused(2, "ha", "claim", "p/001", "--replace", "sa", "--to", "new")


class WhichRun(SeveralRuns):
    def test_table_from_a_plain_terminal_covers_every_active_run(self):
        self.both(self.ORDERS[0])
        self.run_file("old", "r", owner="ha", ended=True, hours=9)
        self.record({"b": {"relaunches": {}, "renames": "off"}}, sa=self.row("a"), sb=self.row("b"),
                    left=self.row("old", "r", owner="ha"))
        self.hold("sb", "q/001", minutes=40)
        self.assertEqual(self.does(None, "table").splitlines(), [
            "| Project | Slot | Item | Phase | State | Status | Seen | Waiting on |",
            "|---|---|---|---|---|---|---|---|",
            "| p | p-1 · 001 develop | p/001 | develop | working | - | 1m ago | claude |",
            "| q | q-1 · 001 develop | q/001 | develop | working | - | 40m ago (stale) | claude |",
            "renames off in b: slot rename doesn't take effect"])
        self.assertEqual(self.does(None, "table", "--run", "p"), self.does("ha", "table"))
        for run in "ab":
            self.run_file(run, "p", owner=f"h{run}", ended=True)
        self.assertEqual(self.does(None, "table"), "No slots.\n")

    def test_several_runs_are_listed_never_guessed(self):
        self.both(self.ORDERS[0])
        listed = "several active runs: b (q), a (p); name a project or run id with --run"
        for args in (("table",), ("check",), ("end", "all"), ("stop", "all"), ("adopt",)):
            self.run_file("b", "q", owner="hb")
            with self.subTest(args=args):
                self.assertIn(listed, self.refused(2, "window", *args))
                self.run_file("b", "q", owner="ha")
                self.assertIn(listed, self.refused(2, "ha", *args))
        self.assertIn(listed, self.refused(2, None, "check"))

    def test_run_names_the_run_acted_on(self):
        for named, mine, other in (("a", "sa", "sb"), ("p", "sa", "sb"), ("b", "sb", "sa")):
            with self.subTest(named=named):
                self.both(self.ORDERS[0])
                self.run_file("b", "q", owner="ha")
                self.listing = []
                self.assertEqual(self.does("ha", "table", "--run", named).splitlines()[2].split(" | ")[0],
                                 f"| {self.rows()[mine]['name']}")
                self.assertTrue(self.does("ha", "check", "--run", named).startswith(f"remove {mine}\nreplace {mine} "))
                self.does("ha", "adopt", "--run", named)
                self.does("ha", "end", "all", "--run", named)
                self.assertEqual({k: r["ending"] for k, r in self.rows().items()}, {mine: True, other: False})
                self.does("ha", "stop", "all", "--run", named)
                self.assertEqual(list(self.rows()), [other])
        self.refused(2, "ha", "end", "sa", "--run", "a")
        for args in (("table",), ("check",), ("end", "all"), ("stop", "all"), ("adopt",)):
            with self.subTest(args=args):
                self.assertIn("no active run for 'r'", self.refused(3, "ha", *args, "--run", "r"))

    def test_a_project_no_active_run_holds_has_no_active_run(self):
        self.both(self.ORDERS[0], ended=True)
        for sid in ("ha", "hb"):
            for args in (("plan", "q", "1"), ("add", "q-2 · 002 develop", "q/002")):
                with self.subTest(sid=sid, args=args):
                    self.assertIn("no active run for 'q'", self.refused(3, sid, *args))

    def test_an_ended_runs_hq_and_slot_see_only_its_rows(self):
        self.both(self.ORDERS[0], ended=True)
        self.listing = []
        for sid in ("hb", "sb"):
            with self.subTest(sid=sid):
                self.assertEqual(self.does(sid, "table").splitlines()[2].split(" | ")[0], "| q-1 · 001 develop")
                self.assertEqual(self.does(sid, "check"), "remove sb\nreplace sb q/001\n")
        for args in (("next", "sb"), ("rename", "sb", "q/001"), ("adopt",),
                     ("add", "q-1 · 001 develop", "q/001", "--replaces", "sb")):
            with self.subTest(args=args):
                self.assertIn("no active run", self.refused(3, "hb", *args))
        self.does("hb", "stop", "all")
        self.assertEqual((list(self.rows()), self.does("hb", "table"), self.does("hb", "check")),
                         (["sa"], "No slots.\n", ""))
        for command in ("end", "stop"):
            self.does("hb", command, "all")
        self.assertEqual(self.rows(), {"sa": self.row("a")})

    def test_an_hq_that_ended_two_runs_sees_the_last_ones_slots_and_names_the_others(self):
        early, late = "2026-12-15 10:00", "2026-12-15 11:00"
        for hours in self.ORDERS:
            for last, mine, first, other in (("a", "sa", "b", "sb"), ("b", "sb", "a", "sa")):
                for left in ((mine,), (other,), (mine, other)):
                    with self.subTest(hours=hours, last=last, left=left):
                        self.both(hours)
                        for run, project in (("a", "p"), ("b", "q")):
                            self.run_file(run, project, owner="ha", hours=hours[run],
                                          ended=late if run == last else early)
                        self.run_file("c", "r", owner="hc")
                        self.seen("ha")
                        rows = {"sa": self.row("a"), "sb": self.row("b", owner="ha")}
                        self.record(**{sid: rows[sid] for sid in left})
                        for args, sid in (((), mine), (("--run", last), mine), (("--run", first), other)):
                            table = self.does("ha", "table", *args)
                            self.assertEqual([s for s in rows if f"| {rows[s]['item']} |" in table],
                                             [sid] if sid in left else [], args)
                        self.refused(3, "ha", "stop", "all", "--run", "p" if first == "a" else "q")
                        self.refused(3, "ha", "adopt", "--run", first)
                        if other in left:
                            self.refused(1, "window", "stop", "all", "--run", first)
                        self.does("ha", "stop", "all", "--run", first)
                        self.assertEqual(list(self.rows()), [sid for sid in left if sid == mine])
                        self.does("ha", "stop", "all")
                        self.assertEqual(self.rows(), {})

    def test_an_hq_with_leftover_rows_acts_on_the_run_it_takes_over(self):
        self.both(self.ORDERS[0], ended=True)
        self.run_file("c", "r", owner="hb")
        self.assertEqual(self.does("hb", "table"), "No slots.\n")
        self.does("hb", "end", "all")
        self.assertFalse(self.rows()["sb"]["ending"])
        self.does("hb", "end", "sb")
        self.assertTrue(self.rows()["sb"]["ending"])

    def test_the_only_active_run_shows_to_a_session_with_none(self):
        self.both(self.ORDERS[0], ended=True)
        self.assertEqual(self.does("window", "table"), self.does("ha", "table"))
        self.assertIn("take it over first", self.refused(1, "window", "end", "all"))
        self.run_file("a", "p", owner="ha", ended=True)
        for command in ("table", "check"):
            self.assertIn("no active run", self.refused(3, "window", command))

    def test_older_overlapping_run_starts_nothing_in_the_shared_project(self):
        self.run_file("a", "p", "q", owner="ha", hours=2)
        self.run_file("new", "p", owner="hn", hours=1)
        self.item("q", "001", "proposed")
        for n in ("002", "003"):
            self.item("q", n, "done")
        self.record(s1=self.row("a", item=None), s2=self.row("a", "q", item=None))
        self.assertEqual(self.does("ha", "next", "s1"), "none\n")
        before = slots.path(self.ws).read_bytes()
        self.assertEqual(self.does("ha", "plan", "q", "1"), "q/001 proposed q-2 · 001 develop\n")
        slots.path(self.ws).write_bytes(before)
        self.assertEqual(self.does("ha", "next", "s2"), "q/001 proposed q-1 · 001 develop\n")
        self.listing = [self.lists("s3", "p-2 · 001 develop")]
        self.refused(1, "ha", "add", "p-2 · 001 develop", "p/001")
        self.does("hn", "add", "p-2 · 001 develop", "p/001")
        self.assertEqual(self.rows()["s3"]["grant"], "new")


class Leftovers(SeveralRuns):
    """The rows of run b, which has ended, beside ha's active run a."""

    SLOTS = {"working": ("q/001", "working"), "finished": (None, "idle"), "dead": ("q/001", "stopped"),
             "itemless": ("q/001", "working")}

    def left(self, slot, owner="in charge", listing=True):
        """Slot sb of the ended run in that state, its owner hb in that one."""
        self.both(self.ORDERS[0], ended=True)
        self.seen("hb", self.SEEN[owner])
        holds, state = self.SLOTS[slot]
        self.hold("sb", *[holds] if holds else [])
        self.record(sa=self.row("a"), sb=self.row("b", item=None if slot == "itemless" else "001"))
        self.listing = [self.lists("sa"), self.lists("sb", state=state)] if listing else None

    def clears(self, sid, slot, owner, listing, new=False):
        """Whether sid may end, drop, release and stop the slot: all four or none. With new, hc owns an active run c of
        the project."""
        done = []
        for args in (("end", "sb"), ("drop", "sb"), ("release", "q/001", "--holder", "sb"), ("stop", "sb")):
            self.left(slot, owner, listing)
            if new:
                self.run_file("c", "q", owner="hc")
            before = self.state(), []
            code, _, err = self.cli(sid, *args)
            self.assertIn(code, (0, 1), err)
            if code:
                self.assertEqual((self.state(), self.calls), before)
            elif args[0] == "end":
                self.assertEqual(self.rows()["sb"]["owner"]["id"], sid)
            elif args[0] == "drop":
                self.assertEqual(list(self.rows()), ["sa"])
            done.append(not code)
        self.assertEqual(len(set(done)), 1, done)
        return done[0]

    def cases(self):
        for owner in self.SEEN:
            for slot in self.SLOTS:
                for listing in (True, False):
                    yield owner, slot, listing, slot in ("finished", "itemless") or slot == "dead" and listing

    def test_the_named_owner_clears_any_and_another_hq_only_an_absent_ones_idle_or_dead(self):
        for owner, slot, listing, idle in self.cases():
            with self.subTest(owner=owner, slot=slot, listing=listing):
                got = {sid: self.clears(sid, slot, owner, listing) for sid in ("hb", "ha", "window")}
                self.assertEqual(got, {"hb": True, "ha": owner != "in charge" and idle, "window": False})

    def test_once_a_new_run_holds_the_project_only_its_owner_clears(self):
        for owner, slot, listing, idle in self.cases():
            with self.subTest(owner=owner, slot=slot, listing=listing):
                got = {sid: self.clears(sid, slot, owner, listing, new=True) for sid in ("hc", "hb", "ha")}
                self.assertEqual(got, {"hc": idle, "hb": False, "ha": False})
        self.run_file("c", "q")
        self.assertIn("take it over first", self.refused(1, "hb", "stop", "sb"))

    def test_an_hq_that_owns_the_ended_run_and_the_new_one_may_stop_a_working_slot(self):
        self.left("working")
        self.run_file("c", "q", owner="hb")
        self.does("hb", "stop", "sb")
        self.assertEqual((self.calls, list(self.rows()), self.held("sb")), ([("stop", "sb"), ("rm", "sb")], ["sa"], []))

    def test_a_silent_slot_that_isnt_dead_and_holds_its_item_is_left_to_finish(self):
        self.left("working", "gone")
        self.hold("sb", "q/001", minutes=40)
        self.assertIn("sb still works on q/001", self.refused(1, "ha", "stop", "sb"))

    def test_a_slot_whose_run_file_is_gone_is_left_over_too(self):
        self.left("finished", "silent")
        (self.ws / "grants/b.md").unlink()
        self.does("ha", "end", "sb")
        self.assertEqual(self.rows()["sb"]["owner"]["id"], "ha")

    def test_another_hq_stops_a_dead_slot_to_the_end(self):
        self.left("dead", "gone")
        self.does("ha", "stop", "sb")
        self.assertEqual((self.calls, list(self.rows()), self.held("sb")), ([("stop", "sb"), ("rm", "sb")], ["sa"], []))

    def test_a_row_taken_to_clear_stays_the_takers_when_its_owner_returns(self):
        self.left("dead", "silent")
        self.does("ha", "end", "sb")
        for hq in ("ha", "hb"):
            self.seen(hq)
        self.listing = None
        self.assertIn("ha's to clear", self.refused(1, "hb", "end", "sb"))
        self.does("ha", "release", "q/001", "--holder", "sb")
        self.does("ha", "drop", "sb")

    def test_all_takes_the_rows_allowed_and_refuses_when_none_is(self):
        self.run_file("b", "q", "r", owner="hb", ended=True)
        self.run_file("c", "r", owner="hc")
        rows = {"sq": self.row("b"), "sr": self.row("b", "r")}
        for command in ("end", "stop"):
            with self.subTest(command=command):
                self.record(**rows)
                self.does("hb", command, "all")
                self.assertEqual(self.rows(), {"sr": rows["sr"], **({"sq": {**rows["sq"], "ending": True}}
                                                                    if command == "end" else {})})
                self.record(sr=rows["sr"])
                self.assertIn("doesn't own run c", self.refused(1, "hb", command, "all"))

    def test_the_listing_is_read_only_when_needed_and_never_under_the_lock(self):
        def unlocked():
            with reserve_id.workspace_lock(self.ws, 0):
                return self.listing
        self.agents.side_effect = unlocked
        for slot, sid, reads in (("dead", "ha", 1), ("finished", "ha", 0), ("dead", "hb", 0), ("dead", "window", 0)):
            for args in (("end", "sb"), ("drop", "sb"), ("release", "q/001", "--holder", "sb")):
                with self.subTest(slot=slot, sid=sid, args=args):
                    self.left(slot, "gone")
                    self.agents.reset_mock()
                    self.assertEqual(self.cli(sid, *args)[0], int(sid == "window"))
                    self.assertEqual(self.agents.call_count, reads)

    def test_a_claim_moves_only_within_an_active_run(self):
        self.left("dead")
        self.record(sb=self.row("b", replaced=True), new=self.row("b"))
        self.assertIn("has ended", self.refused(1, "hb", "claim", "q/001", "--replace", "sb", "--to", "new"))


class Limits(SeveralRuns):
    """What one run comes to leaves the other's slots as they were."""

    def seen_by(self, hq, project, slot):
        """What the hq reads of its run, its plan and its next pick, each on a copy of the record."""
        kept, got = slots.path(self.ws).read_bytes(), []
        for args in (("table",), ("check",), ("plan", project, "3"), ("next", slot)):
            got.append(self.does(hq, *args))
            slots.path(self.ws).write_bytes(kept)
        data = json.loads(kept)
        return got, data["rows"][slot], data["runs"].get({"ha": "a", "hb": "b"}[hq])

    def started(self, run, project):
        path = self.ws / f"grants/{run}.md"
        path.write_text(path.read_text().replace("## Ended", "".join(
            f"- 2026-12-27 10:30: {project}/{n} started\n" for n in range(100, 105)) + "\n## Ended"))

    def test_an_end_a_lapse_a_limit_or_a_failure_in_one_run_changes_nothing_in_the_other(self):
        def replacements(hq, run, p, mine):
            for _ in range(3):
                self.cli(hq, "add", f"{p}-1 · 001 develop", f"{p}/001", "--replaces", mine)
            self.assertIn("escalate", self.does(hq, "check"))

        def renames(hq, run, p, mine):
            alive, self.listing = self.listing, [self.lists(mine)]
            self.assertEqual(self.cli(hq, "rename", mine, f"{p}/001")[0], 4)
            self.listing = alive
        changes = {
            "ended": lambda hq, run, p, mine: self.run_file(run, p, owner=hq, ended=True),
            "ended, rows cleared": lambda hq, run, p, mine: (
                self.run_file(run, p, owner=hq, ended=True), self.does(hq, "stop", "all")),
            "lapsed": lambda hq, run, p, mine: self.run_file(run, p, owner=hq, hours=13),
            "future start": lambda hq, run, p, mine: self.run_file(run, p, owner=hq, hours=-1),
            "starts cap": lambda hq, run, p, mine: self.started(run, p),
            "restart budget": replacements, "renames off": renames}
        for hours in self.ORDERS:
            for (hq, run, p, mine, _), (hq2, run2, q, other, _) in (self.HQS, self.HQS[::-1]):
                for name, change in changes.items():
                    with self.subTest(hours=hours, run=run, change=name):
                        self.both(hours)
                        for project in "pq":
                            self.item(project, "003", "proposed")
                        self.listing = []
                        self.record({r: {"relaunches": {f"{x}/1": [self.ago(minutes=5).isoformat()]}, "renames": "on"}
                                     for r, x in (("a", "p"), ("b", "q"))}, sa=self.row("a"), sb=self.row("b"))
                        before = self.seen_by(hq2, q, other)
                        self.assertEqual(before[0][1:], [
                            f"remove {other}\nreplace {other} {q}/001\n",
                            f"{q}/002 active {q}-2 · 002 develop\n{q}/003 proposed {q}-3 · 003 develop\n"
                            f"only 2 of 3: no other item in {q} waits on Claude or can start\n",
                            f"{q}/002 active {q}-1 · 002 develop\n"])
                        change(hq, run, p, mine)
                        self.assertEqual(self.seen_by(hq2, q, other), before)

    def test_a_lapsed_runs_dead_slots_are_released_whichever_run_is_newer(self):
        for lapsed in (13, -1):
            with self.subTest(lapsed=lapsed):
                self.both({"a": lapsed, "b": 1})
                self.listing = []
                self.assertEqual(self.does("ha", "check"), "remove sa\nrelease sa p/001\ndrop sa\n")
                self.assertTrue(self.does("ha", "plan", "p", "1").startswith("only 0 of 1: the grant has lapsed"))
                self.assertEqual(self.does("ha", "next", "sa"), "none\n")


class Places(SeveralRuns):
    """Each run's slot on its project's 001, so two of the three places of the slot total are taken."""

    def setUp(self):
        super().setUp()
        self.now = datetime.datetime.now()

    def each(self):
        """Each hq with its run, project and slot, and the other run's hq, project and slot; either run the newer."""
        for hours in self.ORDERS:
            for (hq, run, p, mine, other), (hq2, _, q, *_) in (self.HQS, self.HQS[::-1]):
                self.both(hours)
                yield hq, run, p, mine, hq2, q, other

    def place(self, run, item="002", number=2, minutes=0, seconds=0, total=None, project=None):
        project = project or {"a": "p", "b": "q"}[run]
        at = self.now - datetime.timedelta(minutes=minutes, seconds=seconds)
        return {f"{project}/{item}": {"project": project, "number": number, "total": total, "run": run,
                                      "name": f"{project}-{number} · {item} develop",
                                      "at": at.astimezone(datetime.timezone.utc).isoformat()}}

    def fill(self, *places, **rows):
        """The record with both slots' rows, but for those given as None, and these rows and places."""
        rows = {"sa": self.row("a"), "sb": self.row("b"), **rows}
        self.record(places={k: v for p in places for k, v in p.items()}, **{k: r for k, r in rows.items() if r})

    def places(self):
        return json.loads(slots.path(self.ws).read_text()).get("places", {})

    def plan(self, hq, project, n=1, total=None, listing=()):
        return slots.plan(self.ws, hq, project, n, self.now, total=total, listing=lambda: listing)

    def add(self, hq, item="002", number=2, new="new", listed=True, **kw):
        project = {"ha": "p", "hb": "q"}[hq]
        name = f"{project}-{number} · {item} develop"
        return slots.add(self.ws, hq, name, f"{project}/{item}", wait=0, now=self.now,
                         listing=lambda: [self.lists(new, name)] if listed else [], **kw)

    def no_place(self, why, *args, **kw):
        """The add must record nothing, for that reason."""
        rows = self.rows()
        with self.assertRaises(slots.NoPlace) as got:
            self.add(*args, **kw)
        self.assertEqual((str(got.exception), got.exception.sid), (why, "new"))
        self.assertEqual(self.rows(), rows)

    def test_a_planned_place_is_no_other_starts_and_becomes_the_slots_row(self):
        for hq, run, p, mine, hq2, q, _ in self.each():
            self.assertEqual(self.does(hq, "plan", p, "1"), f"{p}/002 active {p}-2 · 002 develop\n")
            place = self.places()[f"{p}/002"]
            self.assertLess(abs(self.ago() - datetime.datetime.fromisoformat(place.pop("at"))),
                            datetime.timedelta(minutes=1))
            self.assertEqual(place, {"project": p, "number": 2, "name": f"{p}-2 · 002 develop", "run": run,
                                     "total": None})
            self.assertEqual(self.does(hq2, "plan", q, "1"), f"{q}/002 active {q}-2 · 002 develop\n")
            self.assertEqual(self.does(hq, "next", mine), f"{p}/003 active {p}-1 · 003 develop\n")
            self.listing.append(self.lists("new", f"{p}-2 · 002 develop"))
            self.assertEqual(self.does(hq, "add", f"{p}-2 · 002 develop", f"{p}/002"), "new\n")
            self.assertEqual(self.rows()["new"], self.row(run, number=2, item="002"))
            self.assertEqual(list(self.places()), [f"{q}/002"])

    def test_another_run_that_takes_the_project_over_skips_the_place(self):
        for hours in (1, 3):
            with self.subTest(hours=hours):
                self.both({"a": 2, "b": 2})
                self.fill(self.place("a"))
                self.run_file("a", "p", "r", owner="ha", hours=2 if hours == 1 else 13)
                self.run_file("c", "p", owner="hc", hours=hours)
                self.assertEqual(self.plan("hc", "p"), ["p/003 active p-3 · 003 develop"])

    def test_a_start_nobody_asked_for_needs_a_place_under_the_total(self):
        for hq, _, p, _, hq2, q, _ in self.each():
            full = f"no place free: 3 of 3 taken ({'p 2, q 1' if p == 'p' else 'p 1, q 2'})"
            self.assertEqual(self.does(hq, "plan", p, "2", "--total"),
                             f"{p}/002 active {p}-2 · 002 develop\nonly 1 of 2: {full}\n")
            self.assertEqual(self.places()[f"{p}/002"]["total"], 3)
            self.assertEqual(self.does(hq2, "plan", q, "1", "--total"), f"only 0 of 1: {full}\n")
            self.assertEqual(self.does(hq2, "plan", q, "2", "--total", "4"),
                             f"{q}/002 active {q}-2 · 002 develop\n"
                             "only 1 of 2: no place free: 4 of 4 taken (p 2, q 2)\n")
            self.assertEqual(self.places()[f"{q}/002"]["total"], 4)

    def test_a_start_the_user_asked_for_gets_its_place_past_the_total_and_counts(self):
        for hq, _, p, _, hq2, q, _ in self.each():
            self.assertEqual(len(self.plan(hq, p, 2)), 2)
            self.assertEqual(self.plan(hq2, q), [f"{q}/002 active {q}-2 · 002 develop"])
            self.assertEqual(self.plan(hq2, q, 2, total=5)[1:], [
                f"only 1 of 2: no place free: 5 of 5 taken ({'p 3, q 2' if p == 'p' else 'p 2, q 3'})"])
            self.assertEqual(self.plan(hq2, q, 2), [f"{q}/002 active {q}-2 · 002 develop",
                                                    f"{q}/003 active {q}-3 · 003 develop"])

    def test_which_rows_and_places_count(self):
        for hours in self.ORDERS:
            self.both(hours)
            self.run_file("old", "r", ended=True, hours=9)
            for case, counted, places, rows in (
                    ("another active run's", True, [], {"x": self.row("b", number=2, item="003")}),
                    ("an ended run's", True, [], {"x": self.row("old", "r")}),
                    ("a run's whose file is gone", True, [], {"x": self.row("gone", "r")}),
                    ("ending", True, [], {"x": self.row("a", number=3, item="003", ending=True)}),
                    ("without an item", False, [], {"x": self.row("a", number=3, item=None)}),
                    ("replaced", False, [], {"x": self.row("a", number=3, item="003", replaced=True)}),
                    ("replaced, its item on the replacement", False, [], {"x": self.row("b", replaced=True)}),
                    ("an open place", True, [self.place("b", "003", 3, minutes=9, seconds=59)], {}),
                    ("a place run out", False, [self.place("b", "003", 3, minutes=10)], {}),
                    ("a place of an ended run", False, [self.place("old", project="r")], {}),
                    ("a place of a run whose file is gone", False, [self.place("gone", project="r")], {})):
                with self.subTest(hours=hours, case=case):
                    self.fill(*places, **rows)
                    got = self.plan("ha", "p", total=3)
                    self.assertEqual("no place free: 3 of 3 taken" in got[0], counted, got)
                    self.assertEqual("p/002" in self.places(), not counted)

    def test_next_rename_and_replacements_keep_their_place_at_a_full_total(self):
        for hq, run, p, mine, _, q, other in self.each():
            third = self.row(run, number=2, item="002")

            def still_full():
                self.assertIn("no place free: 3 of 3 taken", self.plan(hq, p, total=3)[-1])
            self.fill(third=third)
            self.assertEqual(self.does(hq, "next", mine), f"{p}/003 active {p}-1 · 003 develop\n")
            still_full()
            self.listing = [self.lists("copy", f"{p}-1 · 003 develop"), self.lists(mine)]
            self.assertEqual(self.does(hq, "rename", mine, f"{p}/003"), "copy\n")
            still_full()
            self.assertEqual(self.add(hq, "003", 1, "again", replaces="copy"), "again")
            still_full()
            self.assertEqual(self.add(hq, "003", 1, "fresh", renames="again"), "fresh")
            still_full()

    RACER = """if True:
        import sys, time
        sys.path.insert(0, sys.argv[1])
        import slots
        for line in sys.stdin:
            at, *args = line.split()
            while time.time() < float(at):
                pass
            slots.main(["plan", *args, "--workspace", sys.argv[2]])
            print("end", flush=True)
        """

    def test_two_hqs_asking_at_once_for_the_last_place_never_both_get_it(self):
        racers = [subprocess.Popen(["python3", "-I", "-c", self.RACER, str(ROOT / "scripts"), str(self.ws)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                   env={**os.environ, "CLAUDE_CODE_SESSION_ID": hq}) for hq in ("ha", "hb")]
        def kill():
            for racer in racers:
                racer.kill()

        def answer(racer):
            out = []
            while (line := racer.stdout.readline()) != "end\n":
                self.assertTrue(line, "a racer died or hung")
                out.append(line)
            return "".join(out)
        limit = threading.Timer(120, kill)
        limit.start()
        for racer in racers:
            self.addCleanup(racer.communicate)
        self.addCleanup(kill)
        self.addCleanup(limit.cancel)
        for total, more in (((), {}), (("--total", "5"), {
                "x": self.row("a", number=5, item="005"), "y": self.row("b", number=5, item="005")})):
            most, lost = 3 + len(more), 0
            for n in range(50):
                self.both(self.ORDERS[n % 2])
                self.fill(**more)
                at = time.time() + 0.01
                for racer, project in zip(racers, "pq"):
                    racer.stdin.write(" ".join([str(at), project, "1", *(total or ["--total"])]) + "\n")
                    racer.stdin.flush()
                got = [answer(racer) for racer in racers]
                won = [p for p, out in zip("pq", got) if out == f"{p}/002 active {p}-2 · 002 develop\n"]
                self.assertEqual(len(won), 1, (total, n, got))
                self.assertIn(f"only 0 of 1: no place free: {most} of {most} taken", got["qp".index(won[0])])
                self.assertEqual(list(self.places()), [f"{won[0]}/002"])

    def test_a_slot_that_never_lists_frees_its_place_and_item_at_once(self):
        for hq, _, p, _, hq2, q, _ in self.each():
            line = f"{p}/002 active {p}-2 · 002 develop"
            self.assertEqual(self.plan(hq, p, total=3), [line])
            self.assertEqual(self.cli(hq, "add", f"{p}-2 · 002 develop", f"{p}/002"), (4, "not listed\n", ""))
            self.assertEqual((self.places(), len(self.rows())), ({}, 2))
            self.assertEqual(self.plan(hq2, q, total=3), [f"{q}/002 active {q}-2 · 002 develop"])
            self.assertEqual(self.plan(hq, p), [line])

    def test_a_place_no_slot_took_is_free_at_the_place_limit(self):
        for hq, run, p, mine, hq2, q, _ in self.each():
            for age, free in ((dict(minutes=9, seconds=59), False), (dict(minutes=10), True)):
                self.fill(self.place(run, total=3, **age))
                self.assertEqual(self.plan(hq2, q, total=3)[0].startswith(f"{q}/002 active"), free, age)
                self.fill(self.place(run, **age))
                pick = "002" if free else "003"
                self.assertEqual(slots.assign(self.ws, hq, mine, self.now),
                                 f"{p}/{pick} active {p}-1 · {pick} develop")
                self.assertEqual(f"{p}/002" in self.places(), not free)

    def test_a_late_slot_is_recorded_only_with_its_item_free_and_a_place_left(self):
        for hq, run, p, mine, _, q, other in self.each():
            theirs, third = {"a": "b", "b": "a"}[run], self.row("old", "r")
            full = f"4 of 3 taken ({'p 2, q 1' if p == 'p' else 'p 1, q 2'}, r 1)"
            late = dict(minutes=10)
            for case, place, rows, why in (
                    ("both free", dict(late, total=3), {}, None),
                    ("in time, past the total", dict(minutes=9, seconds=59, total=3), {"x": third}, None),
                    ("place taken", dict(late, total=3), {"x": third, "y": self.row(run, number=3, item="003")}, full),
                    ("place taken, room under the caller's number", dict(late, total=4), {"x": third}, None),
                    ("place taken, the user asked for it", dict(late), {"x": third}, None)):
                self.fill(self.place(run, **place), **rows)
                if why:
                    self.no_place(why, hq)
                else:
                    self.assertEqual(self.add(hq), "new", case)
                    self.assertEqual(self.rows()["new"], self.row(run, number=2, item="002"))
                self.assertEqual(self.places(), {}, case)
            self.fill(self.place(run, **late))
            self.hold("stranger", f"{p}/002")
            self.no_place(f"{p}/002 is taken by stranger", hq)
            self.assertEqual(self.places(), {})
            for sid, minutes in (("stranger", 40), ("new", 1)):
                self.fill(self.place(run, **late))
                self.hold(sid, f"{p}/002", minutes=minutes)
                self.assertEqual(self.add(hq), "new", sid)

    def test_a_late_slot_whose_item_another_slot_or_run_got(self):
        for hq, run, p, *_ in self.each():
            self.fill(self.place(run, minutes=10), x=self.row(run, number=3, item="002"))
            self.no_place(f"{p}/002 is taken by {p}-3 · 002 develop", hq)
            other = self.place({"a": "b", "b": "a"}[run], project=p, number=4)
            self.fill(other)
            self.no_place(f"{p}/002 is taken by {p}-4 · 002 develop", hq)
            self.assertEqual(self.places(), other)

    def test_a_slot_joins_the_run_that_reserved_its_place(self):
        for hq, run, p, *_ in self.each():
            for owner in ("hc", hq):
                self.run_file("c", p, owner=owner, hours=0.5)
                for minutes in (1, 10):
                    with self.subTest(run=run, owner=owner, minutes=minutes):
                        self.fill(self.place(run, minutes=minutes))
                        self.assertEqual(self.add(hq), "new")
                        self.assertEqual((self.rows()["new"], self.places()),
                                         (self.row(run, number=2, item="002"), {}))
            (self.ws / "grants/c.md").unlink()

    def test_an_add_without_a_place_counts_as_asked_for(self):
        for hq, run, p, *_ in self.each():
            self.fill(x=self.row("old", "r"))
            self.assertEqual(self.add(hq), "new")
            self.assertIn("no place free: 4 of 4 taken", self.plan(hq, p, total=4)[0])

    def test_cli_names_the_reason_and_the_session_to_stop(self):
        for hq, run, p, mine, *_ in self.each():
            self.fill(self.place(run, "001", 3, minutes=11))
            self.listing = [self.lists("new", f"{p}-3 · 001 develop")]
            self.assertEqual(self.cli(hq, "add", f"{p}-3 · 001 develop", f"{p}/001"), (
                5, f"no place: {p}/001 is taken by {p}-1 · 001 develop\n",
                "slots: not recorded; stop and remove new\n"))

    def test_a_slot_whose_item_another_session_holds_is_recorded_and_its_claim_refused(self):
        def recorded(hq, run, p, mine):
            self.hold("stranger", f"{p}/001", f"{p}/002")
            self.assertEqual(self.add(hq), "new")
            self.assertEqual(self.rows()["new"], self.row(run, number=2, item="002"))
            self.assertEqual(self.cli("new", "claim", f"{p}/002")[0], 3)
            self.assertEqual(self.add(hq, "001", 1, "again", replaces=mine), "again")
            self.assertEqual((self.rows()[mine]["replaced"], self.rows()["again"]), (True, self.row(run)))
            self.assertEqual(len(json.loads(slots.path(self.ws).read_text())["runs"][run]["relaunches"][f"{p}/1"]), 1)
            self.assertEqual(self.cli(hq, "claim", f"{p}/001", "--replace", mine, "--to", "again")[0], 3)
        for hq, run, p, mine, *_ in self.each():
            recorded(hq, run, p, mine)
        with self.subTest("one run"):
            self.both(self.ORDERS[0])
            (self.ws / "grants/b.md").unlink()
            self.record(sa=self.row("a"))
            recorded("ha", "a", "p", "sa")

    def test_a_slot_whose_item_another_slot_or_run_has_isnt_recorded(self):
        for hq, run, p, mine, *_ in self.each():
            theirs = {"a": "b", "b": "a"}[run]
            for by, places, rows in ((3, [], {"x": self.row(run, number=3, item="002")}),
                                     (4, [self.place(theirs, project=p, number=4)], {})):
                for replaces in (None, mine):
                    self.fill(*places, **rows)
                    self.no_place(f"{p}/002 is taken by {p}-{by} · 002 develop", hq, replaces=replaces)

    def test_a_fresh_slot_whose_item_another_session_holds_isnt_recorded(self):
        for hq, run, p, mine, *_ in self.each():
            self.hold("stranger", f"{p}/001")
            self.no_place(f"{p}/001 is taken by stranger", hq, "001", 1, renames=mine)

    def test_a_fresh_slot_takes_the_old_ones_item_in_one_write(self):
        for hq, run, p, mine, *_ in self.each():
            before = self.state()
            self.assertIsNone(self.add(hq, "001", 1, listed=False, renames=mine))
            self.assertEqual(self.state(), before)
            with self.assertRaisesRegex(ValueError, f"item '{p}/002' isn't {mine}'s assigned item"):
                self.add(hq, "002", 1, renames=mine)
            self.assertEqual(self.state(), before)
            with mock.patch.object(sessions, "_write", side_effect=sessions._write) as write:
                self.assertEqual(self.add(hq, "001", 1, renames=mine), "new")
            self.assertEqual(write.call_count, 1)
            self.assertEqual({k: self.rows()[k] for k in (mine, "new")}, {
                mine: self.row(run, item=None, ending=True, name=f"{p}-1 · 001 develop"), "new": self.row(run)})
            self.does(hq, "stop", mine)
            self.assertNotIn(mine, self.rows())

    def test_plan_again_prints_an_open_place_as_it_is(self):
        for hq, run, p, *_ in self.each():
            kept = self.place(run, "003", 7, minutes=9, seconds=59)
            self.fill(kept)
            line = f"{p}/003 active {p}-7 · 003 develop"
            self.assertEqual(self.plan(hq, p), [line])
            self.assertEqual(self.places(), kept)
            self.assertEqual(self.plan(hq, p, 2), [line, f"{p}/002 active {p}-2 · 002 develop"])
            self.assertEqual(self.places()[f"{p}/003"], kept[f"{p}/003"])

    def test_plan_again_reserves_a_run_out_place_only_with_room(self):
        for hq, run, p, *_ in self.each():
            line = f"{p}/003 active {p}-7 · 003 develop"
            kept = self.place(run, "003", 7, minutes=10, total=3)
            for rows, total, got in (({}, 3, [line]), ({"x": self.row("old", "r")}, None, [line])):
                self.fill(kept, **rows)
                self.assertEqual(self.plan(hq, p, total=total), got)
                self.assertEqual(self.places(), self.place(run, "003", 7, total=total))
            self.fill(kept, x=self.row("old", "r"))
            self.assertEqual(self.plan(hq, p, total=3),
                             ["only 0 of 1: no place free: 3 of 3 taken (p 1, q 1, r 1)"])
            self.assertEqual(self.places(), kept)
            self.fill(kept, x=self.row(run, number=7, item="009"))
            self.assertEqual(self.plan(hq, p), [f"{p}/003 active {p}-2 · 003 develop"])

    def test_plan_again_marks_a_place_whose_slot_was_launched(self):
        for hq, run, p, *_ in self.each():
            line, named = f"{p}/002 active {p}-2 · 002 develop launched", self.lists("new", f"{p}-2 · 002 develop")
            for minutes in (1, 45):
                kept = self.place(run, minutes=minutes)
                for case, listing, holder in (("listed", [named], None), ("claimed", [], "new"),
                                              ("claimed, no listing", None, "new")):
                    sessions._unlink(self.ws / "sessions/new.json")
                    if holder:
                        self.hold(holder, f"{p}/002")
                    self.fill(kept)
                    self.assertEqual(self.plan(hq, p, listing=listing), [line], (minutes, case))
                    self.assertEqual(self.places(), kept)
                    self.item(p, "002", "done")
                    self.assertEqual(self.plan(hq, p, listing=listing), [line.replace("active", "closed")])
                    self.item(p, "002")
            sessions._unlink(self.ws / "sessions/new.json")
            for sid, minutes in ((hq, 1), ("silent", 40)):
                self.fill(self.place(run))
                self.hold(sid, f"{p}/002", minutes=minutes)
                self.assertEqual(self.plan(hq, p), [line.removesuffix(" launched")], sid)

    def test_plan_again_drops_a_closed_items_place(self):
        for hq, run, p, *_ in self.each():
            self.item(p, "002", "done")
            self.fill(self.place(run))
            self.assertEqual(self.plan(hq, p), [f"{p}/003 active {p}-2 · 003 develop"])
            self.assertEqual(list(self.places()), [f"{p}/003"])
            self.item(p, "002")

    def test_plan_again_drops_a_place_whose_item_cant_start_now(self):
        for hq, run, p, *_ in self.each():
            for case, item in (("waits on the user", dict(log="waiting on you: which?")),
                               ("blocked", dict(status="blocked")),
                               ("has a risk", dict(status="proposed", meta="risk: [auth]\n")),
                               ("waits on another item", dict(status="proposed", meta='depends_on: ["001"]\n'))):
                self.item(p, "002", **item)
                for minutes in (1, 45):
                    with self.subTest(case=case, minutes=minutes):
                        self.fill(self.place(run, minutes=minutes))
                        self.assertEqual(self.plan(hq, p), [f"{p}/003 active {p}-2 · 003 develop"])
                        self.assertEqual(list(self.places()), [f"{p}/003"])
                kept = self.place(run)
                self.fill(kept)
                self.assertTrue(self.plan(hq, p, listing=[self.lists("new", f"{p}-2 · 002 develop")])[0]
                                .endswith(" launched"), case)
                self.assertEqual(self.places(), kept)
            self.fill(self.place(run, "003", 3, minutes=10, total=3), self.place(run, total=3))
            self.assertEqual(self.plan(hq, p, total=3), [f"{p}/003 active {p}-3 · 003 develop"])
            self.item(p, "002")

    def test_plan_again_without_a_listing_stops_unless_every_place_there_is_claimed(self):
        for hq, run, p, _, _, q, _ in self.each():
            theirs = self.place({"a": "b", "b": "a"}[run])
            self.listing = None
            for minutes in (1, 45):
                self.fill(self.place(run, minutes=minutes), theirs)
                self.assertIn("gave no listing", self.refused(2, hq, "plan", p, "1"))
            self.fill(theirs)
            self.assertEqual(self.does(hq, "plan", p, "1"), f"{p}/002 active {p}-2 · 002 develop\n")

    def test_plan_again_prints_every_launched_place_and_at_most_n_others_oldest_first(self):
        for hq, run, p, *_ in self.each():
            self.item(p, "004")
            places = [self.place(run, "002", 2, minutes=2), self.place(run, "003", 3, minutes=3),
                      self.place(run, "004", 4, minutes=4)]
            self.fill(*places)
            named = [self.lists("new", f"{p}-3 · 003 develop")]
            four, three = f"{p}/004 active {p}-4 · 004 develop", f"{p}/003 active {p}-3 · 003 develop launched"
            self.assertEqual(self.plan(hq, p, listing=named), [four, three])
            self.assertEqual(self.plan(hq, p, 2, listing=named), [four, three, f"{p}/002 active {p}-2 · 002 develop"])
            self.item(p, "004", "done")

    def test_a_lapsed_run_gets_only_its_launched_places(self):
        self.both({"a": 13, "b": 1})
        self.fill(self.place("a"), self.place("a", "003", 3))
        self.assertEqual(self.plan("ha", "p", 2, listing=[self.lists("new", "p-3 · 003 develop")]), [
            "p/003 active p-3 · 003 develop launched",
            "only 1 of 2: the grant has lapsed (12 h since the grant started)"])

    def test_reserved_proposed_items_count_towards_the_starts_cap(self):
        for hq, run, p, mine, *_ in self.each():
            for n in ("002", "003"):
                self.item(p, n, "proposed")
            path = self.ws / f"grants/{run}.md"
            path.write_text(path.read_text().replace("## Ended", "".join(
                f"- 2026-12-27 10:30: {p}/{n} started\n" for n in range(100, 104)) + "\n## Ended"))
            first = f"{p}/002 proposed {p}-2 · 002 develop"
            self.assertEqual(self.plan(hq, p), [first])
            self.assertEqual(self.plan(hq, p, 2), [first, "only 1 of 2: the starts cap (5) is reached"])
            self.fill(self.place(run), self.place(run, "003", 3, minutes=10))
            self.assertEqual(self.plan(hq, p, 2), [first, "only 1 of 2: the starts cap (5) is reached"])
            self.assertEqual(self.does(hq, "next", mine), "none\n")
            for n in ("002", "003"):
                self.item(p, n)

    def test_an_ended_runs_places_go_and_a_new_owners_stay(self):
        for hq, run, p, _, hq2, q, _ in self.each():
            kept = self.place(run)
            self.fill(kept)
            self.run_file(run, p, owner=hq2)
            self.does(hq2, "adopt", "--run", p)
            self.assertEqual(self.places(), kept)
            for end in (lambda: self.run_file(run, p, owner=hq, ended=True), (self.ws / f"grants/{run}.md").unlink):
                self.run_file(run, p, owner=hq)
                self.fill(kept)
                end()
                self.assertEqual(self.plan(hq2, q, total=3), [f"{q}/002 active {q}-2 · 002 develop"])
                self.assertEqual(list(self.places()), [f"{q}/002"])

    def test_the_listing_is_read_only_with_a_place_there_and_never_under_the_lock(self):
        def unlocked():
            with reserve_id.workspace_lock(self.ws, 0):
                return self.listing
        self.agents.side_effect = unlocked
        for hq, run, p, _, hq2, q, _ in self.each():
            for places, reads in (([], 0), ([self.place({"a": "b", "b": "a"}[run])], 0), ([self.place(run)], 1)):
                self.fill(*places)
                self.agents.reset_mock()
                self.does(hq, "plan", p, "1")
                self.assertEqual(self.agents.call_count, reads)

    def test_the_board_is_read_before_the_lock(self):
        collect = board.collect

        def unlocked(*args, **kw):
            with reserve_id.workspace_lock(self.ws, 0):
                return collect(*args, **kw)
        self.both(self.ORDERS[0])
        with mock.patch.object(board, "collect", side_effect=unlocked):
            self.assertEqual(self.does("ha", "plan", "p", "1"), "p/002 active p-2 · 002 develop\n")
            self.assertEqual(self.does("ha", "next", "sa"), "p/003 active p-1 · 003 develop\n")

    def test_a_record_without_places_is_read_and_written(self):
        self.both(self.ORDERS[0])
        rows, runs = self.rows(), {"a": {"relaunches": {"p/1": [self.ago().isoformat()]}, "renames": "off"}}
        for old in ({"rows": rows, "runs": runs}, {"rows": rows, "run": "a", **runs["a"]}):
            with self.subTest(old=list(old)):
                slots.path(self.ws).write_text(json.dumps(old))
                self.does("ha", "adopt")
                self.does("hb", "end", "sb")
                self.assertEqual(json.loads(slots.path(self.ws).read_text()),
                                 {"rows": {**rows, "sb": {**rows["sb"], "ending": True}}, "runs": runs})
                self.does("ha", "plan", "p", "1")
                after = json.loads(slots.path(self.ws).read_text())
                self.assertEqual((after["runs"], list(after["rows"]), list(after["places"])),
                                 (runs, ["sa", "sb"], ["p/002"]))


class OldFormat(SeveralRuns):
    """A run whose files the one-run scripts wrote, still open. Expected results are what those scripts gave for the
    same steps, but where a comment says otherwise."""

    GRANT = """# Grant

## Words
<!-- The user's exact words. -->
keep going

## Start
<!-- YYYY-MM-DD HH:MM, local time -->
{start}

## Projects
<!-- Only projects with Autonomy allowed: yes, one bullet each. -->
- p

## Waives gates
<!-- yes when the user's words ask to skip approvals, else no. -->
no

## Owner
<!-- The owning session: <session id>, or <session id> (<name>); written by grant.py owner set. -->
hq (hq one)

## Run log
<!-- - YYYY-MM-DD HH:MM: <project>/<id> <advanced|closed|parked|started|blocked|failed> -->
- {start}: p/002 advanced{log}

## Ended
<!-- ended: YYYY-MM-DD HH:MM: <reason> -->
{ended}"""
    HEAD = "| Slot | Item | Phase | State | Status | Seen | Waiting on |\n|---|---|---|---|---|---|---|\n"

    def setUp(self):
        super().setUp()
        self.item("p", "004", "proposed")
        self.start = self.ago(hours=1).astimezone().strftime("%Y-%m-%d %H:%M")
        (self.ws / "grants/g.md").write_text(self.GRANT.format(start=self.start, log="", ended=""))
        self.tried = self.ago(minutes=10).isoformat()
        slots.path(self.ws).write_text(json.dumps(
            {"rows": {"s1": self.slot(1, "001"), "s2": self.slot(2, "002")},
             "relaunches": {"p/2": [self.tried]}, "renames": "on", "run": "g"}, indent=2))
        for sid, *items in (("hq",), ("s1", "p/001"), ("s2", "p/002"), ("s3",), ("s4",), ("s5",)):
            self.hold(sid, *items, minutes=5)
        sessions.beat("hq", "hq one", self.ago(minutes=5), self.ws)
        self.listing = [self.lists("s1", "p-1 · 001 develop"), self.lists("s2", "p-2 · 002 develop")]

    def slot(self, number, item):
        return {"project": "p", "number": number, "name": f"p-{number} · {item} develop", "item": f"p/{item}",
                "owner": {"id": "hq", "name": "hq one"}, "grant": "g", "listed": True, "replaced": False,
                "ending": False}

    def claude(self, *args):
        super().claude(*args)
        if args[0] == "--resume":
            self.listing.append(self.lists("s4", args[4]))

    def step(self, sid, command, *args, out="", err="", code=0):
        script, *rest = command.split()
        module = {"grant": grant, "board": board, "slots": slots, "sessions": sessions}[script]
        argv = [*rest, *args, "--workspace", str(self.ws)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": sid}), \
                mock.patch.object(sys, "argv", ["", *argv]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            got = module.main() if script == "board" else module.main(argv)
        with self.subTest(sid=sid, command=command, args=args):
            self.assertEqual((got, stdout.getvalue(), stderr.getvalue()), (code, out, err))

    def table(self, *rows):
        self.step("hq", "slots table", out=self.HEAD + "".join(f"| {r} |\n" for r in rows))

    def test_an_open_run_goes_on_to_its_end(self):
        self.step("hq", "grant owner", out="mine\n")
        self.step("s1", "grant owner", out="other hq one\n")
        self.step("s1", "slots owner", out="hq hq one\n")
        self.table("p-1 · 001 develop | p/001 | develop | working | - | 5m ago | claude",
                   "p-2 · 002 develop | p/002 | develop | working | - | 5m ago | claude")
        self.step("hq", "slots check")

        self.step("hq", "slots plan p 1", out="p/003 active p-3 · 003 develop\n")
        # plan wrote nothing then.
        self.assertEqual(list(json.loads(slots.path(self.ws).read_text())["places"]), ["p/003"])
        self.listing.append(self.lists("s3", "p-3 · 003 develop"))
        self.step("hq", "slots add", "p-3 · 003 develop", "p/003", out="s3\n")
        self.step("s3", "sessions claim p/003", out="claimed p/003\n/rename p-003 <context>\n")
        self.step("s3", "grant append p/003 advanced")
        self.step("hq", "board --run-stop")
        self.step("s3", "board --run-stop")

        with (self.ws / "projects/p/items/001-x/item.md").open("a") as f:
            f.write("- 2026-12-02: waiting on you: which?\n")
        self.step("s1", "grant append p/001 parked")
        self.step("s1", "sessions release p/001")
        self.step("hq", "board --next-start", out="p/004\n")
        self.step("hq", "slots next s1", out="p/004 proposed p-1 · 004 develop\n")
        self.item("p", "004")
        self.step("hq", "grant append p/004 started")
        self.step("hq", "slots rename s1 p/004", out="s4\n")
        self.step("s4", "sessions claim p/004", out="claimed p/004\n/rename p-004 <context>\n")
        self.assertEqual(self.calls, [("--resume", "s1", "--bg", "--name", "p-1 · 004 develop", "--permission-mode",
                                       "auto", "/hq slot p/004"), ("rm", "s1")])

        self.listing = [e for e in self.listing if e["sessionId"] != "s2"]
        self.step("hq", "slots check", out="remove s2\nreplace s2 p/002\n")
        self.listing.append(self.lists("s5", "p-2 · 002 develop"))
        self.step("hq", "slots add", "p-2 · 002 develop", "p/002", "--replaces", "s2", out="s5\n")
        self.step("hq", "sessions claim p/002 --replace s2 --to s5", out="moved p/002 to s5\n")
        self.step("hq", "slots drop s2")
        self.assertEqual(self.rows(), {"s3": self.slot(3, "003"), "s4": self.slot(1, "004"), "s5": self.slot(2, "002")})

        self.step("hq", "slots end all")
        self.table("p-1 · 004 develop (ending) | p/004 | develop | working | - | 0m ago | claude",
                   "p-2 · 002 develop (ending) | p/002 | develop | working | - | 5m ago | claude",
                   "p-3 · 003 develop (ending) | p/003 | develop | working | - | 0m ago | claude")
        self.step("hq", "grant end user")
        # The refusals said `no active grant` then, and --run-stop printed nothing, exit 0.
        self.step("s3", "grant append p/003 closed", err="grant: no active run\n", code=3)
        self.step("s3", "board --run-stop", err="board.py: no active run\n", code=3)
        self.calls.clear()
        self.step("hq", "slots stop all")
        self.assertEqual(self.calls, [(c, s) for s in ("s3", "s4", "s5") for c in ("stop", "rm")])
        self.assertEqual([self.held(s) for s in ("s3", "s4", "s5")], [[], [], []])
        self.step("hq", "slots table", out="No slots.\n")
        self.step("hq", "grant owner", err="grant: no active run\n", code=3)

        times = r"\d{4}-\d\d-\d\d \d\d:\d\d"
        self.assertEqual(re.sub(times, "<time>", (self.ws / "grants/g.md").read_text()), self.GRANT.format(
            start="<time>", log="".join(f"\n- <time>: p/{e}" for e in ("003 advanced", "001 parked", "004 started")),
            ended="ended: <time>: user\n"))
        # The run's counts and switch were at the top then.
        record = json.loads(slots.path(self.ws).read_text())
        first, second = record["runs"]["g"]["relaunches"].pop("p/2")
        self.assertEqual(record, {"rows": {}, "runs": {"g": {"relaunches": {}, "renames": "on"}}})
        self.assertEqual(first, self.tried)
        self.assertGreater(second, first)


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
