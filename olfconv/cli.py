"""Command-line entry point: parse arguments, orchestrate, set exit codes."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import __version__
from .olf import Document
from .pdf import mm_to_pt, write_pdf
from .render import FAITHFUL, render_page
from . import status as status_mod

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
    p.add_argument("--dpi", type=int, default=300, help="raster DPI for the md path")
    p.add_argument("--lang", default="latin", help="MinerU language pack")
    p.add_argument("--llm", choices=["on", "off"], default="on",
                   help="run the correction + heading passes (requires an LLM service)")
    p.add_argument("--overwrite", choices=["y", "n", "A"], default=None,
                   help="reconvert existing outputs (default: interactive prompt)")
    p.add_argument("--keep-cache", action="store_true",
                   help="keep per-file work directories (default: deleted after each file)")
    p.add_argument("--workdir", type=Path,
                   help="conversion intermediate root (default: <input dir>/conv)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("--version", action="version", version=f"olfconv {__version__}")
    return p


def _log(args, msg):
    if not args.quiet:
        print(msg, file=sys.stderr)


def convert_to_pdf(doc, out, args):
    """Render every page to a DisplayList and write one PDF atomically.

    The PDF path always uses the faithful profile (v2 §4 removed ``--mode``).
    """
    width_pt = mm_to_pt(PAGE_WIDTH_MM)
    pages = []
    skipped = {}
    color_cache = {}    # one source colour -> one adjusted colour, whole run
    for page in doc.pages:
        # Element coordinates live in the page's own canvas space, which can be
        # larger than the document root (e.g. 3840x2160 pages under a 1920x1080
        # root). Scale by the page's canvas width so nothing is clipped.
        scale = width_pt / page.canvas_width
        dl = render_page(page, profile=FAITHFUL, scale=scale, doc=doc,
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


def _conv_root(input_path, args, batch=False):
    """Per-directory conversion intermediate root (spec v2 §1).

    ``--workdir DIR`` replaces the auto-derived ``<input dir>/conv``; the root
    is shared by every file converted from one input directory.
    """
    if args.workdir is not None:
        return Path(args.workdir)
    base = input_path.parent if batch else Path(args.input).parent
    return base / "conv"


def _artifact_path(input_path, args, batch):
    """The expected output of the selected format, per the §2 precedence."""
    if args.format in ("pdf",):
        return _output_path(input_path, args, batch, ".pdf")
    return _output_path(input_path, args, batch, ".md")


def _missing_credentials_hint(exc):
    """Return the ``--llm off`` hint when the missing vars include an LLM one."""
    names = str(exc).replace(",", "").split()
    if any("LLM_" in name for name in names):
        return ("\n       (needed by the LLM correction pass; pass --llm off "
                "to convert without it)")
    return ""


def _run_one(args, input_path, batch=False, root=None, sticky=None,
             interactive=True, ask=None):
    """Convert one input. Returns ``(exit_code, sticky, converted)``.

    ``sticky`` carries an interactive A/N answer to the remaining files;
    ``converted`` says whether a conversion ran, so the caller can record the
    status line and (unless ``--keep-cache``) nuke the work dir.
    """
    if args.format == "assets":
        try:
            from .assets import localize_directory, localize_file
            if input_path.is_dir():
                reports = localize_directory(
                    input_path, verbose=args.verbose, log=lambda m: _log(args, m),
                )
                if not reports:
                    print(f"error: no Markdown files found in directory: {input_path}", file=sys.stderr)
                    return EXIT_BAD_INPUT, sticky, False
            else:
                reports = [localize_file(
                    input_path, verbose=args.verbose, log=lambda m: _log(args, m),
                )]
        except Exception as exc:
            print(f"error: {input_path}: asset localization failed: {exc}", file=sys.stderr)
            return EXIT_RENDER, sticky, False
        return (EXIT_OK if not any(r.failed for r in reports) else EXIT_MINERU), sticky, False

    root = root if root is not None else _conv_root(input_path, args, batch)
    converted = False

    if args.format in ("pdf", "both"):
        out = _output_path(input_path, args, batch, ".pdf")
        try:
            with Document.load(input_path) as doc:
                convert_to_pdf(doc, out, args)
        except ValueError as exc:
            print(f"error: {input_path}: {exc}", file=sys.stderr)
            return EXIT_BAD_INPUT, sticky, False
        except Exception as exc:
            print(f"error: {input_path}: render failed: {exc}", file=sys.stderr)
            return EXIT_RENDER, sticky, False
        _log(args, f"wrote {out}")
        converted = True

    if args.format in ("md", "both"):
        md_out = _output_path(input_path, args, batch, ".md")
        try:
            from . import mdpath
        except ImportError as exc:
            print(f"error: markdown path unavailable: {exc}", file=sys.stderr)
            return EXIT_RENDER, sticky, False
        # v2 §4: the LLM pass requires credentials; fail before rendering, with
        # the --llm off escape hatch named in the message.
        if args.llm == "on":
            try:
                from .config import require
                require(["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"])
            except KeyError as exc:
                print(f"error: {input_path}: missing credentials: {exc}"
                      f"{_missing_credentials_hint(exc)}", file=sys.stderr)
                return EXIT_NO_CREDENTIALS, sticky, False
        try:
            mdpath.convert(
                input_path, md_out, dpi=args.dpi, lang=args.lang,
                use_llm=(args.llm == "on"), workdir=root / input_path.stem,
                backup_dir=root,
                log=lambda m: _log(args, m),
            )
        except KeyError as exc:
            print(f"error: {input_path}: missing credentials: {exc}"
                  f"{_missing_credentials_hint(exc)}", file=sys.stderr)
            return EXIT_NO_CREDENTIALS, sticky, False
        except ImportError as exc:
            print(f"error: {input_path}: markdown dependencies unavailable: {exc}", file=sys.stderr)
            return EXIT_RENDER, sticky, False
        except Exception as exc:
            print(f"error: {input_path}: markdown path failed: {exc}", file=sys.stderr)
            return EXIT_MINERU, sticky, False
        _log(args, f"wrote {md_out}")
        converted = True

    # Cache nuke (spec v2 §5): the per-file work dir never survives the run
    # unless --keep-cache. status.txt and *.md.bak live at the root, not in it.
    if converted and not args.keep_cache:
        shutil.rmtree(root / input_path.stem, ignore_errors=True)
    return EXIT_OK, sticky, converted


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

    if args.format == "assets":
        status = EXIT_OK
        for input_path in inputs:
            code, _, _ = _run_one(args, input_path, batch=batch)
            status = max(status, code)
        return status

    interactive = sys.stdin.isatty()
    if not interactive:
        # A non-TTY run cannot ask; every prompt resolves to answer N (skip,
        # or adopt when the trigger is an unknown-md stem).
        ask = lambda stem, unknown: "N"
    else:
        ask = status_mod._default_ask
    root = _conv_root(inputs[0], args, batch)
    status_path = root / "status.txt"
    entries = status_mod.load(status_path)

    status = EXIT_OK
    sticky = None
    for input_path in inputs:
        stem = input_path.stem
        # Courtesy PII strip applies to OLF inputs, before hashing (v2 §4):
        # the recorded hash is the hash of the stripped working file.
        if args.format != "assets":
            try:
                from .pii import strip_in_place
                report = strip_in_place(input_path)
                if report["fields"] or report["emails"]:
                    _log(args, f"privacy: stripped {report['fields']} identity field(s) "
                         f"and {report['emails']} e-mail address(es) from {input_path} (in place)")
            except Exception as exc:
                print(f"error: PII strip failed for {input_path}: {exc}", file=sys.stderr)
                status = max(status, EXIT_BAD_INPUT)
                continue

        current_hash = status_mod.sha256_file(input_path)
        artifact = _artifact_path(input_path, args, batch)
        action, sticky, notice = status_mod.decide(
            stem, artifact.exists(), entries.get(stem), current_hash,
            overwrite=args.overwrite, interactive=interactive, sticky=sticky,
            ask=ask,
        )
        if notice:
            _log(args, f"skipping {stem}: {notice}")

        if action == "skip":
            continue
        if action == "adopt":
            root.mkdir(parents=True, exist_ok=True)
            status_mod.record(status_path, stem, current_hash)
            entries[stem] = current_hash
            _log(args, f"adopting {stem}: existing output recorded in status.txt")
            continue

        root.mkdir(parents=True, exist_ok=True)
        code, sticky, converted = _run_one(args, input_path, batch=batch,
                                           root=root, sticky=sticky,
                                           interactive=interactive, ask=ask)
        status = max(status, code)
        if converted:
            status_mod.record(status_path, stem, current_hash)
            entries[stem] = current_hash
    return status
