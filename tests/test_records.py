import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import records  # noqa: E402

KINDS = records.kinds(ROOT / "tests/fixtures/records/kinds.md")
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


if __name__ == "__main__":
    unittest.main()
