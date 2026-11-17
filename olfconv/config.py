"""Configuration: environment variables with a ``.env.local`` fallback."""

from __future__ import annotations

import os
from pathlib import Path


def load_env_file(path=".env.local"):
    """Parse a simple KEY=VALUE file into a dict (no export, no quoting magic)."""
    p = Path(path)
    values = {}
    if not p.exists():
        return values
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip()
    return values


def get_config(env_name, file_values=None, default=None):
    """Environment first, then ``.env.local``, then ``default``."""
    if env_name in os.environ:
        return os.environ[env_name]
    if file_values is None:
        file_values = load_env_file()
    return file_values.get(env_name, default)


def require(vars_, file_values=None):
    """Return a dict of the required vars or raise with the missing names."""
    if file_values is None:
        file_values = load_env_file()
    out = {}
    missing = []
    for name in vars_:
        value = get_config(name, file_values)
        if not value:
            missing.append(name)
        else:
            out[name] = value
    if missing:
        raise KeyError(", ".join(missing))
    return out
