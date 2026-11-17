"""Read an OLF container into a small document model.

An OLF file is a ZIP: ``content.json`` (the document model) plus ``images/``
and ``thumbnails/``. This module only *reads*; it never writes an OLF.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .geom import RGB, Matrix, parse_points


@dataclass(frozen=True)
class Background:
    type: str            # 'color' in every observed file
    fill: RGB | None
    opacity: float


@dataclass
class Element:
    kind: str            # single-key discriminator: 'stroke', 'image', ...
    data: dict           # the raw element dict (kind-specific fields intact)
    _matrix: Matrix | None = None

    @property
    def id(self):
        return self.data.get("id", "")

    @property
    def matrix(self):
        if self._matrix is None:
            self._matrix = Matrix.parse(self.data.get("matrix", "1,0,0,0,1,0"))
        return self._matrix

    @property
    def points(self):
        raw = self.data.get("points")
        return parse_points(raw) if raw else []


@dataclass
class Page:
    id: str
    matrix: Matrix
    backgrounds: list[Background]
    elements: list[Element]
    show_grid: bool
    canvas_width: float = 0.0
    canvas_height: float = 0.0


@dataclass
class Document:
    path: Path
    width: float
    height: float
    meta: dict
    pages: list[Page]
    _zip: zipfile.ZipFile | None = field(default=None, repr=False)

    @classmethod
    def load(cls, path):
        path = Path(path)
        zf = zipfile.ZipFile(path)
        try:
            raw = json.loads(zf.read("content.json"))
        except KeyError as exc:
            zf.close()
            raise ValueError(f"{path}: not an OLF (no content.json)") from exc
        olf = raw.get("olf")
        if olf is None:
            zf.close()
            raise ValueError(f"{path}: content.json has no 'olf' root")

        w = float(olf["width"])
        h = float(olf["height"])
        pages = [_load_page(p["page"], w, h) for p in olf.get("pageset", [])]
        return cls(
            path=path,
            width=w,
            height=h,
            meta=olf.get("meta", {}),
            pages=pages,
            _zip=zf,
        )

    def asset(self, source):
        """Return the bytes of a zip entry referenced as an image ``source``."""
        if self._zip is None:
            raise RuntimeError("document is closed")
        return self._zip.read(source)

    def close(self):
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def pii_warning(self):
        """Return a warning string if metadata names an editor, else None."""
        users = self.meta.get("last-modify-users")
        if not users:
            return None
        return (
            "This OLF records editor identity in meta.last-modify-users; "
            "blank it with tools/olf-strip-pii.py before sharing derived files."
        )


def _parse_viewbox(raw):
    """Return (width, height) from a ``"minx miny w h"`` or comma form, or None."""
    if raw is None:
        return None
    nums = [x for x in re.split(r"[\s,]+", str(raw).strip()) if x]
    if len(nums) != 4:
        return None
    try:
        w, h = float(nums[2]), float(nums[3])
    except ValueError:
        return None
    return (w, h) if w > 0 and h > 0 else None


def _load_page(pdict, canvas_width, canvas_height):
    backgrounds = [_load_background(b["background"]) for b in pdict.get("backgrounds", [])]
    elements = []
    for item in pdict.get("elements", []):
        (kind, data), = item.items()
        elements.append(Element(kind=kind, data=data))
    # Element coordinates are authored in the page's own viewbox space, which is
    # not always the document root width/height (e.g. root 1920x1080 but pages
    # draw on 3840x2160). Prefer the per-page viewbox; fall back to root dims.
    page_box = _parse_viewbox(pdict.get("viewbox"))
    cw, ch = page_box if page_box is not None else (canvas_width, canvas_height)
    return Page(
        id=pdict.get("id", ""),
        matrix=Matrix.parse(pdict.get("matrix", "1,0,0,0,1,0,0,0,1")),
        backgrounds=backgrounds,
        elements=elements,
        show_grid=bool(pdict.get("show-grid")),
        canvas_width=cw,
        canvas_height=ch,
    )


def _load_background(bdict):
    fill = None
    if bdict.get("type") == "color" and bdict.get("fill"):
        try:
            fill = RGB.parse(bdict["fill"])
        except ValueError:
            fill = None
    return Background(
        type=bdict.get("type", ""),
        fill=fill,
        opacity=float(bdict.get("opacity", 1.0)),
    )
