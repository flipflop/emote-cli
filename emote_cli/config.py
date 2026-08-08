"""Config for emote: JSON file at ~/.config/emote/config.json, defaults, env overrides."""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS: dict = {
    "mode": "summarised",
    # Default voice: jane (VCTK, CC BY 4.0 — commercially safe). pocket-tts
    # inflects prosody from the text itself, so jane still reads successes
    # brightly and failures flatly. Set to null for the per-emotion voice bank
    # (distinct vocal performances per sentiment; may be non-commercial —
    # see the emote-chat README "Voice licensing").
    "voice": "jane",
    "emotion": "auto",
    "interrupt": True,
    "enabled": True,
    "server": "http://localhost:8123",
    "max_sentences": 3,
    # Optional per-directory overrides, HOOK events only (see `emote here`):
    # {"<abs path>": {"enabled": bool?, "mode": str?}} — partial values.
    # Omitted from the file when empty (byte-compat with pre-override files).
    "dir_overrides": {},
}

_BOOL_KEYS = {"interrupt", "enabled"}
_INT_KEYS = {"max_sentences"}
_FALSY = {"0", "false", "no", "off", ""}
_TRUTHY = {"1", "true", "yes", "on"}


def config_dir() -> Path:
    """Config directory (EMOTE_CONFIG_DIR overrides; used by tests)."""
    return Path(os.environ.get("EMOTE_CONFIG_DIR") or Path.home() / ".config" / "emote")


def config_path() -> Path:
    return config_dir() / "config.json"


def pidfile_path() -> Path:
    return config_dir() / "afplay.pid"


def log_path() -> Path:
    return config_dir() / "emote.log"


def _normalize_overrides(raw) -> dict:
    """Canonical dir_overrides: sorted absolute-path keys (trailing slash
    stripped), values limited to {"enabled": bool, "mode": str} in that key
    order.  Malformed entries are dropped, never raised on."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for path, override in raw.items():
        if (not isinstance(path, str) or not path.startswith("/")
                or not isinstance(override, dict)):
            continue
        key = path.rstrip("/") or "/"
        clean: dict = {}
        if isinstance(override.get("enabled"), bool):
            clean["enabled"] = override["enabled"]
        mode = override.get("mode")
        if isinstance(mode, str) and mode:
            clean["mode"] = mode
        out[key] = clean
    return {k: out[k] for k in sorted(out)}


def _load_file() -> dict:
    """Defaults merged with the config file only (no env) — basis for persisting."""
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass  # missing or corrupt file -> defaults
    cfg["dir_overrides"] = _normalize_overrides(cfg.get("dir_overrides"))
    return cfg


def load() -> dict:
    """Effective config: defaults <- config file <- EMOTE_* env overrides."""
    cfg = _load_file()
    if os.environ.get("EMOTE_SERVER"):
        cfg["server"] = os.environ["EMOTE_SERVER"]
    if os.environ.get("EMOTE_MODE"):
        cfg["mode"] = os.environ["EMOTE_MODE"]
    if "EMOTE_ENABLED" in os.environ:
        cfg["enabled"] = os.environ["EMOTE_ENABLED"].strip().lower() not in _FALSY
    return cfg


def save(cfg: dict) -> None:
    """Persist known keys of cfg to the config file."""
    config_dir().mkdir(parents=True, exist_ok=True)
    persisted = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
    persisted["dir_overrides"] = _normalize_overrides(persisted.get("dir_overrides"))
    if not persisted["dir_overrides"]:
        del persisted["dir_overrides"]  # byte-compat with pre-override files
    config_path().write_text(json.dumps(persisted, indent=2) + "\n", encoding="utf-8")


def hook_enabled() -> bool:
    """Enabled gate for HOOK events: any OFF wins — the config file AND the
    EMOTE_ENABLED env must BOTH permit (a truthy env cannot re-enable a
    config-file off).  Explicit CLI speak invocations never consult this."""
    env = os.environ.get("EMOTE_ENABLED")
    env_ok = True if env is None else env.strip().lower() not in _FALSY
    return bool(_load_file().get("enabled", True)) and env_ok


def match_dir_override(overrides: dict, path: str):
    """LONGEST path-prefix match on path components: an override registered
    at /a/b applies to /a/b and /a/b/c, never to /a/bc.  Returns
    (registered_path, override_dict) or (None, None)."""
    if not isinstance(overrides, dict) or not isinstance(path, str) or not path:
        return None, None
    candidate = path.rstrip("/") or "/"
    best = None
    for key in overrides:
        if key == "/" or candidate == key or candidate.startswith(key + "/"):
            if best is None or len(key) > len(best):
                best = key
    if best is None:
        return None, None
    return best, dict(overrides[best])


def update_dir_override(path: str, changes: dict) -> dict:
    """Merge a partial override for an absolute path into the config file.
    Returns the resulting override dict for that path."""
    key = path.rstrip("/") or "/"
    cfg = _load_file()
    overrides = cfg.get("dir_overrides") or {}
    merged = dict(overrides.get(key) or {})
    merged.update(changes)
    overrides[key] = merged
    cfg["dir_overrides"] = overrides
    save(cfg)
    return _normalize_overrides(overrides).get(key, {})


def clear_dir_override(path: str) -> bool:
    """Remove the override registered exactly at `path`.  True if removed."""
    key = path.rstrip("/") or "/"
    cfg = _load_file()
    overrides = cfg.get("dir_overrides") or {}
    if key not in overrides:
        return False
    del overrides[key]
    cfg["dir_overrides"] = overrides
    save(cfg)
    return True


def coerce(key: str, raw) -> object:
    """Coerce a raw (usually CLI string) value to the right type for `key`."""
    if isinstance(raw, str):
        s = raw.strip()
        if key in _BOOL_KEYS:
            low = s.lower()
            if low in _TRUTHY:
                return True
            if low in _FALSY:
                return False
            raise ValueError(f"{key} expects true/false, got {raw!r}")
        if key in _INT_KEYS:
            return int(s)
        if key == "voice" and s.lower() in {"", "null", "none"}:
            return None
        return s
    return raw


def set_value(key: str, raw) -> object:
    """Set one config key (coerced) in the file, ignoring env overrides. Returns value."""
    if key not in DEFAULTS:
        raise KeyError(key)
    value = coerce(key, raw)
    cfg = _load_file()
    cfg[key] = value
    save(cfg)
    return value
