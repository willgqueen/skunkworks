import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import common  # noqa: E402


class ItemRef(unittest.TestCase):
    def test_project_and_id_of_an_open_or_archived_item(self):
        for path, ref in (("workspace/projects/p/items/012-x/item.md", ("p", "012")),
                          ("workspace/archive/p/012-x/item.md", ("p", "012")),
                          ("projects/archive/items/013-x-y/item.md", ("archive", "013")),
                          ("workspace/archive/items/012-x/item.md", ("items", "012"))):
            with self.subTest(path=path):
                self.assertEqual(common.item_ref(pathlib.Path(path)), ref)

    def test_any_other_path_is_refused(self):
        for path in ("workspace/reviews/p/012-x/item.md", "workspace/projects/p/012-x/item.md", "archive/012-x/item.md",
                     "elsewhere/p/items/012-x/item.md", "item.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                common.item_ref(pathlib.Path(path))


class ReadThresholds(unittest.TestCase):
    def test_values_in_order_and_a_problem_for_each_unreadable_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            criteria = pathlib.Path(tmp) / "criteria.md"
            criteria.write_text("after 0 days, at least 7 items\n")
            wanted = [("items", r"least (\d+) items"), ("runs", r"(\d+) runs"), ("days", r"after (\d+) days")]
            problems = ["earlier"]
            self.assertEqual(common.read_thresholds(criteria, wanted, "context", problems), [7, None, 0])
            self.assertEqual(problems, ["earlier", "can't read the runs threshold in docs/criteria.md#context"])
            self.assertEqual(common.read_thresholds(criteria, wanted, "context", None), [7, None, 0])


if __name__ == "__main__":
    unittest.main()
