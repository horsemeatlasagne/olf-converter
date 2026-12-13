"""Make MinerU Markdown self-contained under an ``assets`` directory.

MinerU results use ``images/...`` links inside their result bundle, while some
MinerU entry points return remote image URLs.  This module handles both forms
and gives each Markdown file one stable sibling directory:
``assets/<markdown-stem>/``.

Naming: bundle-image copies are renamed to the first 8 hex chars of the image
bytes' SHA-256 (extension kept from the source; e.g. ``images/fig1.jpg`` ->
``assets/<stem>/a1b2c3d4.jpg``). Identical content reuses the existing file; a
different file colliding on the short name gets a longer digest suffix
(``<8hex>-<16hex>.<ext>``). Remote URLs keep their existing 16-hex URL-hash
naming. Existing assets are never renamed.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

IMAGE_LINK_RE = re.compile(r"(!\[[^\]]*\]\()([^\s)]+)(\))")
TIMEOUT_SECONDS = 30
CONTENT_TYPE_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "image/bmp": "bmp",
    "image/tiff": "tiff",
    "image/x-icon": "ico",
}


@dataclass
class AssetReport:
    downloaded: int = 0
    copied: int = 0
    skipped: int = 0
    failed: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.downloaded > 0 or self.copied > 0


class AssetError(ValueError):
    """An image could not be validated or assigned a usable filename."""


def url_extension(url: str) -> str:
    """Return a safe lower-case extension from a URL path, without the dot."""
    name = Path(urlsplit(url).path).name
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext if ext.isalnum() and len(ext) <= 10 else ""


def _existing_by_stem(directory: Path, stem: str) -> Path | None:
    if not directory.is_dir():
        return None
    matches = sorted(directory.glob(stem + ".*"))
    return matches[0] if matches else None


def download_image(url: str) -> tuple[bytes, str]:
    """Download one remote image and return ``(bytes, extension)``."""
    req = urllib.request.Request(url, headers={"User-Agent": "olfconv-assets/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type and not content_type.startswith("image/"):
            raise AssetError(f"non-image Content-Type: {content_type}")
        data = resp.read()

    ext = CONTENT_TYPE_EXT.get(content_type) or url_extension(url)
    if not ext:
        raise AssetError("no usable file extension")
    return data, ext


SHORT_HASH_LEN = 8
COLLISION_SUFFIX_LEN = 16


def _short_target(assets_dir: Path, data: bytes, digest: str, ext: str) -> Path:
    """Choose the 8-hex content-hash target, disambiguating real collisions.

    The target is ``<sha256[:8]><ext>``. If it already exists with identical
    bytes it is reused; if a different file holds the short name, a longer
    digest suffix (``<8hex>-<16hex><ext>``) disambiguates.
    """
    target = assets_dir / f"{digest[:SHORT_HASH_LEN]}{ext}"
    if not target.exists():
        return target
    try:
        if target.read_bytes() == data:
            return target
    except OSError:
        pass
    n = COLLISION_SUFFIX_LEN
    while True:
        target = assets_dir / f"{digest[:SHORT_HASH_LEN]}-{digest[:n]}{ext}"
        if not target.exists():
            return target
        try:
            if target.read_bytes() == data:
                return target
        except OSError:
            pass
        n += COLLISION_SUFFIX_LEN


def _local_target(source: Path, assets_dir: Path) -> Path:
    """Choose the 8-hex content-hash target for a bundle image copy."""
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return _short_target(assets_dir, data, digest, source.suffix)


def localize_markdown(
    markdown: str,
    assets_dir: str | Path,
    *,
    source_images: str | Path | None = None,
    link_prefix: str | None = None,
    verbose: bool = False,
    fetch_image=download_image,
    log=print,
) -> tuple[str, AssetReport]:
    """Copy/download image links and rewrite them relative to the Markdown file.

    ``source_images`` is the extracted MinerU ``images`` directory. Bundle
    image copies are named by the first 8 hex chars of the image bytes'
    SHA-256; remote URLs are downloaded with ``fetch_image`` under their
    16-hex URL hash. Existing assets are reused, making the operation safe
    to repeat.
    """
    assets_dir = Path(assets_dir)
    source_images = Path(source_images) if source_images is not None else None
    prefix = link_prefix if link_prefix is not None else f"assets/{assets_dir.name}"
    report = AssetReport()
    cache: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        ref = match.group(2)
        if ref in cache:
            return match.group(1) + cache[ref] + match.group(3)

        target: Path | None = None
        try:
            if ref.startswith(("http://", "https://")):
                filename = hashlib.sha256(ref.encode("utf-8")).hexdigest()[:16]
                existing = _existing_by_stem(assets_dir, filename)
                if existing:
                    target = existing
                    report.skipped += 1
                    action = "skipped"
                else:
                    data, ext = fetch_image(ref)
                    target = assets_dir / f"{filename}.{ext}"
                    assets_dir.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    report.downloaded += 1
                    action = "downloaded"
                if verbose:
                    log(f"[{action}] {ref} -> {prefix.rstrip('/')}/{target.name}")
            elif ref.startswith("images/") and source_images is not None:
                source = source_images / Path(ref).relative_to("images")
                root = source_images.resolve()
                source = source.resolve()
                if root not in source.parents:
                    raise AssetError(f"image reference escapes images directory: {ref}")
                if not source.is_file():
                    raise AssetError(f"missing local MinerU image: {ref}")
                target = _local_target(source, assets_dir)
                if target.exists():
                    report.skipped += 1
                    action = "skipped"
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    report.copied += 1
                    action = "copied"
                if verbose:
                    log(f"[{action}] {ref} -> {prefix.rstrip('/')}/{target.name}")
            else:
                return match.group(0)
        except Exception as exc:  # keep one bad image from aborting the document
            report.failed += 1
            report.failures.append(f"{ref} ({exc})")
            if verbose:
                print(f"[failed] {ref} ({exc})", file=sys.stderr)
            return match.group(0)

        local = f"{prefix.rstrip('/')}/{target.name}"
        cache[ref] = local
        return match.group(1) + local + match.group(3)

    return IMAGE_LINK_RE.sub(replace, markdown), report


def localize_file(
    md_path: str | Path,
    *,
    source_images: str | Path | None = None,
    assets_root: str | Path | None = None,
    link_prefix: str | None = None,
    backup_dir: str | Path | None = None,
    verbose: bool = False,
    fetch_image=download_image,
    log=print,
) -> AssetReport:
    """Localize one Markdown file in place and return its report.

    ``assets_root`` defaults to ``assets/`` beside the Markdown. ``link_prefix``
    controls the rewritten Markdown path; by default it is
    ``assets/<markdown-stem>`` relative to the Markdown file. ``backup_dir``
    moves the write-once ``.bak`` of the original Markdown into that directory
    (same filename, ``<md-name>.bak``); by default it is written beside the
    Markdown. Existing ``.bak`` files are never overwritten.
    """
    md_path = Path(md_path)
    original = md_path.read_text(encoding="utf-8")
    root = Path(assets_root) if assets_root is not None else md_path.parent / "assets"
    assets_dir = root / md_path.stem
    result, report = localize_markdown(
        original,
        assets_dir,
        source_images=source_images,
        link_prefix=link_prefix,
        verbose=verbose,
        fetch_image=fetch_image,
        log=log,
    )
    if result != original:
        if backup_dir is not None:
            backup = Path(backup_dir) / (md_path.name + ".bak")
            backup.parent.mkdir(parents=True, exist_ok=True)
        else:
            backup = md_path.with_suffix(md_path.suffix + ".bak")
        if not backup.exists():
            backup.write_text(original, encoding="utf-8")
        tmp = md_path.with_suffix(md_path.suffix + ".tmp")
        tmp.write_text(result, encoding="utf-8")
        tmp.replace(md_path)
    log(
        f"{md_path}: processed: {report.downloaded} downloaded, "
        f"{report.copied} copied, {report.skipped} skipped, {report.failed} failed"
    )
    for failure in report.failures:
        print(f"FAILED: {failure}", file=sys.stderr)
    return report


def localize_directory(
    directory: str | Path,
    *,
    assets_root: str | Path | None = None,
    link_prefix_root: str | None = None,
    backup_dir: str | Path | None = None,
    verbose: bool = False,
    fetch_image=download_image,
    log=print,
) -> list[AssetReport]:
    """Localize direct ``.md``/``.markdown`` children of a directory.

    ``link_prefix_root`` is relative to the Markdown file and names the parent
    of the per-stem asset directories. For example, Markdown in ``md/`` with
    assets in ``assets/`` uses ``../assets``.
    """
    directory = Path(directory)
    files = sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in {".md", ".markdown"}
    )
    reports = []
    for md_path in files:
        prefix = None
        if link_prefix_root is not None:
            prefix = f"{link_prefix_root.rstrip('/')}/{md_path.stem}"
        reports.append(localize_file(
            md_path,
            assets_root=assets_root,
            link_prefix=prefix,
            backup_dir=backup_dir,
            verbose=verbose,
            fetch_image=fetch_image,
            log=log,
        ))
    return reports
