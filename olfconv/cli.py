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
    p = argparse.ArgumentParser(
        prog="olfconv",
        description="Convert myViewBoard OLF files and localize Markdown images.",
    )
    p.add_argument("input", type=Path, help=".olf file/directory, or Markdown for --format assets")
    p.add_argument("-o", "--out", type=Path, help="output path (default: derived from input)")
    p.add_argument("--format", choices=["pdf", "md", "both", "assets"], default="md",
                   help="convert to Markdown/PDF, or localize images in existing Markdown")
    p.add_argument("--mode", choices=[FAITHFUL, LIGHT], default=FAITHFUL,
                   help="render profile for the PDF path")
    p.add_argument("--dpi", type=int, default=300, help="raster DPI for the md path")
    p.add_argument("--lang", default="latin", help="MinerU language pack")
    p.add_argument("--model", choices=["pipeline", "vlm"], default="vlm")
    p.add_argument("--llm", dest="use_llm", action="store_true",
                   help="run the optional correction pass (requires an LLM service)")
    p.add_argument("--no-llm", dest="use_llm", action="store_false",
                   help="skip the correction pass (default)")
    p.set_defaults(use_llm=False)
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

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    write_pdf(pages, tmp)
    tmp.replace(out)

    if skipped:
        total = sum(skipped.values())
        detail = ", ".join(f"{k}×{v}" for k, v in sorted(skipped.items()))
        _log(args, f"note: skipped {total} unsupported element(s): {detail}")
    return pages


def _collect_inputs(path, formats=("pdf", "md", "both")):
    """Return input files or one directory for the selected operation."""
    path = Path(path).expanduser()
    assets_mode = formats == ("assets",)
    suffixes = {".md", ".markdown"} if assets_mode else {".olf"}
    label = "Markdown" if assets_mode else "OLF"
    if path.is_file():
        if path.suffix.lower() not in suffixes:
            raise ValueError(f"input is not an {label} file: {path}")
        return [path], False
    if path.is_dir():
        if assets_mode:
            return [path], False
        files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in suffixes)
        if not files:
            raise ValueError(f"no {label} files found in directory: {path}")
        return files, True
    raise FileNotFoundError(path)


def _output_path(input_path, args, batch, suffix):
    if not batch and args.out:
        if args.out.exists() and args.out.is_dir():
            return args.out / f"{input_path.stem}{suffix}"
        if args.format == "both" and args.out.suffix.lower() in {".pdf", ".md"}:
            return args.out.with_suffix(suffix)
        return args.out
    root = args.out if batch and args.out else input_path.parent
    return Path(root) / f"{input_path.stem}{suffix}"


def _workdir_for(input_path, args, batch, out_md):
    if args.workdir is None:
        return None
    root = Path(args.workdir)
    return root / input_path.stem if batch else root


def _run_one(args, input_path, batch=False):
    if args.format == "assets":
        try:
            from .assets import localize_directory, localize_file
            if input_path.is_dir():
                reports = localize_directory(
                    input_path, verbose=args.verbose, log=lambda m: _log(args, m),
                )
                if not reports:
                    print(f"error: no Markdown files found in directory: {input_path}", file=sys.stderr)
                    return EXIT_BAD_INPUT
            else:
                reports = [localize_file(
                    input_path, verbose=args.verbose, log=lambda m: _log(args, m),
                )]
        except Exception as exc:
            print(f"error: {input_path}: asset localization failed: {exc}", file=sys.stderr)
            return EXIT_RENDER
        return EXIT_OK if not any(r.failed for r in reports) else EXIT_MINERU

    if args.format in ("pdf", "both"):
        out = _output_path(input_path, args, batch, ".pdf")
        try:
            with Document.load(input_path) as doc:
                convert_to_pdf(doc, out, args)
        except ValueError as exc:
            print(f"error: {input_path}: {exc}", file=sys.stderr)
            return EXIT_BAD_INPUT
        except Exception as exc:
            print(f"error: {input_path}: render failed: {exc}", file=sys.stderr)
            return EXIT_RENDER
        _log(args, f"wrote {out}")

    if args.format in ("md", "both"):
        try:
            from . import mdpath
        except ImportError as exc:
            print(f"error: markdown path unavailable: {exc}", file=sys.stderr)
            return EXIT_RENDER
        md_out = _output_path(input_path, args, batch, ".md")
        try:
            mdpath.convert(
                input_path, md_out, dpi=args.dpi, lang=args.lang, model=args.model,
                use_llm=args.use_llm, heading_pass=args.heading_pass,
                keep_workdir=args.keep_workdir,
                workdir=_workdir_for(input_path, args, batch, md_out),
                log=lambda m: _log(args, m),
            )
        except KeyError as exc:
            print(f"error: {input_path}: missing credentials: {exc}", file=sys.stderr)
            return EXIT_NO_CREDENTIALS
        except ImportError as exc:
            print(f"error: {input_path}: markdown dependencies unavailable: {exc}", file=sys.stderr)
            return EXIT_RENDER
        except Exception as exc:
            print(f"error: {input_path}: markdown path failed: {exc}", file=sys.stderr)
            return EXIT_MINERU
        _log(args, f"wrote {md_out}")
    return EXIT_OK


def main(argv=None):
    args = build_parser().parse_args(argv)

    try:
        inputs, batch = _collect_inputs(args.input, (args.format,))
    except FileNotFoundError as exc:
        print(f"error: no such file: {exc.args[0]}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT

    if batch and args.out and args.out.suffix.lower() in {".pdf", ".md"}:
        print("error: -o/--out must be a directory when input is a directory", file=sys.stderr)
        return EXIT_BAD_INPUT

    status = EXIT_OK
    for input_path in inputs:
        # Courtesy PII strip applies to OLF inputs, never to Markdown localization.
        if not args.no_pii_strip and args.format != "assets":
            try:
                from .pii import strip_in_place
                report = strip_in_place(input_path)
                if report["fields"] or report["emails"]:
                    _log(args, f"privacy: stripped {report['fields']} identity field(s) "
                         f"and {report['emails']} e-mail address(es) from {input_path} (in place)")
                else:
                    _log(args, f"privacy: no identity metadata found in {input_path}")
            except Exception as exc:
                print(f"error: PII strip failed for {input_path}: {exc}", file=sys.stderr)
                status = max(status, EXIT_BAD_INPUT)
                continue

        result = _run_one(args, input_path, batch=batch)
        status = max(status, result)
    return status
