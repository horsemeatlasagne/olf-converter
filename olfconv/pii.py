"""Strip identity metadata from an OLF, as a courtesy service.

An OLF's ``content.json`` carries editor metadata written by myViewBoard on
save — notably ``meta.last-modify-users``, an account e-mail address. Those
identify the person who last edited the file, not the document content.

``olfconv`` is read-only on its input, so this module does not edit the file in
place: :func:`sanitized_copy` writes a scrubbed *working copy* to a temp path
that the rest of the pipeline reads from. The original is never touched.

This is the same logic as ``tools/olf-strip-pii.py``; that script imports it,
so there is one implementation (non-strict by default: finding nothing is not
an error).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

# The only identity field in an OLF is the account e-mail. Blank it; leave every
# other metadata field as found, because those describe the document and its
# editor build, not the person.
EMAIL_FIELDS = ("last-modify-users",)

# Freeform strings that may embed an address. Scrubbed by pattern, not by key.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

REDACTED = "[redacted]"


def scrub_string(value):
    """Remove e-mail addresses from an arbitrary string."""
    return EMAIL_RE.sub(REDACTED, value)


def _scrub_node(node, fields, counts):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in fields and isinstance(v, str):
                if v:
                    counts["fields"] += 1
                out[k] = ""
            else:
                out[k] = _scrub_node(v, fields, counts)
        return out
    if isinstance(node, list):
        return [_scrub_node(v, fields, counts) for v in node]
    if isinstance(node, str):
        new = scrub_string(node)
        if new != node:
            counts["emails"] += 1
        return new
    return node


def scrub_content_json(raw, fields=EMAIL_FIELDS):
    """Blank e-mail metadata fields and redact any e-mail address anywhere."""
    doc = json.loads(raw)
    counts = {"fields": 0, "emails": 0}
    meta = doc.get("olf", {}).get("meta") if isinstance(doc, dict) else None
    if isinstance(meta, dict):
        for f in fields:
            if isinstance(meta.get(f), str) and meta[f]:
                counts["fields"] += 1
                meta[f] = ""
    doc = _scrub_node(doc, frozenset(), counts)
    return (
        json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        counts,
    )


def strip_olf(src, dst, fields=EMAIL_FIELDS, drop_thumbnails=False):
    """Copy ``src`` to ``dst``, rewriting content.json and optionally dropping
    thumbnails. Returns a report dict."""
    report = {"entries": 0, "rewritten": 0, "dropped": [], "fields": 0, "emails": 0}
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_STORED) as zout:
            for info in infos:
                name = info.filename
                if name.endswith("/"):
                    continue
                data = zin.read(name)
                if name == "content.json":
                    data, counts = scrub_content_json(data, fields)
                    report["fields"] += counts["fields"]
                    report["emails"] += counts["emails"]
                    report["rewritten"] += 1
                elif name.startswith("thumbnails/") and drop_thumbnails:
                    report["dropped"].append(name)
                    continue
                zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                zi.compress_type = info.compress_type
                zi.external_attr = 0o600 << 16
                zout.writestr(zi, data)
                report["entries"] += 1
    return report


def sanitized_copy(src, dest_dir=None):
    """Write a scrubbed *copy* of ``src`` and return ``(path, report)``.

    For callers that must not touch their input. ``olfconv``'s default is
    :func:`strip_in_place` instead.

    The copy lands beside ``src`` unless ``dest_dir`` names another directory:
    intermediates belong in the working tree, never in the system temp
    directory, so a run leaves nothing behind outside the project.
    """
    src = Path(src)
    directory = Path(dest_dir) if dest_dir else src.parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=".olf", prefix=".olfconv-clean-", dir=str(directory))
    os.close(fd)
    tmp = Path(name)
    try:
        report = strip_olf(src, tmp)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return tmp, report


def strip_in_place(path, fields=EMAIL_FIELDS, drop_thumbnails=False):
    """Strip identity metadata from ``path`` itself.

    Irreversible: the PII is removed from the file. The write is atomic (temp
    file in the same directory, then ``os.replace``), so a failure never leaves
    a half-written OLF. Returns the report dict.
    """
    path = Path(path)
    fd, name = tempfile.mkstemp(suffix=".olf", prefix=".strip-", dir=str(path.parent or Path(".")))
    os.close(fd)
    tmp = Path(name)
    try:
        report = strip_olf(path, tmp, fields, drop_thumbnails)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return report
