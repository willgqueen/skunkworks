import datetime
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import board  # noqa: E402
import viewer  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/viewer-workspace"
TODAY = datetime.date(2026, 12, 18)


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = viewer.data(FIXTURE, TODAY)
        cls.items = {i["id"]: i for i in cls.data["items"]}

    def test_only_skunkworks(self):
        raw_items, raw_problems = board.collect(FIXTURE, TODAY)
        raw_checks = board.log_checks(FIXTURE)
        self.assertIn("other", {i["project"] for i in raw_items})
        self.assertTrue(any(p.startswith("projects/other/") for p in raw_problems))
        self.assertTrue(any(r.startswith("other/") for r, _ in raw_checks))
        self.assertEqual({i["project"] for i in self.data["items"]}, {"skunkworks"})
        self.assertEqual(self.data["problems"], ["projects/skunkworks/items/099-broken/item.md: no frontmatter"])
        self.assertEqual(self.data["log_checks"],
                         [{"item": "skunkworks/002", "issue": '2026-12-10: task line not in the vocabulary: "task 1 finished"'}])
        self.assertEqual(json.loads(json.dumps(self.data)), self.data)

    def test_items_carry_board_fields(self):
        for item in self.data["items"]:
            for key in ("id", "title", "kind", "size", "phase", "status", "next", "waiting_on", "stale", "group",
                        "parent", "depends_on", "depth"):
                self.assertIn(key, item)
        self.assertEqual({i["waiting_on"] for i in self.data["items"]}, {"you", "claude", "items"})
        self.assertEqual(self.items["009"]["group"], "blocked")
        self.assertEqual([i for i, item in self.items.items() if item["stale"]], ["010"])
        self.assertEqual(self.items["010"]["title"], "<b>&x")
        self.assertNotIn("011", self.items)

    def test_waiting_matches_board(self):
        expected = board.waiting(self.data["items"])
        self.assertEqual(self.data["waiting"], expected)
        out = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/board.py"), "--waiting", "--workspace", str(FIXTURE)],
                             capture_output=True, text=True, check=True).stdout
        section = out.split("## skunkworks", 1)[1].split("\n## ", 1)[0]
        listed = [line.split(" | ")[0].lstrip("| ") for line in section.splitlines() if line.startswith("| 0")]
        self.assertEqual([i["id"] for i in expected], listed)
        self.assertEqual(listed, ["009", "001", "006"])

    def test_empty_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = viewer.data(tmp, TODAY)
        self.assertEqual((d["items"], d["waiting"], d["problems"], d["log_checks"]), ([], [], [], []))
        self.assertEqual((d["graph"]["nodes"], d["graph"]["edges"]), ([], []))


class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = viewer.data(FIXTURE, TODAY)["graph"]
        cls.nodes = {n["id"]: n for n in cls.graph["nodes"]}

    def at(self, layer, row):
        return {"layer": layer, "x": layer * (viewer.NODE_W + viewer.GAP_X), "y": row * (viewer.NODE_H + viewer.GAP_Y)}

    def test_parent_tree_and_chain(self):
        expected = {"009": (0, 0), "001": (0, 1), "002": (1, 0), "003": (1, 1), "006": (0, 2), "004": (2, 0),
                    "005": (1, 2), "010": (0, 4)}
        for node_id, (layer, row) in expected.items():
            n = self.nodes[node_id]
            self.assertEqual({k: n[k] for k in ("layer", "x", "y")}, self.at(layer, row), node_id)
        self.assertEqual(self.nodes["010"]["title"], "<b>&x")
        self.assertEqual(self.graph["edges"][:4], [{"from": "001", "to": "002", "kind": "parent"},
                                                   {"from": "001", "to": "003", "kind": "parent"},
                                                   {"from": "005", "to": "004", "kind": "depends_on"},
                                                   {"from": "006", "to": "005", "kind": "depends_on"}])

    def test_cycle_returns_with_every_node(self):
        self.assertEqual(sorted(self.nodes), ["001", "002", "003", "004", "005", "006", "007", "008", "009", "010"])
        self.assertEqual(self.graph["edges"][4:], [{"from": "008", "to": "007", "kind": "depends_on"},
                                                   {"from": "007", "to": "008", "kind": "depends_on"}])
        self.assertEqual({k: self.nodes["007"][k] for k in ("layer", "x", "y")}, self.at(0, 3))
        self.assertEqual({k: self.nodes["008"][k] for k in ("layer", "x", "y")}, self.at(1, 3))
        self.assertEqual(self.graph["width"], 2 * (viewer.NODE_W + viewer.GAP_X) + viewer.NODE_W)
        cycle = viewer.layout([{"id": i, "title": i, "parent": None, "depends_on": [d]}
                               for i, d in (("001", "003"), ("002", "001"), ("003", "002"))])
        self.assertEqual([(n["id"], n["layer"]) for n in cycle["nodes"]], [("001", 0), ("002", 1), ("003", 2)])
        self.assertEqual(len(cycle["edges"]), 3)

    def test_canvas_covers_nodes(self):
        self.assertEqual(self.graph["width"], max(n["x"] for n in self.graph["nodes"]) + viewer.NODE_W)
        self.assertEqual(self.graph["height"], max(n["y"] for n in self.graph["nodes"]) + viewer.NODE_H)
        self.assertEqual(viewer.layout([])["width"], 0)


if __name__ == "__main__":
    unittest.main()
