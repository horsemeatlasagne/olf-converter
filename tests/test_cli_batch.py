import tempfile
import unittest
import zipfile
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from olfconv import cli


class TestBatchInput(unittest.TestCase):
    def test_collects_sorted_direct_olf_children(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "b.olf").write_bytes(b"")
            (root / "a.olf").write_bytes(b"")
            (root / "nested").mkdir()
            (root / "nested" / "c.olf").write_bytes(b"")
            files, batch = cli._collect_inputs(root)
        self.assertTrue(batch)
        self.assertEqual([p.name for p in files], ["a.olf", "b.olf"])

    def test_batch_outputs_to_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "in"
            out = Path(td) / "out"
            root.mkdir()
            # valid empty-zip OLFs: PII strip (always on) rewrites them in place
            EMPTY_OLF = b"PK\x05\x06" + b"\x00" * 18
            (root / "b.olf").write_bytes(EMPTY_OLF)
            (root / "a.olf").write_bytes(EMPTY_OLF)
            seen = []

            def fake_run(args, path, batch=False, **kw):
                seen.append((path.name, cli._output_path(path, args, batch, ".md")))
                return cli.EXIT_OK, None, True

            args = Namespace(out=out, format="md")
            with patch.object(cli, "_run_one", side_effect=fake_run):
                result = cli.main([str(root), "--format", "md", "--llm", "off", "-o", str(out)])

        self.assertEqual(result, cli.EXIT_OK)
        self.assertEqual(
            seen,
            [("a.olf", out / "a.md"), ("b.olf", out / "b.md")],
        )

    def test_existing_output_directory_works_for_single_input(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            out.mkdir()
            args = Namespace(out=out, format="both")
            self.assertEqual(cli._output_path(Path("lesson.olf"), args, False, ".md"), out / "lesson.md")

    def test_batch_pdf_conversion_writes_one_pdf_per_input(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "in"
            out = Path(td) / "out"
            root.mkdir()
            for name in ("a.olf", "b.olf"):
                with zipfile.ZipFile(root / name, "w") as zf:
                    zf.writestr("content.json", '{"olf":{"width":1920,"height":1080,"pageset":[]}}')

            result = cli.main([str(root), "--format", "pdf", "-o", str(out), "-q"])

            self.assertEqual(result, cli.EXIT_OK)
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["a.pdf", "b.pdf"])

    def test_assets_format_localizes_markdown_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            md = root / "lesson.md"
            md.write_text("![a](https://example.test/a)", encoding="utf-8")
            from unittest.mock import patch

            class Response:
                headers = {"Content-Type": "image/png"}

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self):
                    return b"png"

            with patch("olfconv.assets.urllib.request.urlopen", return_value=Response()):
                result = cli.main([str(root), "--format", "assets", "-q"])

            self.assertEqual(result, cli.EXIT_OK)
            self.assertTrue((root / "assets" / "lesson").is_dir())
            self.assertIn("assets/lesson/", md.read_text())

    def test_assets_directory_without_markdown_is_bad_input(self):
        with tempfile.TemporaryDirectory() as td:
            result = cli.main([td, "--format", "assets", "-q"])
        self.assertEqual(result, cli.EXIT_BAD_INPUT)


if __name__ == "__main__":
    unittest.main()
