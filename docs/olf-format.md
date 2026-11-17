# OLF format — public notes

Facts about the myViewBoard OLF container, established from the format itself and
from the shipped application. Nobody should have to re-derive these.

An OLF file is a **ZIP archive**, usually stored uncompressed.

```
content.json          document model (the only structural file)
images/<uuid>.<ext>   embedded images
thumbnails/<page-id>.png   480x270 preview per page
```

`thumbnails/<name>.png` uses the page `id` as its filename, so a thumbnail can be
matched to its page without any index.

`images/<file>` entries are referenced by `source` from an `image` element. The
file extension does not have to match the element's `mime-type` — the sample
declares `mime-type: image/png` for a `source` ending in `.jpg`.

## Document

```json
{"olf": {
  "width": 3840, "height": 2160, "viewbox": "0 0 1280 720",
  "meta": {...}, "pageset": [{"page": {...}}],
  "additional": [...], "links": [], "groups": []
}}
```

- `width`/`height` are the **authoritative** canvas size. Element coordinates
  live in this space.
- `viewbox` is `0 0 1280 720` and **disagrees** with `width`/`height`; it is not
  a scale factor and not usable as a drawing viewport. Ignore it.
- `meta` carries `id`, `create-time`, `create-version`, `create-platform`,
  `modify-time`, `modify-version`, `modify-platform`, `description`,
  `last-modify-users`. **It can contain personally identifying data** (the
  sample contains an e-mail address), so treat OLF files as private.
- `additional` is a list of `{"element": {"id", "ref", "is-locked",
  "is-replicate", "is-moveable-locked"}}` — element flags keyed by id.
- `links` and `groups` are empty in the sample; the app's parser knows
  `group-id-list`, `connector` and `ref`.

## Page

```json
{"page": {
  "id": "...", "matrix": "1,0,0,0,1,0,0,0,1",
  "viewbox": "0 0 3840 2160",
  "is-hidden": false,
  "show-grid": {"id": "..."},
  "backgrounds": [{"background": {...}}],
  "elements": [{"stroke": {...}}, {"ellipse": {...}}],
  "tools": []
}}
```

- `page.viewbox` here **is** the canvas (`0 0 3840 2160`) and agrees with
  `olf.width`/`height`.
- `show-grid` is a reference with no matching definition anywhere in
  `content.json`. The grid is application chrome, not document content. It
  cannot be reproduced from the file.
- `matrix` is the page transform, applied to every element.
- `tools` was empty in every sample page.

## Matrices

Nine numbers, comma-separated:

```
a, b, c, d, e, f, 0, 0, 1
```

Interpreted as a 2×3 affine map:

```
x' = a*x + b*y + c
y' = d*x + e*y + f
```

i.e. the same ordering as SVG's `matrix(a b c d e f)`. The trailing three values
are always `0, 0, 1`.

Effective element transform = `page.matrix * element.matrix` (page first, then
element). Values are frequently written with float noise such as
`0.9999999999999997` or `6.139089236967266e-12`; treat near-identity as
identity for output stability but do not round the actual geometry.

## Backgrounds

A page carries a list; the sample always has exactly one entry:

```json
{"background": {"id": "...", "opacity": 1.0, "type": "color", "fill": "#000000"}}
```

`type` was `"color"` on every page of the sample. The application's parser also
knows image backgrounds via `bgRef` plus `image-source`, and gradient tokens
(`linear-gradient`, `radial-gradient`, `start-color`, `stop-color`,
`direction`, `solidFill`, `noFill`). None of those appear in the sample, so their
exact JSON shape is unverified.

Backgrounds in the sample are **not** uniform across a library: real files mix
dark and light canvases, per page.

## Elements

Every element is a single-key object. The key names the kind:

```json
{"stroke": {"id": "...", "points": "...", ...}}
```

Kinds observed in the sample: `stroke`, `polyline`, `polygon`, `ellipse`,
`pseudo3Dshape`, `image`. Kinds the application's parser supports that are **not**
in the sample: `text`, `shape`, `connector`, `table`, `video`, `group`.

### Common fields

All elements carry `id`, and most carry `x`, `y`, `width`, `height`,
`matrix`. **`x`/`y`/`width`/`height` are bounding-box metadata, not an origin for
`points`.** Points are in canvas coordinates already; do not translate by `x`/`y`.

### `stroke` (freehand ink)

```json
{"id", "x", "y", "width", "height",
 "stroke": "#FF9077", "opacity": 1.0,
 "pen-type": "pen", "pen-width": 6.0, "pen-height": 6.0,
 "is-highlighter": false, "is-auto-smoothing": true,
 "points": "97.5,99.63 97.5,99.63 95.98,98.14 ...",
 "matrix": "..."}
```

- `points` is a space-separated list of `x,y` pairs (comma inside the pair).
- Repeated consecutive points do occur and are harmless.
- `is-auto-smoothing: true` means the points are already smoothed; do not
  re-smooth.
- `is-highlighter: true` marks highlighter strokes, which the app draws
  semi-transparent.
- `pen-width` in canvas units.

### `polyline` (line / arrow / measurement)

```json
{"id", "points", "stroke": "#9DCF62", "stroke-width": 2.0,
 "stroke-opacity": 1.0, "stroke-dasharray": "18.0,12.0",
 "lineshape-start": "round", "lineshape-end": "round",
 "show-angle-measurement": "", "show-length-measurement": "...",
 "matrix": "..."}
```

`stroke-dasharray` may be the empty string. `lineshape-start`/`-end` give the
line caps. Whether an arrow head is drawn is **not** expressed by a field in the
sample; the app's parser knows `arrow`, `is-show-in`, `is-show-out`,
`connector-type`, `start-point`, `second-point`, `end-point`, `eBezier`.

### `polygon`

Same shape as `polyline` plus `fill` / `fill-opacity`, and booleans
`is-hand-drawn`, `is-show-outcircle`, `is-show-incircle`, `is-show-segment`.

### `ellipse`

```json
{"cx": 570.35, "cy": 478.82, "rx": 217.15, "ry": 23.37,
 "stroke", "stroke-width", "stroke-opacity", "fill", "fill-opacity",
 "angle-start": 0.0, "angle-end": 359.9, "is-pie": false,
 "boundary": "..."}
```

`angle-start`/`angle-end` in degrees; `359.9` means a full ellipse. `is-pie`
selects wedge rendering. `boundary` is `x1 y1 x2 y2` of the bounding box.

### `pseudo3Dshape`

```json
{"3Dtype": "sphere", "fill": "#000000", "fill-opacity": 0.0,
 "stroke": "#90F321", "stroke-width": 2.0, "stroke-opacity": 1.0,
 "points": "478.47,627.49 650.50,796.90",
 "boundary": "2084.8 324.0 2156.8 394.9", "matrix": "..."}
```

A sphere is a circle whose diameter is the pair of `points` (equivalently the
`boundary` box). `fill-opacity: 0.0` with a black fill is common and means
"outline only". Only `sphere` was observed.

### `image`

```json
{"id", "x": 0.0, "y": 0.0, "width": 444.0, "height": 446.0,
 "mime-type": "image/png", "source": "images/<uuid>.jpg",
 "matrix": "1.0,0.0,1968.28,0.0,1.0,1148.09,0.0,0.0,1.0"}
```

`source` is a path inside the same ZIP. `width`/`height` are the placement size
in canvas units; the file's own pixel size is independent. Placement is carried
by `matrix` (this is one of the few kinds where `x`/`y` really are `0`).

### Kinds not present in the sample

From the application's parser string table, the following field families exist
but their exact JSON shape is unverified:

- `text`: `font-size`, `font-style`, `font-weight`, `font-family`,
  `font-stretch`, `text-decoration`, `baseline-align`, `paragraph`,
  `text-align`, `text-blocks-container`, `bullet-list`, `bullet-item`
- `table`: `cell-content`, `cell-column`, `cell-background`, `merge-cell`,
  `merge-cell-rows`, `merge-cell-columns`, `hMerge`, `vMerge`,
  `column-lengths-array`, `row-lengths-array` (and `-min-` variants)
- `shape`: preset geometry names (`roundRect`, `diamond`, `parallelogram`,
  `flowChart*`, `star10`–`star32`, `cloud`, `callout*`, `bracket*`, arrows),
  plus `rotation-angle`, `stroke-linecap`
- `connector`: `connector-type`, `start-point`, `second-point`, `end-point`,
  `eBezier`, `eBezierArrow`
- `video`: `media-type`, `videos`, `www.youtube.com/embed`, `widget-player`,
  `Tool_VIDEO_WIDGET`, `is-sandbox`
- `group`: `group-id-list`, with `amt` on related objects

## Reference: rendering in the application

- OLF parsing and writing is a **local Rust crate** (`parser_v3`) reached
  through C ABI `_convert_olf` / `_convert_olf_by_pages`.
- PDF export is **local and raster**: each page is captured to a bitmap and
  embedded as an image XObject in a PDF built by `dart_pdf`. Exported PDFs have
  no selectable text.
- There is no export, conversion, OCR or AI endpoint in the application. Its
  only handwriting facility is on-device MLKit Digital Ink.
- The application's own light theme swaps the page background and leaves ink
  colours untouched, which makes pale inks unreadable on white.

## Reference: sample file statistics

`26_09_22_coulomb.olf` — 7 pages, 6 525 elements: `stroke` 6 462, `polyline` 40,
`image` 8, `polygon` 7, `pseudo3Dshape` 4, `ellipse` 4. All pages
`#000000` background. 6 532 coloured elements; 91.2 % of them fall below 3:1
contrast against white, so a naive background swap renders most ink invisible.
