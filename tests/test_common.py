import pathlib
import sys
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


if __name__ == "__main__":
    unittest.main()
