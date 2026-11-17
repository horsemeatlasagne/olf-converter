#!/usr/bin/env python3
"""Strip personally identifying information from an OLF file.

Thin CLI over :mod:`olfconv.pii` (the single implementation). See that module
for what is and is not removed.

Usage:
    python tools/olf-strip-pii.py FILE.olf              # FILE.anonymised.olf
    python tools/olf-strip-pii.py FILE.olf -o OUT.olf
    python tools/olf-strip-pii.py FILE.olf --in-place
    python tools/olf-strip-pii.py FILE.olf --report     # report only, no write

Exit codes: 0 ok, 2 bad input, 3 nothing changed (with --strict), 4 write error.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

# Allow running straight from a checkout: put the repo root on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from olfconv.pii import EMAIL_FIELDS, scrub_content_json, strip_olf  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Strip identity metadata and e-mail addresses from an OLF file."
    )
    ap.add_argument("input", type=Path, help="OLF file to clean")
    ap.add_argument("-o", "--output", type=Path,
                    help="output path (default: <input>.anonymised.olf)")
    ap.add_argument("--in-place", action="store_true",
                    help="replace the input file atomically instead of writing a copy")
    ap.add_argument("--report", action="store_true",
                    help="report what would be removed, write nothing")
    ap.add_argument("--drop-thumbnails", action="store_true",
                    help="also drop thumbnails/ (page previews, not identity metadata)")
    ap.add_argument("--strict", action="store_true",
                    help="exit 3 if nothing identifiable was found")
    args = ap.parse_args(argv)

    src: Path = args.input
    if not src.is_file():
        print(f"error: not a file: {src}", file=sys.stderr)
        return 2
    if not zipfile.is_zipfile(src):
        print(f"error: not a zip archive: {src}", file=sys.stderr)
        return 2

    if args.report:
        with zipfile.ZipFile(src) as z:
            if "content.json" not in z.namelist():
                print(f"error: no content.json in {src}", file=sys.stderr)
                return 2
            _, counts = scrub_content_json(z.read("content.json"), EMAIL_FIELDS)
        print(f"{src}: email field(s) blanked: {counts['fields']}, "
              f"e-mail addresses redacted: {counts['emails']}")
        return 0 if (counts["fields"] or counts["emails"]) else (3 if args.strict else 0)

    dst = src if args.in_place else (args.output or src.with_suffix(".anonymised.olf"))

    fd, tmp_name = tempfile.mkstemp(suffix=".olf", prefix=".strip-",
                                    dir=str(dst.parent or Path(".")))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        report = strip_olf(src, tmp_path, EMAIL_FIELDS, args.drop_thumbnails)
        os.replace(tmp_path, dst)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    print(
        f"{src} -> {dst}\n"
        f"  email fields blanked: {report['fields']}\n"
        f"  e-mail addresses redacted: {report['emails']}\n"
        f"  entries written: {report['entries']}"
        + (f"\n  thumbnails dropped: {len(report['dropped'])}" if report["dropped"] else "")
    )
    if args.strict and not (report["fields"] or report["emails"]):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
