"""``conv/status.txt`` bookkeeping and the incremental-conversion decision.

``status.txt`` holds one ``<stem> <olf_sha256>`` line per successfully
converted input (lower-case hex, no timestamps; spec v2 §2). Stems may contain
spaces, so a line splits on its last whitespace run; malformed lines are
ignored, never fatal. Together with the localization ``.bak`` files this is
the only member of ``conv/`` a run never deletes.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

_HEX64 = re.compile(r"\A[0-9a-f]{64}\Z")


def sha256_file(path):
    """Return the lower-case SHA-256 hex digest of a file's bytes."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def parse(text):
    """Parse status file content into an ordered ``{stem: hash}`` dict.

    A line without a whitespace-separated hash, or whose hash is not 64
    lower-case hex digits, is dropped. Splitting on the last whitespace run
    keeps stems containing spaces intact.
    """
    entries = {}
    for line in text.splitlines():
        parts = line.strip().rsplit(None, 1)
        if len(parts) != 2 or not _HEX64.match(parts[1]):
            continue
        entries[parts[0]] = parts[1]
    return entries


def load(path):
    """Load a status file; a missing file simply means no recorded stems."""
    p = Path(path)
    if not p.exists():
        return {}
    return parse(p.read_text(encoding="utf-8"))


def write(path, entries):
    """Atomically write ``entries`` as ``<stem> <hash>`` lines (temp + replace)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{stem} {digest}\n" for stem, digest in entries.items())
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".status-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def record(path, stem, digest):
    """Add or replace one stem's line in place, preserving order, atomically.

    Re-recorded stems keep their original line position instead of growing a
    duplicate at the end.
    """
    entries = load(path)
    entries[stem] = digest
    write(path, entries)


def decide(stem, artifact_exists, stored_hash, current_hash, overwrite=None,
           interactive=True, sticky=None, ask=None):
    """Pure incremental-conversion decision (spec v2 §2, reconciled with §6).

    ``artifact_exists`` says whether the selected format's expected output
    (``<out_md>`` for md/both, ``<out_pdf>`` for pdf) already exists.
    ``overwrite`` is ``None`` (interactive default), ``"y"``, ``"n"`` or
    ``"A"``; ``sticky`` carries a previous prompt's A/N decision into this
    one. Returns ``(action, sticky, notice)``:

    - ``"convert"`` — run the conversion; the caller records ``current_hash``
      on success.
    - ``"skip"``   — touch nothing; ``notice`` names the reason for the log.
    - ``"adopt"``  — the artifact exists but the stem is unknown to
      status.txt: record ``current_hash`` and leave the artifact unconverted
      (the meaning of an n/N answer to the unknown-md prompt, explicit or via
      a non-TTY run).

    Precedence: ``--overwrite A`` always converts. Without an artifact, a
    matching stored hash skips (protecting a stem already converted in another
    format, §6) and anything else converts silently — even under
    ``--overwrite n``. With an artifact: hash match skips (``--overwrite y``
    included), ``y`` converts, ``n`` skips without touching status, and
    without a flag the run either prompts (TTY) or counts as answer N
    (non-TTY). Prompts fire only for a recorded stem with a changed hash, or
    an unknown stem whose artifact already exists; ``y`` reconverts this file,
    ``n`` skips it, ``A``/``N`` stick for the rest of the run, and for the
    unknown-md trigger ``n``/``N`` adopt instead of skip.
    """
    if overwrite == "A":
        return "convert", sticky, None
    if sticky == "A":
        return "convert", "A", None
    if sticky == "N":
        # A prompt already answered "skip all". Plain new files (no artifact,
        # no status entry) still convert silently; an unknown-md stem adopts.
        if stored_hash is None and not artifact_exists:
            return "convert", "N", None
        if stored_hash is None:
            return "adopt", "N", None
        notice = "existing output, no overwrite" if artifact_exists else "unchanged"
        return "skip", "N", notice

    if artifact_exists:
        if stored_hash == current_hash:
            return "skip", sticky, "unchanged"
        if overwrite == "y":
            return "convert", sticky, None
        if overwrite == "n":
            return "skip", sticky, "existing output, no overwrite"
        unknown = stored_hash is None
        answer = _answer(stem, unknown, interactive, ask)
        if answer == "A":
            return "convert", "A", None
        if answer == "y":
            return "convert", sticky, None
        if unknown:
            return "adopt", "N" if answer == "N" else sticky, None
        return "skip", "N" if answer == "N" else sticky, "existing output, no overwrite"

    # No artifact: a matching stored hash protects a stem already converted in
    # another format (§6); anything else converts silently.
    if stored_hash == current_hash:
        return "skip", sticky, "unchanged"
    return "convert", sticky, None


def _answer(stem, unknown, interactive, ask):
    """Resolve the prompt answer; a non-TTY run counts as answer N."""
    if not interactive:
        return "N"
    return (ask or _default_ask)(stem, unknown)


def _default_ask(stem, unknown):
    """stdin y/n/A/N prompt; invalid input re-asks once, then skips.

    For an unknown existing Markdown (``unknown`` is true) the n/N answers
    adopt the file into status.txt rather than skipping it outright.
    """
    what = ("exists but is not recorded in status.txt" if unknown
            else "changed since the last conversion")
    for _ in range(2):
        try:
            raw = input(f"{stem}: {what} — "
                        "[y] reconvert / [n] skip / [A] reconvert all / [N] skip all: ")
        except EOFError:
            return "N"
        key = raw.strip().lower()
        if key == "y":
            return "y"
        if key == "a":
            return "A"
        if key == "n":
            return "N" if raw.strip() == "N" else "n"
    return "n"
