#!/usr/bin/env python3
"""Scan OLF archives for potential personal information without modifying them.

Usage: python tools/olf-scan-pii.py FILE.olf [FILE.olf ...] [--show-values]
Exit status: 0 no findings or errors, 1 findings, 2 scan error.

Pattern matches are heuristics, not proof of identity. Image pixels, handwriting,
non-text binary files and information outside the archive are not inspected.
Install Pillow to inspect embedded image metadata. Review images manually.
"""
from __future__ import annotations

import argparse
import io
import ipaddress
import json
import re
import sys
import zipfile
from pathlib import Path

PATTERNS = {
    "email": re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])"),
    "phone": re.compile(r"(?<!\w)\+\d{1,3}[ .()-]*\d(?:[ .()-]*\d){6,13}(?!\w)"),
    "IPv4 address": re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"),
    "IBAN candidate": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}\b"),
    "US SSN candidate": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
}
# Fields whose values can identify people even when they do not match a pattern.
IDENTITY_KEYS = frozenset({
    "last-modify-users", "author", "artist", "creator", "owner", "username",
    "user-name", "user_name", "email", "e-mail", "email-address", "fullname",
    "full-name", "first-name", "last-name", "phone", "telephone", "gpsinfo",
    "gpslatitude", "gpslongitude", "copyright", "hostcomputer", "bodyserialnumber",
    "cameraserialnumber", "lensserialnumber", "imageuniqueid",
})
# OLF geometry is numeric and often resembles phone numbers or IP addresses.
GEOMETRY_KEYS = frozenset({"points", "matrix", "boundary", "viewbox"})
MAX_ENTRY = 50 * 1024 * 1024
MAX_TOTAL = 200 * 1024 * 1024


def scan_text(value, location, findings):
    for kind, pattern in PATTERNS.items():
        for match in pattern.finditer(value):
            text = match.group()
            if kind == "IPv4 address":
                try:
                    ipaddress.IPv4Address(text)
                except ValueError:
                    continue
            findings.append((location, kind, text))


def scan_json(node, location, findings, key=None):
    if isinstance(node, dict):
        for name, value in node.items():
            path = f"{location}[{json.dumps(str(name), ensure_ascii=False)}]"
            scan_text(str(name), path + " (key)", findings)
            scan_json(value, path, findings, str(name))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            scan_json(value, f"{location}[{index}]", findings)
    elif isinstance(node, str):
        if key and key.lower() in IDENTITY_KEYS and node.strip():
            findings.append((location, "identity field", node))
        if not key or key.lower() not in GEOMETRY_KEYS:
            scan_text(node, location, findings)
    elif key and key.lower() in IDENTITY_KEYS and node not in (None, False, 0):
        findings.append((location, "identity field", str(node)))


def scan_image(data, location, findings, warnings):
    try:
        from PIL import ExifTags, Image
    except ImportError:
        warnings.add("Image metadata not scanned: install Pillow (pip install Pillow).")
        return
    try:
        with Image.open(io.BytesIO(data)) as image:
            for name, value in image.info.items():
                if isinstance(value, str):
                    scan_json(value, f"{location}:info.{name}", findings, name)
            exif = image.getexif()
            for tag, value in exif.items():
                name = ExifTags.TAGS.get(tag, str(tag))
                path = f"{location}:EXIF.{name}"
                if name == "GPSInfo":
                    findings.append((path, "GPS metadata", "present"))
                elif name.lower() in IDENTITY_KEYS and value:
                    findings.append((path, "identity metadata", str(value)))
                elif isinstance(value, str):
                    scan_text(value, path, findings)
            # EXIF sub-IFDs may contain camera serial numbers and owner names.
            for tag in (34665, 40965):
                try:
                    sub = exif.get_ifd(tag)
                except (KeyError, TypeError, ValueError, OSError):
                    continue
                for subtag, value in sub.items():
                    name = ExifTags.TAGS.get(subtag, str(subtag))
                    path = f"{location}:EXIF.{name}"
                    if name.lower() in IDENTITY_KEYS and value:
                        findings.append((path, "identity metadata", str(value)))
                    elif isinstance(value, str):
                        scan_text(value, path, findings)
    except Exception as exc:
        warnings.add(f"Could not inspect image metadata in {location}: {exc}")


def scan_archive(path):
    findings, warnings = [], set()
    with zipfile.ZipFile(path) as archive:
        if archive.comment:
            scan_text(archive.comment.decode("utf-8", "replace"), "ZIP comment", findings)
        total = 0
        for info in archive.infolist():
            name = info.filename
            scan_text(name, "archive entry name", findings)
            if info.comment:
                scan_text(info.comment.decode("utf-8", "replace"), f"{name}:ZIP comment", findings)
            if info.extra:
                warnings.add(f"ZIP extra metadata not decoded: {name}")
            if info.is_dir():
                continue
            total += info.file_size
            if info.file_size > MAX_ENTRY or total > MAX_TOTAL:
                warnings.add(f"Skipped entry exceeding scan size limits: {name}")
                continue
            data = archive.read(info)
            suffix = Path(name).suffix.lower()
            if suffix == ".json":
                try:
                    scan_json(json.loads(data), name, findings)
                except (ValueError, UnicodeError) as exc:
                    warnings.add(f"Invalid JSON in {name}: {exc}")
            elif suffix in {".txt", ".md", ".csv", ".xml", ".html", ".htm", ".svg", ".xmp"}:
                text = data.decode("utf-8", "replace")
                scan_text(text, name, findings)
                warnings.add(f"Free-form text may contain unrecognized PII: {name}")
            elif suffix in {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".gif", ".bmp"}:
                scan_image(data, name, findings, warnings)
                warnings.add("Image pixels, handwritten content and thumbnails are not scanned; review them manually.")
            else:
                warnings.add(f"Unsupported entry not scanned: {name}")
        if not any(i.filename == "content.json" for i in archive.infolist()):
            warnings.add("Missing content.json; this may not be a valid OLF archive.")
    return findings, sorted(warnings)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path, help="OLF archives to inspect")
    parser.add_argument("--show-values", action="store_true", help="print potentially sensitive matched values")
    args = parser.parse_args(argv)
    found = error = False
    for path in args.files:
        print(f"{path}:")
        try:
            findings, warnings = scan_archive(path)
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            print(f"  ERROR: {exc}", file=sys.stderr)
            error = True
            continue
        for location, kind, value in findings:
            suffix = f": {value!r}" if args.show_values else " (value hidden; use --show-values)"
            print(f"  FINDING {kind} at {location}{suffix}")
        for warning in warnings:
            print(f"  WARNING: {warning}")
        print(f"  {len(findings)} potential finding(s). Heuristic scan; absence of findings is not proof of anonymity.")
        found |= bool(findings)
        # An incomplete scan must not be mistaken for a clean one.
        error |= any(w.startswith(("Skipped", "Invalid", "Unsupported", "Missing", "Could not", "ZIP extra", "Image metadata not")) for w in warnings)
    return 2 if error else 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
