import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import reserve_id  # noqa: E402

SCRIPT = ROOT / "scripts/reserve_id.py"


def run(ws, *args):
    return subprocess.run(["python3", "-I", str(SCRIPT), *args, "--workspace", str(ws)],
                          capture_output=True, text=True)


class Reserve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = pathlib.Path(self.tmp.name)
        (self.ws / "projects/p").mkdir(parents=True)

    def test_first_is_001_and_creates_items(self):
        out = run(self.ws, "p", "foo")
        path = self.ws / "projects/p/items/001-foo"
        self.assertEqual((out.returncode, out.stdout), (0, f"001 {path}\n"))
        self.assertTrue(path.is_dir())

    def test_highest_across_items_and_archive(self):
        for d in ("projects/p/items/003-a", "archive/p/007-b", "archive/p/002-c"):
            (self.ws / d).mkdir(parents=True)
        self.assertEqual(run(self.ws, "p", "foo").stdout.split()[0], "008")

    def test_counts_folders_without_item_md_and_ignores_others(self):
        for d in ("projects/p/items/004-empty", "projects/p/items/12-short", "projects/p/items/1234-long",
                  "projects/p/items/050x", "archive/p/099-d"):
            (self.ws / d).mkdir(parents=True)
        (self.ws / "projects/p/items/090-file").write_text("")
        (self.ws / "archive/p/project.md").write_text("")
        self.assertEqual(run(self.ws, "p", "foo").stdout.split()[0], "100")

    def test_other_projects_ignored(self):
        (self.ws / "archive/q/009-x").mkdir(parents=True)
        self.assertEqual(run(self.ws, "p", "foo").stdout.split()[0], "001")

    def test_rejects_without_creating(self):
        for project, slug in [("p", "Foo"), ("p", "a-b-c-d-e-f"), ("p", "a_b"), ("p", "-a"), ("p", ""),
                              ("p/x", "foo"), ("..", "foo"), (".", "foo"), ("", "foo"), ("missing", "foo")]:
            with self.subTest(project=project, slug=slug):
                out = run(self.ws, project, slug)
                self.assertEqual(out.returncode, 2)
                self.assertTrue(out.stderr)
        self.assertEqual(sorted(p.name for p in self.ws.rglob("*")), ["p", "projects"])

    def test_accepts_five_words(self):
        self.assertEqual(run(self.ws, "p", "a-b-c-d-e").returncode, 0)

    def test_concurrent_ids_are_consecutive(self):
        procs = [subprocess.Popen(["python3", "-I", str(SCRIPT), "p", f"s{i}", "--workspace", str(self.ws)],
                                  stdout=subprocess.PIPE, text=True) for i in range(20)]
        ids = sorted(int(p.communicate()[0].split()[0]) for p in procs)
        self.assertEqual(ids, list(range(1, 21)))


class SlugRule(unittest.TestCase):
    def test_doc_word_limit_matches_validation(self):
        doc = (ROOT / "docs/workspace.md").read_text()
        n = int(re.search(r"`<slug>` is kebab-case, 1–(\d+) words", doc).group(1))
        self.assertTrue(reserve_id.SLUG.match("-".join(["a"] * n)))
        self.assertFalse(reserve_id.SLUG.match("-".join(["a"] * (n + 1))))


class Lock(unittest.TestCase):
    def test_second_holder_blocks_until_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import reserve_id\n"
                    "with reserve_id.workspace_lock(sys.argv[2]): print('got', flush=True)")
            with reserve_id.workspace_lock(ws):
                other = subprocess.Popen(["python3", "-I", "-c", code, str(ROOT / "scripts"), tmp],
                                         stdout=subprocess.PIPE, text=True)
                time.sleep(0.5)
                self.assertIsNone(other.poll())
            self.assertEqual(other.communicate(timeout=10)[0], "got\n")
            self.assertTrue((ws / ".lock").exists())


if __name__ == "__main__":
    unittest.main()
