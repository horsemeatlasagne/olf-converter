import math
import unittest

from olfconv.geom import (
    BLACK,
    WHITE,
    Matrix,
    RGB,
    contrast_ratio,
    parse_points,
    relative_luminance,
)


class TestMatrix(unittest.TestCase):
    def test_parse_nine_numbers(self):
        m = Matrix.parse("1.0,0.0,0.0,0.0,1.0,0.0,0.0,0.0,1.0")
        self.assertTrue(m.is_identity())

    def test_parse_six_numbers(self):
        m = Matrix.parse([2.0, 0.0, 5.0, 0.0, 3.0, 7.0])
        self.assertEqual((m.a, m.e, m.c, m.f), (2.0, 3.0, 5.0, 7.0))

    def test_parse_rejects_bad_tail(self):
        with self.assertRaises(ValueError):
            Matrix.parse("1,0,0,0,1,0,5,0,1")

    def test_apply(self):
        m = Matrix(2.0, 0.0, 10.0, 0.0, 3.0, 20.0)
        self.assertEqual(m.apply(1.0, 1.0), (12.0, 23.0))

    def test_mul_order(self):
        # translate then scale == scale · translate
        t = Matrix.translate(10.0, 0.0)
        s = Matrix.scale(2.0, 2.0)
        combined = s.mul(t)
        self.assertEqual(combined.apply(0.0, 0.0), (20.0, 0.0))

    def test_identity_detection_tolerates_noise(self):
        m = Matrix.parse(
            "0.9999999999999997,0.0,6.139089236967266e-12,"
            "0.0,0.9999999999999997,-4.263256414560601e-14,0.0,0.0,1.0"
        )
        self.assertTrue(m.is_identity())

    def test_to_pdf_swaps_b_and_d(self):
        m = Matrix(1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
        # PDF cm order is (a, d, b, e, c, f)
        self.assertEqual(m.to_pdf(), (1.0, 4.0, 2.0, 5.0, 3.0, 6.0))

    def test_identity_not_flagged_for_real_transform(self):
        self.assertFalse(Matrix.scale(0.4, 0.4).is_identity())

    def test_inv_roundtrip(self):
        m = Matrix(2.0, 0.5, 10.0, -1.0, 3.0, 20.0)
        back = m.inv().mul(m)
        self.assertAlmostEqual(back.a, 1.0)
        self.assertAlmostEqual(back.e, 1.0)
        self.assertAlmostEqual(back.c, 0.0)
        self.assertAlmostEqual(back.f, 0.0)

    def test_inv_of_singular_raises(self):
        with self.assertRaises(ValueError):
            Matrix(0.0, 0.0, 0.0, 0.0, 0.0, 0.0).inv()


class TestPoints(unittest.TestCase):
    def test_parse_points(self):
        self.assertEqual(
            parse_points("1.5,2.5 3,4"), [(1.5, 2.5), (3.0, 4.0)]
        )


class TestColour(unittest.TestCase):
    def test_darken_keeps_passing_colour(self):
        from olfconv.geom import darken_for_contrast
        self.assertEqual(darken_for_contrast(BLACK, WHITE), BLACK)

    def test_darken_raises_pale_yellow_to_threshold(self):
        from olfconv.geom import darken_for_contrast
        c = RGB.parse("#FFE600")
        out = darken_for_contrast(c, WHITE, 4.5)
        self.assertGreaterEqual(contrast_ratio(out, WHITE), 4.5)

    def test_darken_preserves_hue_direction(self):
        from olfconv.geom import darken_for_contrast
        # a cyan must stay bluish-green, not become black arbitrarily
        out = darken_for_contrast(RGB.parse("#04CEF6"), WHITE, 4.5)
        self.assertGreater(out.b, out.r)
    def test_parse_six(self):
        self.assertEqual(RGB.parse("#FF9077"), RGB(255, 144, 119))

    def test_parse_three(self):
        self.assertEqual(RGB.parse("#F00"), RGB(255, 0, 0))

    def test_parse_bad(self):
        with self.assertRaises(ValueError):
            RGB.parse("red")

    def test_pdf_components(self):
        self.assertEqual(RGB(255, 0, 0).pdf(), (1.0, 0.0, 0.0))

    def test_luminance_bounds(self):
        self.assertAlmostEqual(relative_luminance(BLACK), 0.0)
        self.assertAlmostEqual(relative_luminance(WHITE), 1.0)

    def test_contrast_white_black(self):
        self.assertAlmostEqual(contrast_ratio(WHITE, BLACK), 21.0)

    def test_contrast_symmetric(self):
        a, b = RGB.parse("#04CEF6"), WHITE
        self.assertAlmostEqual(contrast_ratio(a, b), contrast_ratio(b, a))

    def test_contrast_pale_yellow_below_three(self):
        # measured 1.27 vs white; a naive background swap makes it vanish
        c = contrast_ratio(RGB.parse("#FFE600"), WHITE)
        self.assertLess(c, 3.0)

    def test_contrast_black_passes(self):
        self.assertGreaterEqual(contrast_ratio(BLACK, WHITE), 4.5)


if __name__ == "__main__":
    unittest.main()
