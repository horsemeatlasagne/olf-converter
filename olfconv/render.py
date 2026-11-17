"""Turn OLF pages into a renderer-agnostic display list.

The :class:`DisplayList` is the key seam (see SPEC §5.1): it holds drawing
primitives already expressed in *PDF page-point space* (origin bottom-left, y
up) plus the canvas colour. The PDF writer consumes it directly; a future
rasteriser consumes the same list, so a rendering bug is reproducible without
producing a file.

Only the faithful profile is implemented in milestone 1. ``light`` (background
swap + contrast darkening) arrives in milestone 2.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .geom import Matrix, RGB, darken_for_contrast, relative_luminance
from .olf import Page

FAITHFUL = "faithful"
LIGHT = "light"

# Elements we can draw. Everything else is warned about and skipped.
TIER1 = {"stroke", "polyline", "polygon", "ellipse", "pseudo3Dshape", "image"}

_HIGHLIGHTER_ALPHA = 0.35
_CONTRAST_THRESHOLD = 4.5
_LIGHT_CANVAS = RGB(255, 255, 255)


@dataclass(frozen=True)
class LineStyle:
    color: RGB
    width: float
    alpha: float = 1.0
    dash: tuple | None = None
    cap: int = 0            # PDF line cap: 0 butt, 1 round, 2 square


@dataclass(frozen=True)
class PathPrim:
    points: tuple                 # tuple of (x, y) in PDF page points
    close: bool
    stroke: LineStyle | None
    fill: RGB | None = None
    fill_alpha: float = 1.0


@dataclass
class ImagePrim:
    matrix: Matrix                # maps unit square -> PDF page points
    data: bytes
    fmt: str                      # 'jpeg' | 'png'
    px_width: int
    px_height: int
    name: str = ""                # XObject resource name, assigned by the writer


@dataclass
class DisplayList:
    width_pt: float
    height_pt: float
    canvas: RGB
    canvas_alpha: float = 1.0
    items: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _cap_code(name):
    return {"round": 1, "square": 2}.get(name, 0)


def _dash(raw):
    if not raw:
        return None
    parts = [float(x) for x in str(raw).split(",") if x.strip() not in ("", "0", "0.0")]
    return tuple(parts) or None


def sniff_image_format(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return None


def _png_size(data):
    # IHDR width/height are big-endian uint32 at byte offsets 16 and 20
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _jpeg_size(data):
    i = 2
    n = len(data)
    while i < n - 9:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = int.from_bytes(data[i + 2 : i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h = int.from_bytes(data[i + 5 : i + 7], "big")
            w = int.from_bytes(data[i + 7 : i + 9], "big")
            return w, h
        i += 2 + seg_len
    raise ValueError("cannot read JPEG dimensions")


def _image_size(data, fmt):
    return _png_size(data) if fmt == "png" else _jpeg_size(data)


def _sample_ellipse(cx, cy, rx, ry, start_deg, end_deg, pie):
    """Return local-space points approximating an elliptical arc or full ellipse."""
    sweep = end_deg - start_deg
    if sweep <= 0:
        sweep += 360.0
    full = sweep >= 359.9
    seg = max(16, int(abs(sweep) / 360.0 * 180))
    a0 = math.radians(start_deg)
    a1 = math.radians(start_deg + sweep)
    pts = []
    if pie and not full:
        pts.append((cx, cy))
    for i in range(seg + 1):
        t = a0 + (a1 - a0) * i / seg
        pts.append((cx + rx * math.cos(t), cy + ry * math.sin(t)))
    if pie and not full:
        pass  # already closed back to centre by the polygon close rule
    return pts, full


def _sphere_circle(points):
    """From a diameter pair return (cx, cy, r) in local space."""
    (x0, y0), (x1, y1) = points[0], points[1]
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    r = math.hypot(x1 - x0, y1 - y0) / 2.0
    return cx, cy, r


class _Profile:
    """How colours are treated for one render pass."""

    def __init__(self, mode, color_cache):
        self.mode = mode
        self._cache = color_cache

    def canvas_colour(self, page):
        """Return (colour, alpha) for the page background."""
        orig, alpha = RGB(255, 255, 255), 1.0
        if page.backgrounds and page.backgrounds[0].fill is not None:
            orig = page.backgrounds[0].fill
            alpha = page.backgrounds[0].opacity
        if self.mode == FAITHFUL:
            return orig, alpha
        # LIGHT: if the page is already light, leave everything untouched
        if relative_luminance(orig) >= 0.5:
            return orig, alpha
        return _LIGHT_CANVAS, 1.0

    def ink(self, color):
        """Map an ink colour for the active profile, memoised per run."""
        if self.mode == FAITHFUL:
            return color
        if color in self._cache:
            return self._cache[color]
        mapped = darken_for_contrast(color, _LIGHT_CANVAS, _CONTRAST_THRESHOLD)
        self._cache[color] = mapped
        return mapped


def render_page(page: Page, profile=FAITHFUL, scale=1.0, doc=None, color_cache=None):
    """Render one page into a :class:`DisplayList` in PDF page-point space.

    ``profile`` selects the colour policy: ``FAITHFUL`` reproduces the OLF
    verbatim (PDF path); ``LIGHT`` swaps a dark canvas for white and darkens
    any ink whose contrast against white is below 4.5:1 (Markdown path).

    ``color_cache`` (a dict) lets a caller reuse colour adjustments across
    pages so one source colour maps to one adjusted colour for the whole run.
    """
    w_pt = page.canvas_width * scale
    h_pt = page.canvas_height * scale
    flip = Matrix(scale, 0.0, 0.0, 0.0, -scale, h_pt)

    prof = _Profile(profile, color_cache if color_cache is not None else {})
    canvas, canvas_alpha = prof.canvas_colour(page)

    dl = DisplayList(width_pt=w_pt, height_pt=h_pt, canvas=canvas, canvas_alpha=canvas_alpha)

    flip_page = flip.mul(page.matrix)
    for el in page.elements:
        eff = flip_page.mul(el.matrix)
        width_scale = math.sqrt(abs(eff.a * eff.e - eff.b * eff.d))
        try:
            prim = _render_element(el, eff, flip_page, width_scale, page, dl, doc, prof)
        except Exception as exc:  # never let one element kill the page
            dl.warnings.append(f"page {page.id}: {el.kind} {el.id} failed: {exc}")
            continue
        for p in prim:
            dl.items.append(p)
    return dl


def _render_element(el, eff, flip_page, width_scale, page, dl, doc, prof):
    kind = el.kind
    d = el.data
    if kind not in TIER1:
        dl.warnings.append(f"page {page.id}: skipping unsupported kind '{kind}' ({el.id})")
        return []

    if kind == "stroke":
        pts = [eff.apply(x, y) for x, y in el.points]
        if not pts:
            return []
        alpha = float(d.get("opacity", 1.0))
        if d.get("is-highlighter"):
            alpha *= _HIGHLIGHTER_ALPHA
        style = LineStyle(
            color=prof.ink(RGB.parse(d["stroke"])),
            width=max(float(d.get("pen-width", 1.0)) * width_scale, 0.1),
            alpha=alpha,
            cap=1,
        )
        return [PathPrim(points=tuple(pts), close=False, stroke=style)]

    if kind == "polyline":
        pts = [eff.apply(x, y) for x, y in el.points]
        if not pts:
            return []
        style = LineStyle(
            color=prof.ink(RGB.parse(d["stroke"])),
            width=max(float(d.get("stroke-width", 1.0)) * width_scale, 0.1),
            alpha=float(d.get("stroke-opacity", 1.0)),
            dash=_dash(d.get("stroke-dasharray")),
            cap=_cap_code(d.get("lineshape-end")),
        )
        return [PathPrim(points=tuple(pts), close=False, stroke=style)]

    if kind in ("polygon",):
        pts = [eff.apply(x, y) for x, y in el.points]
        if not pts:
            return []
        fill_c, fill_a = _fill(d, prof)
        style = LineStyle(
            color=prof.ink(RGB.parse(d["stroke"])),
            width=max(float(d.get("stroke-width", 1.0)) * width_scale, 0.1),
            alpha=float(d.get("stroke-opacity", 1.0)),
            dash=_dash(d.get("stroke-dasharray")),
            cap=_cap_code(d.get("lineshape-end")),
        )
        return [PathPrim(points=tuple(pts), close=True, stroke=style, fill=fill_c, fill_alpha=fill_a)]

    if kind == "ellipse":
        return _render_ellipse(d, eff, width_scale, prof)

    if kind == "pseudo3Dshape":
        return _render_sphere(el, eff, width_scale, prof)

    if kind == "image":
        return _render_image(el, flip_page, page, doc)

    return []


def _fill(d, prof):
    fill_op = float(d.get("fill-opacity", 0.0))
    if fill_op <= 0:
        return None, 1.0
    try:
        return prof.ink(RGB.parse(d.get("fill", "#000000"))), fill_op
    except ValueError:
        return None, 1.0


def _render_ellipse(d, eff, width_scale, prof):
    pts, full = _sample_ellipse(
        float(d["cx"]), float(d["cy"]), float(d["rx"]), float(d["ry"]),
        float(d.get("angle-start", 0.0)), float(d.get("angle-end", 359.9)),
        bool(d.get("is-pie")),
    )
    dev = [eff.apply(x, y) for x, y in pts]
    fill_c, fill_a = _fill(d, prof)
    style = LineStyle(
        color=prof.ink(RGB.parse(d["stroke"])),
        width=max(float(d.get("stroke-width", 1.0)) * width_scale, 0.1),
        alpha=float(d.get("stroke-opacity", 1.0)),
        dash=_dash(d.get("stroke-dasharray")),
    )
    return [PathPrim(points=tuple(dev), close=full, stroke=style, fill=fill_c, fill_alpha=fill_a)]


def _render_sphere(el, eff, width_scale, prof):
    d = el.data
    pts = el.points
    if len(pts) < 2:
        return []
    cx, cy, r = _sphere_circle(pts)
    local, _ = _sample_ellipse(cx, cy, r, r, 0.0, 359.9, False)
    dev = [eff.apply(x, y) for x, y in local]
    fill_c, fill_a = _fill(d, prof)
    style = LineStyle(
        color=prof.ink(RGB.parse(d["stroke"])),
        width=max(float(d.get("stroke-width", 1.0)) * width_scale, 0.1),
        alpha=float(d.get("stroke-opacity", 1.0)),
    )
    return [PathPrim(points=tuple(dev), close=True, stroke=style, fill=fill_c, fill_alpha=fill_a)]


def _render_image(el, flip_page, page, doc):
    d = el.data
    if doc is None:
        return []
    data = doc.asset(d["source"])
    fmt = sniff_image_format(data)
    if fmt is None:
        return []
    px_w, px_h = _image_size(data, fmt)
    w = float(d.get("width", px_w))
    h = float(d.get("height", px_h))
    # Placement uses the page·element matrix WITHOUT the flip, because the
    # image unit-square convention already orients rows top-down; the writer
    # derives an explicit unit-square->device matrix from these fields.
    place = Matrix.parse(d.get("matrix", "1,0,0,0,1,0"))
    prim = ImagePrim(
        matrix=_image_device_matrix(place, w, h, flip_page),
        data=data,
        fmt=fmt,
        px_width=px_w,
        px_height=px_h,
    )
    return [prim]


def _image_device_matrix(place, w, h, flip_page):
    """Unit-square (0..1)^2 -> PDF device points matrix for an image.

    Derivation: local (x,y) in [0,w]x[0,h] with y down maps through
    ``place`` to canvas, then through the page flip+scale to PDF points. The
    image's own pixel row 0 is the top, so v_unit = 1 - y/h.
    """
    # local y-down -> device y-up, but without the w,h scale yet
    eff = flip_page.mul(place)
    a, b, c, d, e, f = eff.a, eff.b, eff.c, eff.d, eff.e, eff.f
    # device_x = a*(w*xu) + b*(h*(1-yu)) + c
    # device_y = d*(w*xu) + e*(h*(1-yu)) + f
    A = a * w
    B = -b * h
    C = b * h + c
    D = d * w
    E = -e * h
    F = e * h + f
    # apply-convention: x' = A*xu + B*yu + C, y' = D*xu + E*yu + F
    return Matrix(A, B, C, D, E, F)
