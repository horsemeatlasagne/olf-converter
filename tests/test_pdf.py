import tempfile
import unittest
from pathlib import Path

from olfconv.olf import Document
from olfconv.pdf import decode_png, mm_to_pt, write_pdf
from olfconv.render import FAITHFUL, render_page

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"
SCALE = mm_to_pt(297.0) / 3840


def _build_pdf(tmpdir):
    out = Path(tmpdir) / "out.pdf"
    with Document.load(FIXTURE) as doc:
        pages = [render_page(p, FAITHFUL, SCALE, doc=doc) for p in doc.pages]
        write_pdf(pages, out)
    return out


@unittest.skipUnless(FIXTURE.exists(), "sample fixture not present")
class TestPdf(unittest.TestCase):
    def test_pdf_structure(self):
        with tempfile.TemporaryDirectory() as td:
            data = _build_pdf(td).read_bytes()
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertEqual(data.count(b"/Type /Page "), 7)
        self.assertIn(b"/MediaBox [0 0 841.889764 473.562992]", data)
        self.assertIn(b"/XObject", data)
        self.assertIn(b"/SMask", data)      # RGBA PNG in the sample
        self.assertIn(b"/DCTDecode", data)  # JPEG passthrough

    def test_deterministic(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.assertEqual(
                _build_pdf(a).read_bytes(), _build_pdf(b).read_bytes()
            )

    def test_image_dedup(self):
        # 8 image placements, 6 distinct payloads -> 6 XObjects
        with tempfile.TemporaryDirectory() as td:
            data = _build_pdf(td).read_bytes()
        self.assertEqual(data.count(b"/Subtype /Image"), 6)


class TestPngDecode(unittest.TestCase):
    def test_rejects_non_png(self):
        with self.assertRaises(ValueError):
            decode_png(b"not a png")

    def test_rejects_palette(self):
        # minimal PNG header with colour type 3 (palette)
        import struct
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 3, 0, 0, 0)
        png = (
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\0\0\0\0"
        )
        with self.assertRaises(ValueError):
            decode_png(png)


if __name__ == "__main__":
    unittest.main()
