"""MinerU cloud API client (v4), stdlib only.

Three calls, no SDK: request presigned upload URLs, PUT the bytes, poll for the
result, download the zip. See docs/vendor/mineru-api.md for the contract and
docs/SPEC.md §9.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

BASE = "https://mineru.net/api/v4"

ERROR_HINTS = {
    "A0202": "bad token (check the 'Bearer ' prefix)",
    "A0211": "token expired",
    "-500": "wrong parameters or Content-Type",
    "-60002": "file type not matched (check the filename extension)",
    "-60005": "file exceeds 200 MB",
    "-60006": "page count exceeds the limit",
    "-60009": "submission queue full",
    "-60012": "task not found",
    "-60015": "server-side format conversion failed",
    "-60016": "server-side format conversion failed",
    "-60017": "retry limit reached",
    "-60018": "daily task quota exhausted",
    "-60019": "HTML quota exhausted",
}


class MineruError(RuntimeError):
    def __init__(self, code, message):
        hint = ERROR_HINTS.get(str(code))
        text = f"MinerU error {code}: {message}"
        if hint:
            text += f" ({hint})"
        super().__init__(text)
        self.code = code


@dataclass
class UploadedFile:
    name: str
    path: Path


def _post_json(url, payload, token, timeout=60):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    return _do(req, timeout)


def _get_json(url, token, timeout=60):
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    return _do(req, timeout)


def _do(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        raise MineruError(exc.code, raw) from exc
    except urllib.error.URLError as exc:
        raise MineruError("network", str(exc)) from exc

    if data.get("code") not in (0, None):
        raise MineruError(data.get("code"), data.get("msg", ""))
    return data.get("data", data)


def request_upload_urls(files, token, model_version="vlm", language="latin",
                        enable_formula=True, enable_table=True, timeout=60):
    """POST /file-urls/batch. ``files`` is a list of names (or UploadedFile)."""
    names = [f.name if isinstance(f, UploadedFile) else str(f) for f in files]
    payload = {
        "files": [{"name": n} for n in names],
        "model_version": model_version,
        "language": language,
        "enable_formula": enable_formula,
        "enable_table": enable_table,
    }
    data = _post_json(f"{BASE}/file-urls/batch", payload, token, timeout=timeout)
    return data["batch_id"], data["file_urls"]


def upload_file(url, path, timeout=300):
    """PUT raw bytes to a presigned URL, with no Content-Type header.

    ``urllib`` injects ``Content-Type: application/x-www-form-urlencoded`` for
    any request carrying a body; that breaks the OSS presigned signature, so we
    send the PUT through ``http.client`` directly with no Content-Type.
    """
    import http.client
    from urllib.parse import urlsplit

    data = Path(path).read_bytes()
    parts = urlsplit(url)
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parts.netloc, timeout=timeout)
    try:
        target = parts.path + ("?" + parts.query if parts.query else "")
        conn.request("PUT", target, body=data)  # no Content-Type header
        resp = conn.getresponse()
        body = resp.read()
    except OSError as exc:
        raise MineruError("network", str(exc)) from exc
    finally:
        conn.close()
    if resp.status >= 400:
        raise MineruError(resp.status, body.decode("utf-8", "replace"))


def poll_batch(batch_id, token, timeout=900, initial_delay=3.0, max_delay=15.0,
               sleep=time.sleep, clock=time.monotonic):
    """Poll until every entry is done or failed; return the results list."""
    delay = initial_delay
    start = clock()
    while True:
        data = _get_json(f"{BASE}/extract-results/batch/{batch_id}", token)
        results = data.get("extract_result", data.get("extract_results", []))
        states = [r.get("state") for r in results]
        if results and all(s in ("done", "failed") for s in states):
            return results
        for r in results:
            if r.get("state") == "failed":
                raise MineruError(r.get("err_code", "failed"), r.get("err_msg", ""))
        if clock() - start > timeout:
            raise MineruError("timeout", f"batch {batch_id} not finished in {timeout}s (states={states})")
        sleep(delay)
        delay = min(delay * 1.5, max_delay)


def download_zip(url, dest, timeout=300):
    """Download the result zip to ``dest`` and return the path."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


def extract_zip(zip_path, out_dir):
    """Extract a result zip; return the directory."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(out_dir)
    return out_dir


def rewrite_image_links(markdown, images_src, assets_dir):
    """Compatibility wrapper for the old ``images_dest`` helper.

    New code should use :func:`olfconv.assets.localize_markdown`, which writes
    MinerU bundle images into the standard ``assets/<markdown-stem>/`` layout.
    This wrapper remains for callers that only have Markdown text and keeps
    the legacy ``<assets_dir-name>/<file>`` rewrite semantics.
    """
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    if Path(images_src).is_dir():
        for f in Path(images_src).iterdir():
            if f.is_file():
                (assets_dir / f.name).write_bytes(f.read_bytes())
    name = assets_dir.name
    return markdown.replace("](images/", f"]({name}/")
