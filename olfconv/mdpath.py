"""Orchestrate the Markdown path: OLF -> light PNGs -> MinerU -> (LLM) -> .md."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import correct, mineru
from .config import require
from .olf import Document
from .pdf import mm_to_pt, write_pdf
from .raster import write_png
from .render import LIGHT, render_page

PAGE_WIDTH_MM = 297.0


class MdError(RuntimeError):
    pass


def _prepare(doc, dpi, workdir):
    """Render light pages: a PDF (MinerU default input) and per-page PNGs."""
    workdir = Path(workdir)
    width_pt = mm_to_pt(PAGE_WIDTH_MM)
    cache = {}
    displays = [
        render_page(p, LIGHT, width_pt / p.canvas_width, doc=doc, color_cache=cache)
        for p in doc.pages
    ]

    pdf_path = workdir / "render.pdf"
    write_pdf(displays, pdf_path)
    pngs = write_png(displays, dpi, workdir / "pages")
    return pdf_path, pngs


_DEFAULTS = {
    "request_upload_urls": mineru.request_upload_urls,
    "upload_file": mineru.upload_file,
    "poll_batch": mineru.poll_batch,
    "download_zip": mineru.download_zip,
    "correct_page": correct.correct_page,
    "correct_whole_document": correct.correct_whole_document,
}


def _call(transport, name, *args, **kwargs):
    """Dispatch to a test transport (dict or object) or the real module."""
    if transport is not None:
        fn = transport[name] if isinstance(transport, dict) else getattr(transport, name)
        return fn(*args, **kwargs)
    return _DEFAULTS[name](*args, **kwargs)


def _block_text(block):
    """Return one content_list block's Markdown.

    MinerU keys the payload by block type: ``text``/``equation`` use ``text``,
    ``table`` uses ``table_body``, ``code`` uses ``code_body``. Reading only
    ``text`` silently dropped every table and code block — and with them whole
    pages, because a page of nothing but a code block yielded no text at all.
    """
    for key in ("text", "table_body", "code_body"):
        value = block.get(key)
        if isinstance(value, str) and value.strip():
            return value
    img = block.get("img_path")
    if isinstance(img, str) and img:
        return f"![{block.get('type')}](images/{Path(img).name})"
    return ""


def _pages_from_content_list(extracted, n_pages):
    """Per-page Markdown from ``*_content_list.json``, aligned 1:1 with PNGs.

    Returns a list of exactly ``n_pages`` strings (empty for pages MinerU
    reported no blocks on), or ``None`` when the split is unusable — no content
    list, or MinerU claiming more pages than we rendered, which would mispair
    text with page images.
    """
    import json
    candidates = sorted(Path(extracted).glob("*_content_list.json"))
    if not candidates:
        return None
    try:
        blocks = json.loads(candidates[0].read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    if not isinstance(blocks, list):
        return None
    by_page = {}
    for b in blocks:
        if not isinstance(b, dict):
            continue
        idx = b.get("page_idx", 0)
        if not isinstance(idx, int) or idx >= n_pages:
            return None
        text = _block_text(b)
        if text:
            by_page.setdefault(idx, []).append(text)
    if not by_page:
        return None
    return ["\n\n".join(by_page.get(i, [])) for i in range(n_pages)]


def _mineru_cache_hit(workdir, pngs):
    """Return True if a previous MinerU result for this exact render exists.

    The cache key is the rendered PDF: same bytes in, same extraction out.
    A hit skips the upload/poll/download round-trip entirely.
    """
    pdf_path = Path(workdir) / "render.pdf"
    if not pdf_path.exists():
        return False
    key = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    stamp = Path(workdir) / "result" / ".cache-key"
    if stamp.exists() and stamp.read_text(encoding="ascii").strip() == key:
        return (Path(workdir) / "result").is_dir() and any((Path(workdir) / "result").iterdir())
    return False


def _mineru_cache_mark(workdir):
    pdf_path = Path(workdir) / "render.pdf"
    key = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    result_dir = Path(workdir) / "result"
    result_dir.mkdir(parents=True, exist_ok=True)
    (result_dir / ".cache-key").write_text(key + "\n", encoding="ascii")


def convert(document_path, out_md, dpi=300, lang="latin", model="vlm",
            use_llm=True, heading_pass=False, keep_workdir=False, workdir=None,
            log=print, transport=None):
    """Run the full Markdown pipeline. Returns the path to the written .md.

    ``transport`` is an optional dict of callables for testing:
    ``{'request_upload_urls','upload_file','poll_batch','download_zip',
    'correct_page','correct_whole_document'}``.
    """
    creds = require(["MINERU_API_TOKEN"]) if transport is None else {}
    token = creds.get("MINERU_API_TOKEN")
    if use_llm and transport is None:
        llm = require(["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"])
    else:
        llm = {"LLM_BASE_URL": "", "LLM_API_KEY": "", "LLM_MODEL": ""}

    doc = Document.load(document_path)
    try:
        workdir = Path(workdir or _default_workdir(out_md))
        workdir.mkdir(parents=True, exist_ok=True)
        log(f"rendering light pages at {dpi} dpi …")
        pdf_path, pngs = _prepare(doc, dpi, workdir)
    finally:
        doc.close()

    extracted = workdir / "result"
    if _mineru_cache_hit(workdir, pngs):
        log(f"MinerU cache hit ({extracted}); skipping upload/poll/download")
    else:
        log("requesting MinerU upload url …")
        batch_id, urls = _call(transport, "request_upload_urls", [pdf_path], token,
                               model_version=model, language=lang)
        log(f"uploading {pdf_path.name} …")
        _call(transport, "upload_file", urls[0], pdf_path)
        log(f"polling batch {batch_id} …")
        results = _call(transport, "poll_batch", batch_id, token)

        done = next((r for r in results if r.get("state") == "done"), None)
        if done is None:
            raise MdError(f"MinerU returned no completed result: {results}")
        zip_url = done.get("full_zip_url")
        if not zip_url:
            raise MdError(f"MinerU result has no full_zip_url: {done}")

        log("downloading and extracting result zip …")
        zip_path = _call(transport, "download_zip", zip_url, workdir / "result.zip")
        extracted = _extract(zip_path, workdir / "result", transport)
        _mineru_cache_mark(workdir)

    full_md_path = _find(extracted, "full.md")
    markdown = full_md_path.read_text(encoding="utf-8")   # raw: images/ links
    images_dir = Path(out_md).with_suffix(".images")

    if not use_llm:
        markdown = mineru.rewrite_image_links(markdown, extracted / "images", images_dir)
        _atomic_write(out_md, markdown)
        log(f"wrote {out_md} (MinerU markdown, no correction)")
        return out_md

    log("running per-page correction pass …")
    page_md = _pages_from_content_list(extracted, len(pngs))
    if page_md is None:
        # Without a trustworthy page split we cannot pair text with page
        # images. Correcting the whole document against the first page image
        # lets the model verify only page 1 and silently drop the rest; keep
        # MinerU's text instead and say so.
        log("warning: MinerU page split unavailable; skipping the correction "
            "pass and keeping MinerU's text uncorrected")
        corrected = markdown
    else:
        corrected_parts = []
        for page_no, (text, png) in enumerate(zip(page_md, pngs)):
            if not text.strip():
                log(f"warning: {png.name}: no MinerU text for page {page_no}; page left empty")
                continue
            part, dropped = _call(
                transport, "correct_page", text, png,
                llm["LLM_BASE_URL"], llm["LLM_API_KEY"], llm["LLM_MODEL"],
            )
            if dropped:
                log(f"warning: {png.name}: correction dropped {len(dropped)} figure reference(s); re-inserted")
            corrected_parts.append(part)
        corrected = "\n\n".join(corrected_parts)

    if heading_pass:
        log("running whole-document heading pass …")
        before = corrected
        heading_out = _call(
            transport, "correct_whole_document", corrected,
            llm["LLM_BASE_URL"], llm["LLM_API_KEY"], llm["LLM_MODEL"],
        )
        # Guard: a formatter must return roughly the same document. If the model
        # instead replied in prose (a known failure mode), keep the pre-pass text.
        if len(heading_out) < 0.5 * len(before):
            log("warning: heading pass returned a short reply, not the document; keeping pre-pass text")
        else:
            corrected = heading_out

    # Rewrite image links exactly once, on the final text, so the LLM never
    # sees (or has a chance to revert) the local paths.
    corrected = mineru.rewrite_image_links(corrected, extracted / "images", images_dir)

    _atomic_write(out_md, corrected)
    log(f"wrote {out_md}")
    return out_md


def _extract(zip_path, out_dir, transport):
    if transport is not None:
        return mineru.extract_zip(zip_path, out_dir)
    return mineru.extract_zip(zip_path, out_dir)


def _find(root, name):
    for p in Path(root).rglob(name):
        return p
    raise MdError(f"{name} not found in MinerU result")


def _default_workdir(out_md):
    return Path(out_md).with_suffix(".work")


def _atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
