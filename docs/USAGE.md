# Usage — olfconv

`olfconv` converts myViewBoard **OLF** whiteboard files into:

1. **PDF** — faithful, vector, fully offline.
2. **Markdown** — via the MinerU cloud API (lossy, best-effort); the default output format. An optional LLM correction pass is available and enabled by `--llm`.
3. **Assets** — localize image links in existing Markdown into `assets/<stem>/`, with or without running MinerU.

## Installation

Requires Python ≥ 3.10. The core is stdlib-only.

```sh
# from the repository root
pip install -e .
```

The Markdown path needs Pillow to rasterize pages; MinerU credentials are
required for parsing. LLM access is only needed when `--llm` is enabled.

## Basic usage

```sh
olfconv notes.olf                 # -> notes.md + assets (MinerU; PDF needs --format pdf)
python -m olfconv notes.olf       # equivalent
olfconv lessons/                  # one output per .olf file in the directory
```

## Options

| Option | Values | Default | Applies to |
| --- | --- | --- | --- |
| `-o, --out PATH` | output file, or output directory for batch input | derived from input name | pdf/md/both |
| `--format` | `pdf`, `md`, `both`, `assets` | `md` | — |
| `--mode` | `faithful`, `light` | `faithful` | pdf |
| `--dpi N` | integer | `300` | md |
| `--lang CODE` | MinerU language pack | `latin` | md |
| `--model` | `pipeline`, `vlm` | `vlm` | md |
| `--llm` | flag | off; enables correction | md |
| `--no-llm` | flag | explicit off | md |
| `--heading-pass` | flag | off | md; requires `--llm` |
| `--no-pii-strip` | flag | off | pdf/md/both |
| `--keep-workdir` | flag | off | md |
| `--workdir DIR` | directory | sibling `.work` | md |
| `-v / -q` | flags | normal logging | — |

With a directory input, files are processed non-recursively in sorted order. By default outputs are written beside each source; pass `-o OUT_DIR` to collect them in one directory. In `assets` mode, the directory itself is processed and only its direct `.md`/`.markdown` children are localized.

### Profiles

- **faithful** — keeps every supported element (ink, shapes, images, background) with source colors. Use for archival/reading copies.
- **light** — skips decorative elements and adjusts colors for legibility (contrast-based recoloring for dark backgrounds). Use for printouts and handouts.

### Markdown path notes

- Requires MinerU cloud credentials; exit code `4` names the missing variable. Set either `MINERU_API_TOKEN` or `MINERU_API_KEY` in the environment, `.env`, or `.env.local` (`.env.local` wins).
- MinerU output is used as-is unless `--llm` is passed; that enables the per-page correction pass. `--heading-pass` additionally runs a whole-document heading/continuity check. Correction and heading results are cached in the workdir and reused when the page text/image, heading text, LLM endpoint/key/model, and OLF render are unchanged.
- Intermediate files land in `--workdir` (default: a sibling `.work` directory). `--keep-workdir` is accepted for compatibility.
- Output is `input.md` plus `assets/input/` containing figure crops. Local MinerU images are copied there; remote image URLs are downloaded, validated, hashed by URL, and rewritten in place. Re-running is idempotent.
- `--format assets` applies the same localization step to existing Markdown without calling MinerU. It creates one `.bak` on the first rewrite and leaves failed URLs unchanged.

## Privacy behavior

**PII stripping is ON by default** and runs on the input file itself, before
any conversion — it removes editor identity fields and e-mail addresses from
the OLF **in place**, irreversibly. Pass `--no-pii-strip` to disable it.

To inspect an archive without modifying it, use the scan tool:

```sh
python tools/olf-scan-pii.py file.olf [--show-values]   # exit 1 = findings
```

`tools/olf-strip-pii.py` performs the same strip as the CLI, standalone.
Patterns are heuristics; embedded image pixels and handwriting are not
inspected — review images manually.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | success |
| 2 | bad input file / missing file / empty input directory |
| 3 | PDF render failure, markdown dependencies missing, or asset failure |
| 4 | missing credentials (markdown path) |
| 5 | MinerU API failure or unresolved image links in assets mode |
| 6 | LLM correction pass failure |

The tool never leaves a partial artifact: outputs are written to a temp file
and renamed on success.

## Examples

```sh
olfconv lesson.olf                          # lesson.md + assets
olfconv lesson.olf --format pdf             # lesson.pdf, faithful
olfconv lesson.olf --mode light             # print-friendly colors
olfconv lesson.olf --format both            # PDF + Markdown
olfconv lesson.olf --format md              # MinerU output, no correction
olfconv lessons/ --format md -o markdown/   # batch directory conversion
olfconv markdown/ --format assets           # localize existing Markdown images
olfconv lesson.olf -q -o /tmp/lesson.pdf
```

## References

- `docs/SPEC.md` — full specification
- `docs/olf-format.md` — OLF container format notes
- `GLOSSARY.md` — vocabulary
- `devdocs/` — reverse-engineering research material
