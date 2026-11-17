"""A minimal, deterministic PDF writer.

Supports the subset olfconv needs: vector paths with stroke/fill/alpha/dash,
and image XObjects. JPEG is embedded byte-for-byte via ``DCTDecode``; PNG is
decoded (stdlib ``zlib``) and re-embedded as ``FlateDecode``, with PNG alpha
factored out into an ``SMask``. No fonts, no text operators.

Output is deterministic: no timestamps, stable object order, so two runs of the
same input are byte-identical (SPEC §8).
"""

from __future__ import annotations

import zlib
from pathlib import Path

from .render import ImagePrim, PathPrim


def mm_to_pt(mm):
    return mm * 72.0 / 25.4


# --- PNG decoding -----------------------------------------------------------

_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter(raw, width, height, bpp):
    stride = width * bpp
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos : pos + stride])
        pos += stride
        if ftype == 1:      # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ftype == 2:    # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:    # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:    # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(a, prev[i], c)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"bad PNG filter {ftype}")
        out[y * stride : (y + 1) * stride] = line
        prev = line
    return bytes(out)


def decode_png(data):
    """Return (width, height, colortype, pixels) for an 8-bit PNG.

    Only 8-bit depth is supported; palette (type 3) is rejected.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    i = 8
    width = height = bitdepth = colortype = None
    idat = bytearray()
    while i < len(data):
        length = int.from_bytes(data[i : i + 4], "big")
        ctype = data[i + 4 : i + 8]
        body = data[i + 8 : i + 8 + length]
        if ctype == b"IHDR":
            width = int.from_bytes(body[0:4], "big")
            height = int.from_bytes(body[4:8], "big")
            bitdepth = body[8]
            colortype = body[9]
            if body[12] != 0:
                raise ValueError("interlaced PNG unsupported")
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            break
        i += 12 + length
    if bitdepth != 8:
        raise ValueError(f"PNG bit depth {bitdepth} unsupported")
    if colortype == 3:
        raise ValueError("palette PNG unsupported")
    if colortype not in _CHANNELS:
        raise ValueError(f"PNG colour type {colortype} unsupported")
    raw = zlib.decompress(bytes(idat))
    bpp = _CHANNELS[colortype]
    pixels = _unfilter(raw, width, height, bpp)
    return width, height, colortype, pixels


def _split_alpha(pixels, npx, channels):
    """Split interleaved RGBA/GA into (colour_bytes, alpha_bytes)."""
    colour_channels = channels - 1
    colour = bytearray(npx * colour_channels)
    alpha = bytearray(npx)
    src = 0
    for p in range(npx):
        for c in range(colour_channels):
            colour[p * colour_channels + c] = pixels[src + c]
        alpha[p] = pixels[src + colour_channels]
        src += channels
    return bytes(colour), bytes(alpha)


def _jpeg_components(data):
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
            return data[i + 9]
        i += 2 + seg_len
    return 3


# --- Object graph -----------------------------------------------------------

class _Pdf:
    def __init__(self):
        self.objects = [None]  # 1-based

    def reserve(self):
        self.objects.append(None)
        return len(self.objects) - 1

    def set(self, num, body):
        self.objects[num] = body

    def add(self, body):
        self.objects.append(body)
        return len(self.objects) - 1

    def render(self):
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0] * len(self.objects)
        for num in range(1, len(self.objects)):
            offsets[num] = len(out)
            out += f"{num} 0 obj\n".encode("latin-1")
            out += self.objects[num]
            out += b"\nendobj\n"
        xref = len(out)
        count = len(self.objects)
        out += f"xref\n0 {count}\n".encode("latin-1")
        out += b"0000000000 65535 f \n"
        for num in range(1, count):
            out += f"{offsets[num]:010d} 00000 n \n".encode("latin-1")
        out += (
            f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref}\n"
            "%%EOF\n"
        ).encode("latin-1")
        return bytes(out)


def _num(x):
    """Format a float compactly and deterministically."""
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _alpha_states(pages):
    """Collect the distinct alphas used, as an ordered list."""
    seen, out = set(), []
    for dl in pages:
        alphas = {dl.canvas_alpha}
        for it in dl.items:
            if isinstance(it, PathPrim):
                if it.stroke:
                    alphas.add(it.stroke.alpha)
                if it.fill is not None:
                    alphas.add(it.fill_alpha)
        for a in sorted(alphas):
            if a < 1.0 and round(a, 4) not in seen:
                seen.add(round(a, 4))
                out.append(round(a, 4))
    return out


def _content_stream(dl, alpha_ref, page_h):
    ops = []
    # canvas background
    r, g, b = dl.canvas.pdf()
    ops.append(f"q {_num(r)} {_num(g)} {_num(b)} rg")
    if dl.canvas_alpha < 1.0:
        ops.append(f"/{alpha_ref[round(dl.canvas_alpha, 4)]} gs")
    ops.append(f"0 0 {_num(dl.width_pt)} {_num(dl.height_pt)} re f Q")

    for it in dl.items:
        if isinstance(it, PathPrim):
            ops.append(_path_ops(it, alpha_ref))
        elif isinstance(it, ImagePrim):
            ops.append(_image_ops(it, alpha_ref))
    return "\n".join(ops)


def _path_ops(it, alpha_ref):
    parts = ["q"]
    stroke = it.stroke
    if it.fill is not None:
        if it.fill_alpha < 1.0:
            parts.append(f"/{alpha_ref[round(it.fill_alpha, 4)]} gs")
    if stroke:
        if stroke.alpha < 1.0:
            parts.append(f"/{alpha_ref[round(stroke.alpha, 4)]} gs")
        r, g, b = stroke.color.pdf()
        parts.append(f"{_num(r)} {_num(g)} {_num(b)} RG")
        parts.append(f"{_num(stroke.width)} w 1 j {stroke.cap} J")
        if stroke.dash:
            parts.append("[" + " ".join(_num(v) for v in stroke.dash) + "] 0 d")
        else:
            parts.append("[] 0 d")
    if it.fill is not None:
        r, g, b = it.fill.pdf()
        parts.append(f"{_num(r)} {_num(g)} {_num(b)} rg")

    pts = it.points
    parts.append(f"{_num(pts[0][0])} {_num(pts[0][1])} m")
    for x, y in pts[1:]:
        parts.append(f"{_num(x)} {_num(y)} l")
    if it.close:
        parts.append("h")
    if it.fill is not None and stroke:
        parts.append("B")
    elif it.fill is not None:
        parts.append("f")
    else:
        parts.append("S")
    parts.append("Q")
    return " ".join(parts)


def _image_ops(it, alpha_ref):
    a, b, c, d, e, f = it.matrix.to_pdf()
    return (
        f"q {_num(a)} {_num(b)} {_num(c)} {_num(d)} {_num(e)} {_num(f)} cm "
        f"/{it.name} Do Q"
    )


def write_pdf(pages, out):
    """Write a list of DisplayLists to ``out`` as a PDF file."""
    pdf = _Pdf()
    # 1: catalog (reserved so /Root is 1 0 R)
    pdf.reserve()
    pages_num = pdf.reserve()

    alphas = _alpha_states(pages)
    alpha_ref = {}
    gs_ids = {}
    for a in alphas:
        gs_num = pdf.reserve()
        pdf.set(gs_num, f"<< /Type /ExtGState /ca {_num(a)} /CA {_num(a)} >>".encode("latin-1"))
        gs_ids[a] = gs_num
        alpha_ref[a] = f"GS{a}"

    # images: dedupe by content across the whole document, stable names
    img_cache = {}      # data -> (name, obj_num)
    page_objs = []
    counter = [0]

    for dl in pages:
        for it in dl.items:
            if isinstance(it, ImagePrim):
                if it.data not in img_cache:
                    counter[0] += 1
                    name = f"Im{counter[0]}"
                    it.name = name
                    img_cache[it.data] = (name, _emit_image(pdf, it))
                else:
                    it.name = img_cache[it.data][0]

        content = _content_stream(dl, alpha_ref, dl.height_pt).encode("latin-1")
        comp = zlib.compress(content, 9)
        cont_num = pdf.add(
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(comp)
            + comp
            + b"\nendstream"
        )
        resources = _resources(dl, gs_ids, img_cache)
        page_obj = pdf.add(_page_dict(dl, cont_num, resources))
        page_objs.append(page_obj)

    kids = " ".join(f"{n} 0 R" for n in page_objs)
    pdf.set(pages_num, f"<< /Type /Pages /Count {len(page_objs)} /Kids [{kids}] >>".encode("latin-1"))
    pdf.set(1, f"<< /Type /Catalog /Pages {pages_num} 0 R >>".encode("latin-1"))

    Path(out).write_bytes(pdf.render())


def _page_dict(dl, cont_num, resources):
    return (
        f"<< /Type /Page /Parent 2 0 R "
        f"/MediaBox [0 0 {_num(dl.width_pt)} {_num(dl.height_pt)}] "
        f"/Contents {cont_num} 0 R /Resources {resources.decode('latin-1')} >>"
    ).encode("latin-1")


def _resources(dl, gs_ids, img_cache):
    by_name = {v[0]: v[1] for v in img_cache.values()}
    names = set()
    for it in dl.items:
        if isinstance(it, ImagePrim):
            names.add(it.name)
    xparts = [f"/{name} {by_name[name]} 0 R" for name in sorted(names)]
    gsparts = [f"/GS{a} {n} 0 R" for a, n in gs_ids.items()]
    res = "<< /ProcSet [/PDF /ImageC]"
    if gsparts:
        res += " /ExtGState << " + " ".join(gsparts) + " >>"
    if xparts:
        res += " /XObject << " + " ".join(xparts) + " >>"
    res += " >>"
    return res.encode("latin-1")


def _emit_image(pdf, it):
    """Create the image XObject; return its object number."""
    if it.fmt == "jpeg":
        ncomp = _jpeg_components(it.data)
        cs = "/DeviceGray" if ncomp == 1 else "/DeviceRGB"
        obj = pdf.add(
            (
                f"<< /Type /XObject /Subtype /Image /Width {it.px_width} "
                f"/Height {it.px_height} /ColorSpace {cs} /BitsPerComponent 8 "
                f"/Filter /DCTDecode /Length {len(it.data)} >>\nstream\n"
            ).encode("latin-1")
            + it.data
            + b"\nendstream"
        )
        return obj

    w, h, ctype, pixels = decode_png(it.data)
    npx = w * h
    smask = None
    if ctype == 6:      # RGBA
        colour, alpha = _split_alpha(pixels, npx, 4)
        cs = "/DeviceRGB"
    elif ctype == 2:    # RGB
        colour, alpha, cs = pixels, None, "/DeviceRGB"
    elif ctype == 4:    # grey + alpha
        colour, alpha = _split_alpha(pixels, npx, 2)
        cs = "/DeviceGray"
    else:               # 0 grey
        colour, alpha, cs = pixels, None, "/DeviceGray"

    if alpha is not None:
        acomp = zlib.compress(alpha, 9)
        smask = pdf.add(
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
            b"/Length %d >>\nstream\n" % (w, h, len(acomp))
            + acomp
            + b"\nendstream"
        )

    ccomp = zlib.compress(colour, 9)
    smask_entry = f" /SMask {smask} 0 R" if smask is not None else ""
    obj = pdf.add(
        (
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
            f"/ColorSpace {cs} /BitsPerComponent 8 /Filter /FlateDecode "
            f"/Length {len(ccomp)}{smask_entry} >>\nstream\n"
        ).encode("latin-1")
        + ccomp
        + b"\nendstream"
    )
    return obj

