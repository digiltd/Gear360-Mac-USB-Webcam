"""
utils/presets.py — User presets for the GUI, stored under "presets" in config.json.

A preset is a full settings snapshot in the same override-dict shape that
parse_args() produces (stream_quality_profile, preview, post_processing, ...).
Built-in camera profiles (config.json "profiles") are read-only; the GUI offers
"Save as copy" for those.
"""

import json
import os
import tempfile

from utils.config import _config_path, _DEFAULT_PROFILES


def _read() -> dict:
    try:
        with open(_config_path(), "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _write(cfg: dict) -> None:
    """Atomic write: temp file in the same dir, then os.replace."""
    path = _config_path()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def builtin_profiles() -> dict:
    """Camera profiles (key -> {cam_width, cam_height, fps, lens_mode})."""
    return _read().get("profiles") or dict(_DEFAULT_PROFILES)


def load_presets() -> dict:
    return dict(_read().get("presets") or {})


def validate_name(name: str, existing: dict | None = None) -> str:
    """Return the cleaned name or raise ValueError."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Name cannot be empty.")
    if name in builtin_profiles():
        raise ValueError(f"'{name}' is a built-in camera profile name.")
    return name


def save_preset(name: str, settings: dict) -> None:
    name = validate_name(name)
    cfg = _read()
    presets = cfg.get("presets") or {}
    presets[name] = settings
    cfg["presets"] = presets
    _write(cfg)


def delete_preset(name: str) -> None:
    cfg = _read()
    presets = cfg.get("presets") or {}
    if presets.pop(name, None) is not None:
        if presets:
            cfg["presets"] = presets
        else:
            cfg.pop("presets", None)
        _write(cfg)
