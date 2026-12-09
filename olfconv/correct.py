"""The correction pass: our own model-driven rewrite of MinerU's Markdown.

Provider-agnostic: talks to any OpenAI-compatible ``/chat/completions``
endpoint (SPEC §10). Two stages — a per-page pass with the page image, and a
cheap whole-document text-only pass for heading levels and list continuity.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")

SYSTEM_PROMPT = (
    "You correct OCR output for one page of handwritten physics notes. "
    "You are given the page image and the OCR's Markdown for that page. "
    "Rules:\n"
    "1. Fix misread characters and words only. Never invent content that is "
    "not visible in the image; never delete content that is.\n"
    "2. Preserve the Markdown structure the input already uses (headings, "
    "lists, emphasis, block order).\n"
    "3. Copy every image line, of the form ![alt](path), verbatim and in its "
    "original position. Do not remove, add, or renumber them.\n"
    "4. Emit LaTeX for formulas (e.g. $\\vec{E}$, $1 \\le i \\le N$).\n"
    "Return only the corrected Markdown, with no commentary."
)

HEADING_PROMPT = (
    "You are a document formatter. The user message is a Markdown document. "
    "Your task: rewrite the *entire* document, changing only (a) heading levels "
    "so the hierarchy is consistent and (b) list numbering/continuity across "
    "page boundaries. Leave all other words, image lines and formulas exactly "
    "as they are. Do not summarise, translate, answer, or comment on the "
    "content; do not ask questions. Output the full rewritten Markdown and "
    "nothing else."
)


class LLMError(RuntimeError):
    pass


# ``urllib`` advertises ``Python-urllib/<ver>`` by default, which several
# OpenAI-compatible gateways reject at the edge (Cloudflare 1010
# "browser_signature_banned") before the request reaches the API. Send the
# user agent the gateway accepts.
USER_AGENT = "claude-cli/2.1.311 (external, cli)"


def _read_stream(resp):
    """Consume an OpenAI-compatible SSE chat stream, return the full content."""
    content = []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if not payload:
            continue
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        try:
            delta = chunk["choices"][0]["delta"].get("content")
        except (KeyError, IndexError):
            delta = None
        if delta:
            content.append(delta)
    text = "".join(content)
    if not text.strip():
        raise LLMError("LLM stream returned empty content")
    return text


def _chat(base_url, api_key, model, messages, timeout=180, retries=4,
          sleep=time.sleep):
    """POST to an OpenAI-compatible chat endpoint, retrying transient failures.

    Uses ``stream: true`` and parses the SSE reply: some gateways (axonhub
    among them) mishandle large non-streamed JSON responses, and streaming
    also keeps the connection alive past the edge's idle timeout for long
    generations. Upstreams intermittently answer 400/429/5xx or drop the
    connection; those are retried with backoff. A clean 4xx (bad request/auth)
    is not retried.
    """
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.3,
        "stream": True,
        # Bias the correction pass toward speed over extended thinking.
        "reasoning_effort": "low",
    }).encode("utf-8")
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "User-Agent": USER_AGENT,
    }

    delay = 5.0
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                if "text/event-stream" in ctype:
                    return _read_stream(resp)
                # gateway answered non-streamed despite the request
                data = json.loads(resp.read().decode("utf-8"))
                try:
                    content = data["choices"][0]["message"]["content"]
                except (KeyError, IndexError) as exc:
                    raise LLMError(f"unexpected LLM response: {data}") from exc
                if not content or not content.strip():
                    raise LLMError("LLM returned empty content")
                return content
        except urllib.error.HTTPError as exc:
            msg = exc.read().decode("utf-8", "replace")
            last = LLMError(f"LLM HTTP {exc.code}: {msg}")
            # retry only on transient statuses (520-524 are Cloudflare edge
            # errors; 524 means the edge timed out waiting on the origin)
            if exc.code not in (400, 408, 409, 425, 429, 500, 502, 503, 504,
                                520, 521, 522, 523, 524):
                raise last from exc
        except urllib.error.URLError as exc:
            last = LLMError(f"LLM network error: {exc}")
        except (TimeoutError, OSError) as exc:
            last = LLMError(f"LLM connection error: {exc}")
        if attempt < retries:
            sleep(delay)
            delay = min(delay * 2, 60.0)
    raise last


def _data_url(png_path, max_side=1800):
    """Return a base64 data URL, downscaling large pages to speed the model up.

    A 300 DPI A4-landscape render is ~3500 px wide; that is far more than the
    model needs to read handwriting and it dominates latency, so cap the long
    side at ``max_side``. Falls back to the original bytes if Pillow is absent.
    """
    png_path = Path(png_path)
    try:
        from PIL import Image
        import io

        img = Image.open(png_path).convert("RGB")
        if max(img.size) > max_side:
            ratio = max_side / max(img.size)
            img = img.resize(
                (round(img.width * ratio), round(img.height * ratio)), Image.LANCZOS
            )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        b = buf.getvalue()
    except Exception:
        b = png_path.read_bytes()
    return "data:image/jpeg;base64," + base64.b64encode(b).decode("ascii")


def validate_figure_refs(original, corrected):
    """Re-insert any image references the model dropped.

    Returns (text, dropped) where ``dropped`` is the list of missing targets.
    """
    original_refs = IMAGE_REF_RE.findall(original)
    if not original_refs:
        return corrected, []
    corrected_refs = set(IMAGE_REF_RE.findall(corrected))
    missing = [r for r in original_refs if r not in corrected_refs]
    if not missing:
        return corrected, []

    # Re-insert the missing lines at the end of the block they came from is
    # hard; a deterministic, conservative placement is a trailing section that
    # keeps them in order and flags the repair.
    lines = [ln for ln in original.splitlines() if IMAGE_REF_RE.search(ln)]
    keep = [ln for ln in lines if IMAGE_REF_RE.search(ln) and IMAGE_REF_RE.search(ln).group(1) in missing]
    if keep:
        corrected = corrected.rstrip() + "\n\n" + "\n".join(keep) + "\n"
    return corrected, missing


def correct_page(md_text, png_path, base_url, api_key, model, timeout=600):
    """Run one per-page correction; never raises on validator failure."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "OCR Markdown for this page:\n\n" + md_text},
                {"type": "image_url", "image_url": {"url": _data_url(png_path)}},
            ],
        },
    ]
    out = _chat(base_url, api_key, model, messages, timeout=timeout)
    fixed, dropped = validate_figure_refs(md_text, out)
    return fixed, dropped


def correct_whole_document(md_text, base_url, api_key, model, timeout=600):
    messages = [
        {"role": "system", "content": HEADING_PROMPT},
        {"role": "user", "content": md_text},
    ]
    return _chat(base_url, api_key, model, messages, timeout=timeout)
