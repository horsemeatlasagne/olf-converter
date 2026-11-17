import unittest
from pathlib import Path

from olfconv.olf import Document

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"


@unittest.skipUnless(FIXTURE.exists(), "sample fixture not present")
class TestDocument(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = Document.load(FIXTURE)

    @classmethod
    def tearDownClass(cls):
        cls.doc.close()

    def test_geometry(self):
        self.assertEqual(self.doc.width, 3840)
        self.assertEqual(self.doc.height, 2160)

    def test_page_count(self):
        self.assertEqual(len(self.doc.pages), 7)

    def test_background_is_black_colour(self):
        bg = self.doc.pages[0].backgrounds[0]
        self.assertEqual(bg.type, "color")
        self.assertEqual(bg.fill.hex(), "#000000")

    def test_kinds_present(self):
        kinds = {e.kind for p in self.doc.pages for e in p.elements}
        self.assertTrue(
            {"stroke", "polyline", "polygon", "ellipse", "pseudo3Dshape", "image"}
            <= kinds
        )

    def test_element_matrix_parsed(self):
        stroke = next(
            e for e in self.doc.pages[0].elements if e.kind == "stroke"
        )
        self.assertIsNotNone(stroke.matrix)
        self.assertTrue(stroke.points)

    def test_asset_returns_bytes(self):
        image = next(
            e for p in self.doc.pages for e in p.elements if e.kind == "image"
        )
        data = self.doc.asset(image.data["source"])
        self.assertGreater(len(data), 0)
        # magic bytes decide format, regardless of the .jpg extension
        self.assertIn(data[:4], (b"\xff\xd8\xff\xe0", b"\x89PNG"))

    def test_unknown_kind_preserved(self):
        # injected elements of unknown kinds must survive parsing
        self.doc.pages[0].elements.append(
            type(self.doc.pages[0].elements[0])(kind="table", data={"id": "t"})
        )
        kinds = {e.kind for e in self.doc.pages[0].elements}
        self.assertIn("table", kinds)


class TestRejectsNonOlf(unittest.TestCase):
    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            Document.load("/nonexistent/x.olf")


math_FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/math/26_08_24_2.olf"


@unittest.skipUnless(math_FIXTURE.exists(), "math fixture not present")
class TestPageCanvasFromViewbox(unittest.TestCase):
    """Pages draw in their own viewbox space, not always the root size."""

    def test_page_canvas_uses_viewbox_not_root(self):
        with Document.load(math_FIXTURE) as doc:
            # Root disagrees (1920x1080) but pages author in 3840x2160.
            self.assertEqual(doc.width, 1920)
            for page in doc.pages:
                self.assertAlmostEqual(page.canvas_width, 3840, places=1)
                self.assertAlmostEqual(page.canvas_height, 2160, places=1)


if __name__ == "__main__":
    unittest.main()
