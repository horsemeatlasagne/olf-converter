import unittest
from pathlib import Path

from olfconv.olf import Document
from olfconv.render import FAITHFUL, LIGHT, ImagePrim, PathPrim, render_page

FIXTURE = Path(__file__).resolve().parents[1] / "devdocs/examples/coulomb/26_09_22_coulomb.olf"
SCALE = 841.889764 / 3840  # 297 mm width


class TestRenderGeometry(unittest.TestCase):
    def setUp(self):
        self.doc = Document.load(FIXTURE)

    def tearDown(self):
        self.doc.close()

    def test_page_box(self):
        dl = render_page(self.doc.pages[0], FAITHFUL, SCALE, doc=self.doc)
        self.assertAlmostEqual(dl.width_pt, 841.889764, places=3)
        self.assertAlmostEqual(dl.height_pt, 473.562992, places=3)

    def test_black_canvas(self):
        dl = render_page(self.doc.pages[0], FAITHFUL, SCALE, doc=self.doc)
        self.assertEqual(dl.canvas.hex(), "#000000")

    def test_all_points_inside_page(self):
        dl = render_page(self.doc.pages[0], FAITHFUL, SCALE, doc=self.doc)
        for item in dl.items:
            if isinstance(item, PathPrim):
                for x, y in item.points:
                    self.assertGreaterEqual(x, -1.0)
                    self.assertLessEqual(x, dl.width_pt + 1.0)
                    self.assertGreaterEqual(y, -1.0)
                    self.assertLessEqual(y, dl.height_pt + 1.0)

    def test_no_warnings_for_tier1_only_document(self):
        for page in self.doc.pages:
            dl = render_page(page, FAITHFUL, SCALE, doc=self.doc)
            self.assertEqual(dl.warnings, [], f"page {page.id}")

    def test_unknown_kind_warns(self):
        page = self.doc.pages[0]
        page.elements.append(type(page.elements[0])(kind="table", data={"id": "t1"}))
        dl = render_page(page, FAITHFUL, SCALE, doc=self.doc)
        self.assertEqual(len(dl.warnings), 1)
        self.assertIn("table", dl.warnings[0])

    def test_images_placed_inside_page(self):
        dl = render_page(self.doc.pages[0], FAITHFUL, SCALE, doc=self.doc)
        images = [i for i in dl.items if isinstance(i, ImagePrim)]
        self.assertEqual(len(images), 2)
        for img in images:
            for ux, uy in ((0, 0), (1, 0), (1, 1), (0, 1)):
                x, y = img.matrix.apply(ux, uy)
                self.assertGreaterEqual(x, 0)
                self.assertLessEqual(x, dl.width_pt)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(y, dl.height_pt)

    def test_light_profile_swaps_dark_canvas(self):
        dl = render_page(self.doc.pages[0], LIGHT, SCALE, doc=self.doc)
        self.assertEqual(dl.canvas.hex(), "#FFFFFF")

    def test_light_profile_raises_ink_contrast(self):
        from olfconv.geom import contrast_ratio
        from olfconv.olf import RGB
        cache = {}
        dl = render_page(self.doc.pages[0], LIGHT, SCALE, doc=self.doc, color_cache=cache)
        white = RGB(255, 255, 255)
        for item in dl.items:
            if isinstance(item, PathPrim) and item.stroke:
                self.assertGreaterEqual(contrast_ratio(item.stroke.color, white), 4.5)

    def test_light_profile_cache_is_shared(self):
        cache = {}
        render_page(self.doc.pages[0], LIGHT, SCALE, doc=self.doc, color_cache=cache)
        self.assertTrue(cache)   # dark canvas forced at least one adjustment


if __name__ == "__main__":
    unittest.main()
