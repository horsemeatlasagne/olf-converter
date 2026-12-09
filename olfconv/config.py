"""Configuration: environment variables with local dotenv fallbacks."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_ENV_FILES = (".env", ".env.local")


def _load_env_file(path):
    """Parse one simple KEY=VALUE file into a dict (no export, no quoting magic)."""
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


def load_env_file(path=None):
    """Parse a dotenv file, or merge the default dotenv files.

    ``.env.local`` wins over ``.env`` when both define the same variable, which
    keeps machine-local overrides conventional while still supporting the
    common ``.env`` name.
    """
    if path is not None:
        return _load_env_file(path)
    values = {}
    for candidate in DEFAULT_ENV_FILES:
        values.update(_load_env_file(candidate))
    return values


def get_config(env_name, file_values=None, default=None):
    """Environment first, then dotenv files, then ``default``."""
    env_value = os.environ.get(env_name)
    if env_value:
        return env_value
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
