import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from olfconv import pii

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"


class TestScrub(unittest.TestCase):
    def test_scrub_string_redacts_email(self):
        self.assertEqual(
            pii.scrub_string("contact a.b@example.com now"),
            "contact [redacted] now",
        )

    def test_scrub_content_json_blanks_field(self):
        raw = b'{"olf":{"meta":{"last-modify-users":"x@y.com","description":"d"}}}'
        out, counts = pii.scrub_content_json(raw)
        import json
        doc = json.loads(out)
        self.assertEqual(doc["olf"]["meta"]["last-modify-users"], "")
        self.assertEqual(doc["olf"]["meta"]["description"], "d")
        self.assertEqual(counts["fields"], 1)


@unittest.skipUnless(FIXTURE.exists(), "fixture missing")
class TestSanitizedCopy(unittest.TestCase):
    def test_original_untouched_and_copy_scrubbed(self):
        before = FIXTURE.read_bytes()
        with tempfile.TemporaryDirectory() as td:
            copy, report = pii.sanitized_copy(FIXTURE, dest_dir=td)
            self.assertEqual(FIXTURE.read_bytes(), before)  # never modified
            self.assertTrue(copy.exists())
            import json
            with zipfile.ZipFile(copy) as z:
                doc = json.loads(z.read("content.json"))
            self.assertEqual(doc["olf"]["meta"]["last-modify-users"], "")
            copy.unlink()

    def test_copy_is_valid_zip_with_content(self):
        with tempfile.TemporaryDirectory() as td:
            copy, _ = pii.sanitized_copy(FIXTURE, dest_dir=td)
            with zipfile.ZipFile(copy) as z:
                self.assertIn("content.json", z.namelist())
            copy.unlink()


class TestSanitizeSynthetic(unittest.TestCase):
    def test_email_in_value_is_redacted(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("content.json",
                        '{"olf":{"meta":{"last-modify-users":"me@x.io"},"pageset":[]}}')
            zf.writestr("images/a.png", b"123")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.olf"
            src.write_bytes(buf.getvalue())
            copy, report = pii.sanitized_copy(src, dest_dir=td)
            import json
            with zipfile.ZipFile(copy) as z:
                doc = json.loads(z.read("content.json"))
                self.assertEqual(doc["olf"]["meta"]["last-modify-users"], "")
                self.assertEqual(z.read("images/a.png"), b"123")  # untouched
            copy.unlink()

    def test_strip_in_place_rewrites_original(self):
        import json
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("content.json",
                        '{"olf":{"meta":{"last-modify-users":"me@x.io","description":"keep"},'
                        '"pageset":[]}}')
            zf.writestr("images/a.png", b"123")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.olf"
            src.write_bytes(buf.getvalue())
            report = pii.strip_in_place(src)
            self.assertEqual(report["fields"], 1)
            with zipfile.ZipFile(src) as z:            # same path, now clean
                doc = json.loads(z.read("content.json"))
                self.assertEqual(doc["olf"]["meta"]["last-modify-users"], "")
                self.assertEqual(doc["olf"]["meta"]["description"], "keep")
                self.assertEqual(z.read("images/a.png"), b"123")
            # no temp files left behind
            self.assertEqual([p.name for p in Path(td).iterdir()], ["in.olf"])


if __name__ == "__main__":
    unittest.main()
