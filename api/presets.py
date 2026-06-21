"""Preset CRUD over config/presets/*.json.

A preset = {name, strategy, timeframe, date_range, params}.
"""

from __future__ import annotations

import json
import os
import re
from typing import Optional

_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_filename(name: str) -> str:
    """Sanitize a preset name into a safe json filename."""
    cleaned = _SAFE_NAME.sub("_", name.strip())
    return f"{cleaned}.json"


def _path(name: str, base_dir: str) -> str:
    return os.path.join(base_dir, _safe_filename(name))


def save_preset(preset: dict, base_dir: str) -> dict:
    """Persist a preset to base_dir/<name>.json. Returns the preset."""
    os.makedirs(base_dir, exist_ok=True)
    name = preset["name"]
    with open(_path(name, base_dir), "w", encoding="utf-8") as fh:
        json.dump(preset, fh, indent=2)
    return preset


def list_presets(base_dir: str) -> list[dict]:
    """Return all presets in base_dir, sorted by name."""
    if not os.path.isdir(base_dir):
        return []
    presets: list[dict] = []
    for fname in os.listdir(base_dir):
        if not fname.endswith(".json"):
            continue
        full = os.path.join(base_dir, fname)
        try:
            with open(full, "r", encoding="utf-8") as fh:
                presets.append(json.load(fh))
        except (json.JSONDecodeError, OSError):
            continue
    presets.sort(key=lambda p: p.get("name", ""))
    return presets


def get_preset(name: str, base_dir: str) -> Optional[dict]:
    """Return a single preset by name, or None if missing."""
    path = _path(name, base_dir)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def delete_preset(name: str, base_dir: str) -> bool:
    """Delete a preset. Returns True if removed, False if it did not exist."""
    path = _path(name, base_dir)
    if not os.path.exists(path):
        return False
    os.remove(path)
    return True
