"""Geometry and colour primitives.

An OLF ``matrix`` is nine numbers ``a,b,c,d,e,f,0,0,1`` meaning the 2x3 affine
map ``x' = a*x + b*y + c`` and ``y' = d*x + e*y + f`` (same ordering as SVG's
``matrix(a b c d e f)``). Only the first six numbers carry the transform.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class Matrix:
    """A 2-D affine transform (the meaningful part of the 9-number OLF form)."""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a=1.0, b=0.0, c=0.0, d=0.0, e=1.0, f=0.0):
        self.a, self.b, self.c, self.d, self.e, self.f = a, b, c, d, e, f

    @classmethod
    def parse(cls, raw):
        """Parse a 9-number comma-separated string or a 6/9-sequence."""
        if isinstance(raw, str):
            nums = [float(x) for x in raw.split(",")]
        else:
            nums = [float(x) for x in raw]
        if len(nums) == 9 and (
            abs(nums[6]) > 1e-6 or abs(nums[7]) > 1e-6 or abs(nums[8] - 1) > 1e-6
        ):
            raise ValueError(f"matrix tail must be 0,0,1: {raw!r}")
        if len(nums) not in (6, 9):
            raise ValueError(f"matrix needs 6 or 9 numbers: {raw!r}")
        return cls(*nums[:6])

    @classmethod
    def translate(cls, tx, ty):
        return cls(1.0, 0.0, tx, 0.0, 1.0, ty)

    @classmethod
    def scale(cls, sx, sy):
        return cls(sx, 0.0, 0.0, 0.0, sy, 0.0)

    def apply(self, x, y):
        return (self.a * x + self.b * y + self.c, self.d * x + self.e * y + self.f)

    def mul(self, other):
        """Return ``self · other`` (apply ``other`` first, then ``self``)."""
        a, b, c, d, e, f = self.a, self.b, self.c, self.d, self.e, self.f
        A, B, C, D, E, F = other.a, other.b, other.c, other.d, other.e, other.f
        return Matrix(
            a * A + b * D,
            a * B + b * E,
            a * C + b * F + c,
            d * A + e * D,
            d * B + e * E,
            d * C + e * F + f,
        )

    def inv(self):
        det = self.a * self.e - self.b * self.d
        if det == 0:
            raise ValueError("singular matrix has no inverse")
        return Matrix(
            self.e / det,
            -self.b / det,
            (self.b * self.f - self.e * self.c) / det,
            -self.d / det,
            self.a / det,
            (self.d * self.c - self.a * self.f) / det,
        )

    def is_identity(self, eps=1e-6):
        return (
            abs(self.a - 1) <= eps
            and abs(self.b) <= eps
            and abs(self.c) <= eps
            and abs(self.d) <= eps
            and abs(self.e - 1) <= eps
            and abs(self.f) <= eps
        )

    def to_pdf(self):
        """Six numbers for a PDF ``cm`` operator.

        PDF's ``cm`` is ``x' = a*x + c*y + e``, ``y' = b*x + d*y + f`` — the
        transpose convention relative to SVG/OLF, so b and d swap places.
        """
        return (self.a, self.d, self.b, self.e, self.c, self.f)

    def __eq__(self, other):
        return isinstance(other, Matrix) and self.to_pdf() == other.to_pdf()

    def __repr__(self):
        return f"Matrix({self.a}, {self.b}, {self.c}, {self.d}, {self.e}, {self.f})"


def parse_points(raw):
    """Parse ``"x1,y1 x2,y2 ..."`` into a list of ``(x, y)`` float pairs."""
    pts = []
    for chunk in raw.split():
        x, _, y = chunk.partition(",")
        pts.append((float(x), float(y)))
    return pts


_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


@dataclass(frozen=True)
class RGB:
    r: int
    g: int
    b: int

    @classmethod
    def parse(cls, value):
        """Parse ``#RGB`` or ``#RRGGBB``; raise ``ValueError`` otherwise."""
        m = _HEX_RE.match(value.strip())
        if not m:
            raise ValueError(f"bad colour: {value!r}")
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return cls(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    def hex(self):
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"

    def pdf(self):
        """Three components in 0..1 for PDF ``rg``/``RG`` operators."""
        return (self.r / 255.0, self.g / 255.0, self.b / 255.0)


WHITE = RGB(255, 255, 255)
BLACK = RGB(0, 0, 0)


def _linear(channel_255):
    c = channel_255 / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(color):
    """WCAG 2.x relative luminance of an :class:`RGB` colour."""
    return (
        0.2126 * _linear(color.r)
        + 0.7152 * _linear(color.g)
        + 0.0722 * _linear(color.b)
    )


def contrast_ratio(a, b):
    """WCAG contrast ratio between two :class:`RGB` colours (>= 1.0)."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _to_hsl(color):
    r, g, b = color.r / 255.0, color.g / 255.0, color.b / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2.0
    if mx == mn:
        return 0.0, 0.0, l
    d = mx - mn
    s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        h = ((g - b) / d) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return h * 60.0, s, l


def _from_hsl(h, s, l):
    c = (1.0 - abs(2.0 * l - 1.0)) * s
    x = c * (1.0 - abs((h / 60.0) % 2.0 - 1.0))
    m = l - c / 2.0
    if h < 60:
        r, g, b = c, x, 0.0
    elif h < 120:
        r, g, b = x, c, 0.0
    elif h < 180:
        r, g, b = 0.0, c, x
    elif h < 240:
        r, g, b = 0.0, x, c
    elif h < 300:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    return RGB(
        round((r + m) * 255.0),
        round((g + m) * 255.0),
        round((b + m) * 255.0),
    )


def darken_for_contrast(color, background, min_ratio=4.5):
    """Return a colour with the same hue/saturation darkened until it reaches
    ``min_ratio`` contrast against ``background`` (SPEC §7.3, light profile).

    Hue and saturation are preserved; only HSL lightness is reduced, so colour
    coding survives. If the colour already passes, it is returned unchanged.
    """
    if contrast_ratio(color, background) >= min_ratio:
        return color
    h, s, l = _to_hsl(color)
    # walk lightness down in small steps to the first passing value
    steps = 100
    for i in range(1, steps + 1):
        cand = _from_hsl(h, s, l * (1.0 - i / steps))
        if contrast_ratio(cand, background) >= min_ratio:
            return cand
        if l * (1.0 - i / steps) <= 0.0:
            break
    return BLACK
