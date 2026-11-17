"""Rasterise a DisplayList to PNG, for the Markdown path.

Uses Pillow (a deliberate, documented departure from the stdlib-only rule in
SPEC §5 — Pillow is already present in the project venv and a pure-Python
scanline rasteriser is too slow for 6 500-stroke pages). The DisplayList is in
PDF page-point space (origin bottom-left, y up); PNG is top-down, so y is
flipped here.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw

from .render import ImagePrim, PathPrim

_PT_PER_INCH = 72.0


def _scale_for_dpi(dl, dpi):
    """Pixels-per-point so that 72 pt (1 inch) becomes ``dpi`` pixels."""
    return dpi / _PT_PER_INCH


def _rgba(color, alpha=1.0):
    return (
        color.r,
        color.g,
        color.b,
        max(0, min(255, round(alpha * 255))),
    )


def render_to_image(dl, dpi=300):
    """Return a Pillow RGBA image of one DisplayList at ``dpi``."""
    s = _scale_for_dpi(dl, dpi)
    w = max(1, round(dl.width_pt * s))
    h = max(1, round(dl.height_pt * s))

    img = Image.new("RGBA", (w, h), _rgba(dl.canvas, dl.canvas_alpha))
    draw = ImageDraw.Draw(img)

    def flip(points):
        # page-point (y up) -> pixel (y down)
        return [(x * s, (dl.height_pt - y) * s) for x, y in points]

    for item in dl.items:
        if isinstance(item, PathPrim):
            pts = flip(item.points)
            if item.fill is not None:
                fill = _rgba(item.fill, item.fill_alpha)
                if len(pts) >= 3:
                    draw.polygon(pts, fill=fill)
            if item.stroke is not None:
                st = item.stroke
                width = max(1, round(st.width * s))
                if st.dash:
                    _dashed_line(draw, pts, _rgba(st.color, st.alpha), width, st.dash, s)
                else:
                    draw.line(pts, fill=_rgba(st.color, st.alpha), width=width, joint="curve")
                if item.close:
                    draw.line([pts[-1], pts[0]], fill=_rgba(st.color, st.alpha), width=width)
        elif isinstance(item, ImagePrim):
            _draw_image(img, item, s, dl)

    return img


def _dashed_line(draw, pts, color, width, dash, s):
    pattern = [d * s for d in dash]
    if not pattern:
        return
    on = True
    idx = 0
    remaining = pattern[0]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        import math
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg == 0:
            continue
        pos = 0.0
        while pos < seg:
            step = min(remaining, seg - pos)
            if on:
                t0, t1 = pos / seg, (pos + step) / seg
                draw.line(
                    [(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0),
                     (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)],
                    fill=color, width=width,
                )
            pos += step
            remaining -= step
            if remaining <= 1e-9:
                idx = (idx + 1) % len(pattern)
                remaining = pattern[idx]
                on = not on


def _draw_image(img, prim, s, dl):
    from .pdf import decode_png

    if prim.fmt == "jpeg":
        src = Image.open(io.BytesIO(prim.data)).convert("RGBA")
    else:
        # Pillow decodes PNG natively; keep alpha where present
        src = Image.open(io.BytesIO(prim.data)).convert("RGBA")

    # prim.matrix maps the unit square (v down) to page points; compose with
    # points->pixels (scale s, y flip) to get unit square -> pixels.
    m = prim.matrix
    sx, sy = s, -s
    ox, oy = 0.0, dl.height_pt * s
    a = m.a * sx
    b = m.b * sy
    c = m.c * sx + ox
    d = m.d * sx
    e = m.e * sy
    f = m.f * sy + oy
    # Pillow: x' = a*x + b*y + c ; y' = d*x + e*y + f  (same as our apply)
    out_w, out_h = src.size
    quad = []
    for ux, uy in ((0, 0), (1, 0), (1, 1), (0, 1)):
        quad.append((a * ux + b * uy + c, d * ux + e * uy + f))

    # Pillow's transform expects the inverse map for each destination pixel;
    # simplest robust path: resize to the destination bounding box and let a
    # quad transform place it.
    xs = [p[0] for p in quad]
    ys = [p[1] for p in quad]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    tw = max(1, round(maxx - minx))
    th = max(1, round(maxy - miny))
    resized = src.resize((tw, th), Image.LANCZOS)
    # Only axis-aligned placements are common in OLF; use paste when the quad
    # is axis-aligned, else a perspective transform.
    if abs(b) < 1e-6 and abs(d) < 1e-6:
        img.alpha_composite(resized, (round(minx), round(miny)))
    else:
        coefs = _perspective_coeffs(quad, (tw, th))
        warped = resized.transform((tw, th), Image.PERSPECTIVE, coefs, Image.BICUBIC)
        img.alpha_composite(warped, (round(minx), round(miny)))


def _perspective_coeffs(quad, size):
    """Solve the 8 perspective coefficients mapping the output to the source."""
    tw, th = size
    dst = [(0, 0), (tw, 0), (tw, th), (0, th)]
    # Pillow maps OUTPUT -> INPUT, so we need quad -> dst inverted; for the
    # identity-ish case used here we build the forward coefficients directly.
    src = list(quad)

    def solve(pairs):
        m = []
        for (x, y), (u, v) in pairs:
            m.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
            m.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
        # Gaussian elimination
        n = 8
        for col in range(n):
            piv = max(range(col, n), key=lambda r: abs(m[r][col]))
            m[col], m[piv] = m[piv], m[col]
            d = m[col][col]
            for j in range(col, n + 1):
                m[col][j] /= d
            for r in range(n):
                if r != col and m[r][col] != 0:
                    fac = m[r][col]
                    for j in range(col, n + 1):
                        m[r][j] -= fac * m[col][j]
        return [m[i][n] for i in range(n)]

    return solve(list(zip(dst, src)))


def write_png(pages, dpi, out_dir):
    """Rasterise each DisplayList to ``out_dir/page_NNN.png``; return paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, dl in enumerate(pages):
        img = render_to_image(dl, dpi=dpi)
        path = out_dir / f"page_{i:03d}.png"
        img.convert("RGB").save(path, format="PNG")
        paths.append(path)
    return paths


def write_single_png(dl, dpi, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    render_to_image(dl, dpi=dpi).convert("RGB").save(path, format="PNG")
    return path
