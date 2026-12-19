"""Minimal .env loader (no dependency). Real environment variables win."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ENV = Path(__file__).resolve().parents[1] / ".env"


def load_env(path: Path = REPO_ENV) -> None:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            os.environ.setdefault(key.strip().removeprefix("export ").strip(), value)
