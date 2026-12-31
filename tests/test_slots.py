import contextlib
import datetime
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
import sessions  # noqa: E402
import slots  # noqa: E402

SCRIPT = ROOT / "scripts/slots.py"
SESSIONS = ROOT / "scripts/sessions.py"
TEMPLATE = (ROOT / "templates/workspace/grant.md").read_text()
COMMENT = "<!-- The owning session: <session id>, or <session id> (<name>); written by grant.py owner set. -->"
NAME = "sk-1 · 155 deliver"
NUMBERS = {"launch wait": 30, "rename wait": 30, "restart budget": 3, "restart window": 60}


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
        self.assertEqual(slots.numbers(crit), {"launch wait": 30, "rename wait": 30, "restart budget": 2,
                                               "restart window": 15})

    def test_rename_wait_from_criteria(self):
        crit = self.ws / "criteria.md"
        crit.write_text("- **Slots:** a launched slot must list within **30** seconds (launch wait), a renamed copy "
                        "within **45** seconds (rename wait); a slot number gets **3** replacements (restart budget) "
                        "per **60** minutes (restart window).\n")
        self.assertEqual(slots.numbers(crit)["rename wait"], 45)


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
        for text in ("{", "[]", '{"rows": {}}', '{"rows": [], "relaunches": {}, "renames": "on"}',
                     '{"rows": [], "runs": {}}', '{"rows": {}, "runs": []}', '{"rows": {}, "runs": {"g": {}}}',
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
        return slots.plan(self.ws, "hq", project, n, now or self.NOW, self.criteria)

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
        self.assertEqual(self.plan(2, project="elsewhere"), ["only 0 of 2: elsewhere isn't in grant g"])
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
        self.assertEqual(self.plan(2, project="elsewhere", now=lapsed), ["only 0 of 2: elsewhere isn't in grant g"])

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
        self.assertEqual(self.plan(1, project="elsewhere", now=lapsed), ["only 0 of 1: elsewhere isn't in grant g"])

    def test_cli_is_read_only_and_needs_the_active_grant(self):
        self.grant("g", (datetime.datetime.now() - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
                   "hq (hq one)")
        self.item("001")
        before = slots.path(self.ws).read_bytes()
        out = run(self.ws, "plan", "skunkworks", "2", sid="slot")
        self.assertEqual((out.returncode, out.stdout), (0, "skunkworks/001 active sk-1 · 001 develop\n"
                         "only 1 of 2: no other item in skunkworks waits on Claude or can start\n"))
        self.assertEqual(slots.path(self.ws).read_bytes(), before)
        self.assertEqual(run(self.ws, "plan", "skunkworks", "0", sid="hq").returncode, 2)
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
        return slots.table(self.ws, listing, self.NOW, self.criteria)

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

    def check(self, listing, now=None):
        return slots.check(self.ws, listing, now or self.NOW, self.criteria)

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

    def read(self):
        """The dead slot's action and whether the table reports renames off."""
        return self.check([])[-1].split()[0], self.OFF in slots.table(self.ws, [], self.NOW, self.criteria)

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
        self.assertEqual(self.read(), ("replace", False))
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
        self.assertEqual(slots.table(self.ws, [], self.NOW, self.criteria), f"No slots.\n{self.OFF}")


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
        self.assertNotIn("renames off", slots.table(self.ws, [copy], self.NOW, self.criteria))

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
