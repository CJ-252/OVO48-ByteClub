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


def set_values(values: dict[str, str], path: Path = REPO_ENV) -> None:
    """Add or update KEY=value lines in .env (other lines are kept) and in os.environ."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = []
    for key, value in values.items():
        value = value.replace("\r", " ").replace("\n", " ").strip()
        os.environ[key] = value
        entry = f"{key}={value}"
        for index, line in enumerate(lines):
            if line.split("=", 1)[0].strip().removeprefix("export ").strip() == key:
                lines[index] = entry
                break
        else:
            lines.append(entry)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
