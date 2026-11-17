# Glossary

The vocabulary this project uses. Terms only — no implementation detail.

## Source artifacts

**OLF**
The file a myViewBoard whiteboard produces: a ZIP holding a `content.json`
document model, embedded images and page thumbnails. Read-only input to this
tool.

**Canvas**
The coordinate space a page's content is authored in. Every page of one document
shares the same canvas size. Element coordinates are expressed in canvas units,
which are not points, millimetres or pixels of any particular screen.

**Page**
One whiteboard screen: a background plus an ordered list of elements. A document
is a sequence of pages.

**Element**
One object on a page — a freehand stroke, a line, a polygon, an ellipse, a
sphere, an image, and so on. Each element carries its own transform.

**Kind**
Which of the element families an element belongs to. Not all kinds are handled;
see *tier*.

**Tier**
How much support a given element kind has. Tier 1 kinds are fully rendered,
Tier 2 kinds are rendered when a real file requires them, Tier 3 kinds are
deliberately unrendered. Tier 3 content produces a *warning*, never a silent
omission.

**Ink**
Any painted mark: stroke colour, line colour, shape outline. Distinct from
*canvas*.

**Background image**
An image used as a page's background, as opposed to an *image element* placed on
top of the page.

## Rendering

**Faithful render**
A rendering that reproduces the document exactly as authored: original canvas
colour, original ink colours, original geometry. What the PDF path produces.

**Light render**
A rendering adapted for scanning by an external OCR service: the canvas is made
light and any ink that would be unreadable against it is darkened. Hue is
preserved; only lightness changes. What the Markdown path feeds to MinerU.

**Contrast ratio**
The WCAG measure of luminance difference between ink and canvas. The light
render's threshold for darkening an ink is a contrast ratio, not a hand-picked
colour list.

**Display list**
The renderer's output before it becomes a file: an ordered set of drawing
primitives in a device-independent coordinate space, plus the canvas colour.
Both the PDF writer and the rasteriser consume a display list, so a rendering
bug is reproduceable without producing a file.

**Figure**
A drawing that means something as a picture — a diagram, a sketch, a plotted
graph. Distinct from *ink that forms lettering*: the format does not mark the
difference, so a figure is only recognised as one by a reader (human or model).

## Transcription

**MinerU**
The external service that turns page images into Markdown. *MinerU API* means
its hosted interface; this project never runs MinerU locally.

**Transcription**
MinerU's Markdown for one page. Lossy by nature: it is a reading of a picture,
not a recovery of data. Never a source of truth.

**Correction pass**
Our own model-driven rewrite of a transcription, given the page image and the
transcription together. Fixes misreads; must not invent content and must not
drop figures.

**Figure reference**
A Markdown image link in a transcription. Preserved through the correction pass,
and validated afterwards, because a model rewriting prose will otherwise delete
them.

**Lossy output**
Markdown produced by this tool. The PDF is the faithful artifact; the Markdown
is a best-effort reading and is documented as such.

## Credentials and configuration

**Provider-agnostic model client**
The correction pass talks to any OpenAI-compatible chat endpoint. No vendor,
model family or host is chosen by this project; all three are configuration.

**Local inference**
Running a model on the machine using this tool. Explicitly out of scope: this
project only ever calls remote endpoints.