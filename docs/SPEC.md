# SPEC — olfconv

Status: approved. Implemented in this repository; open items are tracked in §12.

## 1. Purpose

A command-line tool that converts a myViewBoard **OLF** file into:

1. **PDF** — faithful, vector, offline, no third-party dependencies.
2. **Markdown** — via the official MinerU cloud API (the default output
   format). An LLM correction pass is optional and enabled by `--llm`.

The PDF path must work with no network access. The
Markdown path is explicitly lossy and best-effort.

## 2. Non-goals

- No local MinerU inference (no models, no GPU, no `mineru` package installed).
- No re-implementation of myViewBoard's raster export. We produce a better
  (vector) PDF; matching the app's output pixel-for-pixel is not a requirement.
- No OLF *writing*. Read-only.
- No OCaml/RE pipeline work. Format research lives in `devdocs/` and feeds this
  tool as data, not as code.
- No typed-text Markdown merger in v1 (see §12, open item O-2).

## 3. Vocabulary

See `GLOSSARY.md`. Terms used below: *page*, *element*, *ink*, *canvas*,
*faithful render*, *light render*, *correction pass*, *figure crop*.

## 4. CLI

```
python -m olfconv INPUT [-o OUT] [--format pdf|md|both|assets]
                            [--mode faithful|light]     # pdf path only
                            [--dpi N]                   # md path render
                            [--lang CODE]               # MinerU language
                            [--model pipeline|vlm]
                            [--llm]                     # opt-in correction pass
                            [--keep-workdir]
                            [-v|-q]
```

Defaults: `--format md`, `--mode faithful`, `--dpi 300`, `--lang latin`,
`--model vlm`, correction pass off.

`INPUT` may be one `.olf` file or a directory. In conversion modes a
directory is expanded non-recursively to its sorted direct `.olf` children;
`-o` then names the output directory. Output naming for one input: `input.pdf`,
`input.md` + `assets/input/`. In `assets` mode, `INPUT` is a Markdown file or
directory and the direct `.md`/`.markdown` children are localized in place.

Exit codes: `0` success, `2` bad input file, `3` render error, `4` missing
credentials, `5` MinerU API failure, `6` LLM pass failure.

The tool must never silently produce a partial artifact: write to a temp path
and rename on success.

## 5. Modules

| module            | responsibility                                                                                                       | may import           |
| ----------------- | -------------------------------------------------------------------------------------------------------------------- | -------------------- |
| `olfconv.olf`     | open the zip, parse `content.json`, expose pages/elements/backgrounds as dataclasses; resolve image sources to bytes | stdlib               |
| `olfconv.geom`    | 2×3 affine matrix parse/multiply/invert; page→device transform; colour parsing, luminance, contrast adjustment       | stdlib               |
| `olfconv.render`  | element → drawing primitives in a device coordinate space; two profiles (`faithful`, `light`)                        | geom, olf            |
| `olfconv.pdf`     | minimal PDF writer: objects, pages, content streams, ExtGState alpha, JPEG and PNG XObjects                          | stdlib (`zlib` only) |
| `olfconv.raster`  | `render` output → PNG at a given DPI (`--dpi`), for the MD path                                                      | render               |
| `olfconv.mineru`  | cloud API client: presigned upload, poll, download zip, extract                                                      | stdlib (`urllib`)    |
| `olfconv.assets`  | localize MinerU bundle images and remote Markdown image URLs into `assets/<stem>/`                                   | stdlib (`urllib`)    |
| `olfconv.correct` | OpenAI-compatible chat client; per-page correction; figure-reference validation; whole-document heading pass         | stdlib (`urllib`)    |
| `olfconv.cli`     | argument parsing, orchestration, logging, exit codes                                                                 | all                  |

No module may import `mineru` or any third-party distribution. `httpx` is not
required: `urllib.request` covers the three MinerU calls and the LLM call.
`requirements.txt` therefore stays empty in v1.

### 5.1 Interfaces (stable, must be testable without network)

```python
# olfconv.olf
Document.load(path: Path) -> Document
Document.pages -> list[Page]
Page.elements -> list[Element]         # ordered, unknown kinds preserved
Element.kind -> str                    # 'stroke'|'polyline'|'polygon'|'ellipse'|'pseudo3dshape'|'image'|...
Page.backgrounds -> list[Background]
Document.asset(source: str) -> bytes   # image bytes out of the zip

# olfconv.render
render_page(page: Page, profile: Profile, scale: float) -> DisplayList
#   DisplayList = ordered list of primitives in page-point space, plus
#   per-page canvas colour. renderer-agnostic: the PDF writer and the
#   rasteriser consume the same list.

# olfconv.pdf
write_pdf(pages: list[DisplayList], out: Path) -> None

# olfconv.raster
write_png(pages: list[DisplayList], dpi: int, out_dir: Path) -> list[Path]

# olfconv.assets
localize_markdown(markdown, assets_dir, source_images=None) -> (markdown, report)
localize_file(md_path, source_images=None) -> report
localize_directory(directory) -> list[report]
```

The `DisplayList` boundary is the key seam: it makes the renderer testable
without PDFs, and lets the PDF writer and rasteriser share one code path.

## 6. Data flow

### 6.1 PDF path (offline)

```
.olf → olf.Document → render.render_page(profile=faithful, scale=S)
     → pdf.write_pdf → out.pdf
```

`S` maps canvas units to PDF points: `S = page_width_pt / page.canvas_width`,
where `page.canvas_width` comes from the page viewbox (§7.1).
Page box: **297 × 167 mm** (841.89 × 473.39 pt), no margins, 16:9 preserved.

### 6.2 Markdown path

```
.olf → render.render_page(profile=light, scale=S300)
     → raster.write_png  ──┬→ upload PNGs (or a light PDF) to MinerU
                           └→ keep PNGs for the correction pass
MinerU → zip → full.md + content_list.json + images/
     → copy images/x to assets/<stem>/ and rewrite links
     → download/validate remote image URLs into the same assets dir
     → per page: correct(page_png, mineru_md_page) → corrected_md_page
     → validate figure refs; re-insert any dropped ones
     → whole-document text-only heading pass
     → out.md + assets/<out-stem>/
```

One render serves both consumers. The correction pass sees the **light
render** (that is what was validated in `devdocs/examples/coulomb/white-bg-corrige.md`), not
the faithful one.

## 7. Rendering rules

### 7.1 Coordinates

- Canvas is the **page's own `viewbox`** (`0 0 W H`), which is where element
  coordinates are authored. This is 3840 × 2160 in every observed file. Do not
  trust the document-root `width/height`: it matches the page in some files
  (coulomb: 3840×2160) but not others (math: root 1920×1080 with 3840×2160
  pages), and scaling by a too-small root clips the right half of every page.
  Fall back to root `width/height` only when a page carries no `viewbox`.
- The document-root `viewbox` is also unreliable (coulomb: `0 0 1280 720`) and
  is never used.
- Matrices are nine numbers `a,b,c,d,e,f,0,0,1` meaning
  `x' = a·x + b·y + c`, `y' = d·x + e·y + f`.
- Effective transform per element = `page.matrix · element.matrix`.
- Element `x`/`y`/`width`/`height` are bounding-box metadata, **not** the
  origin of `points`. Do not translate by them.

### 7.2 Element kinds — Tier 1

| kind            | geometry                                                                                          | paint                                                                |
| --------------- | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `stroke`        | `points` as a polyline path; `pen-width` as line width; points are already smoothed               | `stroke`, `opacity`; `is-highlighter: true` ⇒ multiply alpha by 0.35 |
| `polyline`      | `points`; `stroke-width`; `stroke-dasharray` if non-empty; caps from `lineshape-start`/`-end`     | stroke only                                                          |
| `polygon`       | `points` closed                                                                                   | `fill` if `fill-opacity > 0`, then stroke                            |
| `ellipse`       | `cx`,`cy`,`rx`,`ry`; `angle-start`/`angle-end`; `is-pie`                                          | fill path then stroke; full ellipse when the sweep ≥ 359.9°          |
| `pseudo3Dshape` | `3Dtype: sphere` ⇒ circle at the boundary centre with r = ½·min(w,h); `points` is a diameter pair | fill then stroke                                                     |
| `image`         | `source` → bytes from the zip; placed at `matrix` with `width`/`height`                           | XObject, no alpha handling in v1                                     |

Anything else (Tier 2/3 — `text`, `shape`, `connector`, `table`, `video`,
`group`): draw nothing, emit one warning per (page, kind) with the element id,
and count it. A run that skipped elements must print a summary line.

### 7.3 Colours and contrast

- Parse `#RRGGBB`. Compute WCAG relative luminance and contrast ratio.
- **Faithful profile:** every colour and the page background reproduced
  verbatim. No adjustment. Used for the PDF path.
- **Light profile:** the page's actual background is read from the OLF
  (per page, not assumed). If the background is already light
  (contrast-relevant luminance ≥ 0.5), leave ink untouched. Otherwise set the
  canvas to white and, for each ink colour whose contrast against **that
  canvas** is below **4.5:1**, darken it by reducing HSL lightness with hue
  and saturation preserved until it passes.
- No cross-colour optimisation (no minimum perceptual distance). Two inks may
  converge; this was accepted, because the colour coding carries little
  meaning for this user.
- The same adjustment is applied consistently across a document: one colour
  maps to one adjusted colour, cached per run.

### 7.4 Grid

`page.show-grid` is app chrome with no data in `content.json`. **Do not draw a
grid.** (The faithful render therefore differs visibly from the app's canvas;
that is intended.)

## 8. PDF writer rules

- One page object per OLF page; MediaBox omitted and page box set to
  841.89 × 473.39 pt.
- Vector content only: path operators, `RG`/`rg`, `w`, `d`, `gs` for
  transparency, `q`/`Q` around each element transform.
- Images: JPEG embedded with `DCTDecode` (byte passthrough, no re-encode);
  PNG decoded via `zlib` + unfilter, re-embedded as `FlateDecode` with the
  appropriate `ColorSpace`/`SMask` for RGB/A, grey and palette.
- No fonts, no text operators in v1.
- Deterministic output: no timestamps in the PDF, stable object order, so that
  two runs of the same input are byte-identical.

## 9. MinerU client contract

Base `https://mineru.net/api/v4`, header `Authorization: Bearer <token>`.

1. `POST /file-urls/batch` with `{"files":[{"name": …}], "model_version": …,
   "language": …, "enable_formula": true, "enable_table": true}`.
2. `PUT` each returned `file_urls[i]` with the file bytes and **no
   `Content-Type` header**. No submit call: the service scans and queues.
3. Poll `GET /extract-results/batch/{batch_id}` until every entry is `done` or
   `failed`. Backoff 3 s → 15 s, overall timeout 15 min (configurable).
4. On `done`, download `full_zip_url` immediately (no retention guarantee) and
   extract into the work directory.
5. Copy `![…](images/x)` targets to a sibling `assets/<out-stem>/` directory
   and rewrite the links. Remote `http(s)` image links are downloaded into the
   same directory, validated as `image/*`, and hashed by URL. Failures leave
   the original link intact. Localization is idempotent and creates one `.bak`
   beside the Markdown on the first rewrite.

Recorded error codes we surface verbatim: `A0202` (bad token), `A0211`
(expired token), `-60005` (file >200 MB), `-60006` (pages >200), `-60018`
(daily quota exhausted), `-60015`/`-60016` (server-side conversion failed).

**Language default is `latin`, not `ch`.** `ch_server` is documented as
"traditional Chinese + handwriting", but it does not list French; the sample
is French handwriting, so `latin` is the safer default. This is an empirical
question, not a settled one — see open item O-1.

## 10. Correction pass contract

- OpenAI-compatible `POST {LLM_BASE_URL}/chat/completions`, bearer
  `LLM_API_KEY`, model `LLM_MODEL`. No vendor hardcoded.
- One call per page: input = the page's PNG (base64) + that page's MinerU
  markdown. Output = corrected markdown for that page.
- System prompt requirements:
  1. Fix OCR misreads only; never invent content.
  2. Preserve the markdown structure the input already has.
  3. **Copy every `![…](…)` line verbatim, unchanged, in place.**
  4. Emit LaTeX for formulas.
- Post-validation (deterministic, not optional): count image references in the
  input vs output for the page. If output < input, re-insert the missing
  references at their original paragraph positions and warn. This guards the
  known regression where both figures were dropped.
- Whole-document pass: text only, no images; fixes heading levels and list
  continuity across page boundaries.
- Caching: each correction result is stored in
  `<workdir>/.correction-cache/{pages,heading}/<sha256>.json`. The key hashes
  the exact request inputs (page text, page image bytes, or heading-pass text)
  plus `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`, so a repeated run with
  unchanged inputs and service configuration does not call the model again.
  Cache writes are atomic; malformed entries are ignored.
- The correction pass is off unless `--llm` is passed;
  `--no-llm` is retained as an explicit way to skip it.

## 11. Configuration

| var                | used by         | required              |
| ------------------ | --------------- | --------------------- |
| `MINERU_API_TOKEN` / `MINERU_API_KEY` | MinerU client | yes for Markdown output |
| `LLM_BASE_URL`     | correction pass | only with `--llm` |
| `LLM_API_KEY`      | correction pass | only with `--llm` |
| `LLM_MODEL`        | correction pass | only with `--llm` |

Fallback: `.env` and `.env.local` in the working directory (both gitignored;
`.env.local` wins). For MinerU, `MINERU_API_KEY` is accepted as a legacy alias
when `MINERU_API_TOKEN` is unset. Missing credentials fail before any
rendering, with exit code 4.

## 11.1 Privacy

OLF files carry the last editor's account e-mail in `meta.last-modify-users`.
`tools/olf-strip-pii.py` blanks it (and redacts any e-mail pattern anywhere in
`content.json`) without touching any other archive entry. `olfconv` does not
alter metadata, but it **warns once** when `meta.last-modify-users` is non-empty,
naming the strip tool, because the natural next step for a user is to share the
derived PDF or upload the render to a third party.

## 12. Open items

- **O-1 — language pack for non-CJK handwriting.** `latin` vs `ch_server` for
  French handwritten notes. Decide empirically on the `devdocs/examples/coulomb/` fixture and
  record the result here.
- **O-2 — typed text in Markdown.** If real OLFs contain `text` elements, they
  can produce perfect Markdown without OCR. Not in v1; revisit when a real
  file contains typed text.
- **O-3 — arrowheads.** Diagrams are full of hand-drawn arrows; we currently
  reproduce them as plain strokes, which is faithful for rendering but means
  MinerU sees lines, not arrows. Acceptable for v1; revisit if figure quality
  suffers.

## 13. Acceptance

Automated (no network):

1. `devdocs/examples/coulomb/26_09_22_coulomb.olf` → PDF: opens, 7 pages, each 841.89 × 473.39
   pt, non-trivial content stream length, byte-identical across two runs.
2. The same OLF → Markdown output with a stubbed MinerU transport writes the
   zip to disk; extraction and `assets/<stem>/` link rewriting are asserted on
   a fixture zip.
3. Figure-reference validator: a stubbed LLM that drops an image must cause the
   reference to be re-inserted and a warning emitted.
4. Contrast: `#FFE600` on white is raised to ≥4.5:1; `#000000` on white is
   unchanged; a page already on white has no colours touched.

Manual: visual comparison of the faithful PDF against
`devdocs/examples/coulomb/Screenshot 2026-11-15 at 15.17.11.png` and the `devdocs/examples/coulomb/*.jpg`
screenshots; Markdown quality on the real API.

## 14. Milestones

1. `olf` + `geom` + `render` + `pdf` → working faithful PDF. (Largest slice,
   no network, fully testable.)
2. `--mode light` + contrast rules → light PDF; visual check.
3. `raster` + `mineru` + `assets` → `--format md` end to end.
4. `correct` → optional `--llm` Markdown pipeline.
