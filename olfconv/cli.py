"""Command-line entry point: parse arguments, orchestrate, set exit codes."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .olf import Document
from .pdf import mm_to_pt, write_pdf
from .render import FAITHFUL, LIGHT, render_page

EXIT_OK = 0
EXIT_BAD_INPUT = 2
EXIT_RENDER = 3
EXIT_NO_CREDENTIALS = 4
EXIT_MINERU = 5
EXIT_LLM = 6

# A4 landscape width; 16:9 height keeps the canvas aspect with no margins.
PAGE_WIDTH_MM = 297.0
PAGE_HEIGHT_MM = 167.0


def build_parser():
    p = argparse.ArgumentParser(prog="olfconv", description="Convert myViewBoard OLF files.")
    p.add_argument("input", type=Path, help="input .olf file")
    p.add_argument("-o", "--out", type=Path, help="output path (default: derived from input)")
    p.add_argument("--format", choices=["pdf", "md", "both"], default="pdf")
    p.add_argument("--mode", choices=[FAITHFUL, LIGHT], default=FAITHFUL,
                   help="render profile for the PDF path")
    p.add_argument("--dpi", type=int, default=300, help="raster DPI for the md path")
    p.add_argument("--lang", default="latin", help="MinerU language pack")
    p.add_argument("--model", choices=["pipeline", "vlm"], default="vlm")
    p.add_argument("--no-llm", action="store_true", help="skip the correction pass")
    p.add_argument("--heading-pass", action="store_true",
                   help="also run the whole-document heading/continuity pass (off by default)")
    p.add_argument("--no-pii-strip", action="store_true",
                   help="disable the default courtesy PII strip of the working copy")
    p.add_argument("--keep-workdir", action="store_true")
    p.add_argument("--workdir", type=Path, help="directory for intermediate files")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("--version", action="version", version=f"olfconv {__version__}")
    return p


def _log(args, msg):
    if not args.quiet:
        print(msg, file=sys.stderr)


def convert_to_pdf(doc, out, args):
    """Render every page to a DisplayList and write one PDF atomically."""
    width_pt = mm_to_pt(PAGE_WIDTH_MM)
    pages = []
    skipped = {}
    color_cache = {}    # one source colour -> one adjusted colour, whole run
    for page in doc.pages:
        # Element coordinates live in the page's own canvas space, which can be
        # larger than the document root (e.g. 3840x2160 pages under a 1920x1080
        # root). Scale by the page's canvas width so nothing is clipped.
        scale = width_pt / page.canvas_width
        dl = render_page(page, profile=args.mode, scale=scale, doc=doc,
                         color_cache=color_cache)
        for w in dl.warnings:
            _log(args, f"warning: {w}")
            kind = w.split("kind '")[-1].split("'")[0]
            skipped[kind] = skipped.get(kind, 0) + 1
        pages.append(dl)

    tmp = out.with_suffix(out.suffix + ".tmp")
    write_pdf(pages, tmp)
    tmp.replace(out)

    if skipped:
        total = sum(skipped.values())
        detail = ", ".join(f"{k}×{v}" for k, v in sorted(skipped.items()))
        _log(args, f"note: skipped {total} unsupported element(s): {detail}")
    return pages


def main(argv=None):
    args = build_parser().parse_args(argv)

    if not args.input.exists():
        print(f"error: no such file: {args.input}", file=sys.stderr)
        return EXIT_BAD_INPUT

    # Courtesy PII strip (on by default), applied to the input file itself
    # before anything else runs. Irreversible by design: the point is that the
    # OLF you keep on disk no longer carries editor identity.
    work_input = args.input
    if not args.no_pii_strip:
        try:
            from .pii import strip_in_place
            report = strip_in_place(args.input)
            if report["fields"] or report["emails"]:
                _log(args, f"privacy: stripped {report['fields']} identity field(s) "
                           f"and {report['emails']} e-mail address(es) from {args.input} (in place)")
            else:
                _log(args, "privacy: no identity metadata found")
        except Exception as exc:
            print(f"error: PII strip failed: {exc}", file=sys.stderr)
            return EXIT_BAD_INPUT

    return _run(args, work_input)


def _run(args, input_path):
    if args.format in ("pdf", "both"):
        out = args.out if (args.out and args.format == "pdf") else input_path.with_suffix(".pdf")
        if args.format == "both" and args.out and args.out.suffix == ".md":
            out = input_path.with_suffix(".pdf")
        try:
            with Document.load(input_path) as doc:
                convert_to_pdf(doc, out, args)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_BAD_INPUT
        except Exception as exc:
            print(f"error: render failed: {exc}", file=sys.stderr)
            return EXIT_RENDER
        _log(args, f"wrote {out}")

    if args.format in ("md", "both"):
        try:
            from . import mdpath
        except ImportError as exc:
            print(f"error: markdown path unavailable: {exc}", file=sys.stderr)
            return EXIT_RENDER
        md_out = args.out if (args.out and args.out.suffix == ".md") else input_path.with_suffix(".md")
        try:
            mdpath.convert(
                input_path, md_out, dpi=args.dpi, lang=args.lang, model=args.model,
                use_llm=not args.no_llm, heading_pass=args.heading_pass,
                keep_workdir=args.keep_workdir,
                workdir=args.workdir, log=lambda m: _log(args, m),
            )
        except KeyError as exc:
            print(f"error: missing credentials: {exc}", file=sys.stderr)
            return EXIT_NO_CREDENTIALS
        except Exception as exc:
            print(f"error: markdown path failed: {exc}", file=sys.stderr)
            return EXIT_MINERU

    return EXIT_OK
