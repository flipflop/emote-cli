"""Claude Code hook entrypoints + install/uninstall into settings.json.

Two halves:

* ``run_hook(kind, stdin_json, config)`` — the runtime side, invoked by
  ``emote hook stop`` / ``emote hook notification`` with Claude Code's hook
  JSON already parsed from stdin.  It must NEVER raise and ALWAYS return 0:
  a broken speaker must never fail a Claude session.

* ``install(scope, mode)`` / ``uninstall(scope)`` / ``status()`` — manage the
  ``hooks`` section of ``~/.claude/settings.json`` (user scope) or
  ``.claude/settings.json`` (project scope), merging non-destructively.

Transcript shape (verified against real transcripts under
``~/.claude/projects/*/``): each line is a JSON object; assistant entries have
``message.role == "assistant"`` and ``message.content`` as a list of blocks
(``text`` / ``thinking`` / ``tool_use``).  A single assistant turn is split
across SEVERAL consecutive lines — one content block per line — all sharing
the same ``message.id``, so the "last assistant message" is the concatenation
of the ``text`` blocks of every entry carrying the final assistant id.

Settings hook schema (verified against Claude Code's bundled hook docs and
plugin hooks.json files)::

    {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "..."}]}],
               "Notification": [{"hooks": [{"type": "command", "command": "..."}]}]}}

Imports of sibling modules (extract, sentiment, tts) are lazy and guarded so
hooks stay functional (silently degraded) even if a sibling is broken.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

# Marker present in every command we install; uninstall removes only entries
# whose command contains it.
MARKER = "emote hook"

LOG_MAX_BYTES = 200 * 1024
HOOK_EVENTS = ("Stop", "Notification")

# Notification messages are spoken "briefly" — hard cap on what we pass on.
NOTIFICATION_MAX_CHARS = 240


# ---------------------------------------------------------------------------
# Logging (one line per event, ring-truncated at 200 KB)
# ---------------------------------------------------------------------------

def _log_path() -> Path:
    return Path("~/.config/emote/emote.log").expanduser()


def _log(line: str) -> None:
    """Append one line to the emote log; never raises."""
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {line}\n")
        if path.stat().st_size > LOG_MAX_BYTES:
            # Ring truncation: keep the newest half, aligned to a line start.
            data = path.read_bytes()[-(LOG_MAX_BYTES // 2):]
            cut = data.find(b"\n")
            if cut != -1:
                data = data[cut + 1:]
            path.write_bytes(data)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Transcript reading
# ---------------------------------------------------------------------------

def _join_text_blocks(content) -> str:
    """Join the text of blocks with type == "text"; tolerate odd shapes."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text)
    return "\n\n".join(parts)


def _last_assistant_text(transcript_path: str) -> str:
    """Return the text of the last assistant message in a Claude Code
    transcript JSONL file.

    A single assistant turn spans multiple lines (one content block each)
    sharing ``message.id``, so text is accumulated per id and the last id
    that produced any text wins (a trailing id whose blocks are all
    tool_use/thinking falls back to the previous one).
    """
    order: list = []          # message ids in order of first appearance
    texts: dict = {}          # id -> list of text fragments
    counter = 0

    with open(transcript_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            msg_id = msg.get("id")
            if not msg_id:  # synthesise an id so entries without one still work
                counter += 1
                msg_id = f"_anon_{counter}"
            if msg_id not in texts:
                texts[msg_id] = []
                order.append(msg_id)
            fragment = _join_text_blocks(msg.get("content"))
            if fragment.strip():
                texts[msg_id].append(fragment)

    for msg_id in reversed(order):
        joined = "\n\n".join(texts[msg_id]).strip()
        if joined:
            return joined
    return ""


# ---------------------------------------------------------------------------
# Lazy bridges to sibling modules (written in parallel; degrade gracefully)
# ---------------------------------------------------------------------------

def _extract(text: str, mode: str, config: dict) -> list:
    """extract.py bridge: text -> list[Utterance]; falls back to one prose
    utterance if extract is unavailable or misbehaves."""
    fallback = [{"text": text, "kind": "prose"}]
    try:
        from emote_cli import extract as _ex
        fn = getattr(_ex, "extract", None)
        if fn is None:
            return fallback
        for args, kwargs in (
            ((text, mode), {}),
            ((text,), {"mode": mode}),
            ((text, mode, config), {}),
            ((text,), {}),
        ):
            try:
                result = fn(*args, **kwargs)
            except TypeError:
                continue
            return list(result) if result else fallback
        return fallback
    except Exception:
        return fallback


def _classify(text: str):
    """sentiment.py bridge: text -> (emotion, reason); neutral on any failure."""
    try:
        from emote_cli import sentiment
        emotion, reason = sentiment.classify(text)
        return (emotion or "neutral"), reason
    except Exception:
        return "neutral", "sentiment unavailable"


def _speak(utterances: list, emotion: str, config: dict) -> None:
    """tts.py bridge.  Respects quiet mode via config without touching tts at
    all (so --quiet works even with no server and no tts module).  Tests patch
    this function."""
    for utt in utterances:
        if isinstance(utt, dict):
            utt.setdefault("emotion", emotion)
    if config.get("quiet"):
        for utt in utterances:
            text = utt.get("text", "") if isinstance(utt, dict) else str(utt)
            print(text)
        return
    import inspect
    from emote_cli import tts
    fn = tts.speak
    kwargs = {}
    try:
        params = inspect.signature(fn).parameters
        if "emotion" in params:
            kwargs["emotion"] = emotion
        if "config" in params:
            kwargs["config"] = config
        if "voice" in params and config.get("voice"):
            kwargs["voice"] = config.get("voice")
    except (TypeError, ValueError):
        pass
    fn(utterances, **kwargs)


# ---------------------------------------------------------------------------
# Hook runtime
# ---------------------------------------------------------------------------

def _apply_dir_override(kind: str, stdin_json: dict, config: dict) -> None:
    """Per-directory override (HOOK events only): the hook payload's ``cwd``
    field is matched against config ``dir_overrides`` (longest path-prefix
    match on path components).  A missing/absent ``cwd`` or no match leaves
    the config untouched.  Precedence: an override's mode beats everything
    (baked --mode, EMOTE_MODE, config file); for enabled, any OFF wins."""
    overrides = config.get("dir_overrides")
    cwd = stdin_json.get("cwd")
    if not overrides or not isinstance(cwd, str) or not cwd:
        return
    try:
        from emote_cli import config as config_mod
        resolved = os.path.realpath(cwd)
        matched, override = config_mod.match_dir_override(overrides, resolved)
    except Exception:
        return
    if not matched:
        return
    if isinstance(override.get("enabled"), bool):
        config["enabled"] = bool(config.get("enabled", True)) and override["enabled"]
    if override.get("mode"):
        config["mode"] = override["mode"]
    _log(f"hook {kind}: dir override {matched} -> "
         f"enabled={config.get('enabled', True)} mode={config.get('mode')}")


def run_hook(kind: str, stdin_json: dict, config: dict) -> int:
    """Entry point for ``emote hook <kind>``.  Always returns 0."""
    try:
        if not isinstance(stdin_json, dict):
            stdin_json = {}
        config = dict(config)
        _apply_dir_override(kind, stdin_json, config)
        if kind == "stop":
            _run_stop(stdin_json, config)
        elif kind == "notification":
            _run_notification(stdin_json, config)
        else:
            _log(f"hook {kind}: unknown hook kind, ignored")
    except Exception as exc:  # noqa: BLE001 — a hook must never fail the session
        _log(f"hook {kind}: error: {type(exc).__name__}: {exc}")
    return 0


def _run_stop(stdin_json: dict, config: dict) -> None:
    if stdin_json.get("stop_hook_active"):
        _log("hook stop: skipped (stop_hook_active loop guard)")
        return
    if not config.get("enabled", True):
        return
    transcript_path = stdin_json.get("transcript_path")
    if not transcript_path or not os.path.exists(transcript_path):
        _log(f"hook stop: no transcript at {transcript_path!r}")
        return
    text = _last_assistant_text(transcript_path)
    if not text:
        _log("hook stop: no assistant text found in transcript")
        return
    mode = config.get("mode", "summarised")
    utterances = _extract(text, mode, config)
    if not utterances:
        _log(f"hook stop: mode {mode} produced nothing to say")
        return
    emotion_cfg = config.get("emotion", "auto")
    if emotion_cfg in (None, "", "auto"):
        emotion, reason = _classify(text)
    else:
        emotion, reason = emotion_cfg, "pinned by config"
    _speak(utterances, emotion, config)
    _log(
        f"hook stop: spoke {len(utterances)} utterance(s) "
        f"mode={mode} emotion={emotion} ({reason})"
    )


def _run_notification(stdin_json: dict, config: dict) -> None:
    if not config.get("enabled", True):
        return
    message = stdin_json.get("message")
    if not isinstance(message, str) or not message.strip():
        _log("hook notification: empty message, nothing to say")
        return
    brief = " ".join(message.split())
    if len(brief) > NOTIFICATION_MAX_CHARS:
        brief = brief[: NOTIFICATION_MAX_CHARS - 1].rstrip() + "…"
    _speak([{"text": brief, "kind": "prose"}], "calm", config)
    _log(f"hook notification: spoke {len(brief)} chars (calm)")


# ---------------------------------------------------------------------------
# settings.json install / uninstall / status
# ---------------------------------------------------------------------------

def _settings_path(scope: str) -> Path:
    if scope == "user":
        return Path("~/.claude/settings.json").expanduser()
    if scope == "project":
        return Path.cwd() / ".claude" / "settings.json"
    raise ValueError(f"unknown scope {scope!r} (expected 'user' or 'project')")


def _emote_command() -> str:
    """Absolute path to the ``emote`` launcher next to this package."""
    launcher = Path(__file__).resolve().parent.parent / "emote"
    return str(launcher)


def _quote(path: str) -> str:
    return f'"{path}"' if " " in path else path


def _read_settings(path: Path):
    """Return (data, error).  Missing file -> ({}, None); unparseable file ->
    (None, message) so callers refuse to clobber it."""
    if not path.exists():
        return {}, None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError:
        return None, f"{path} exists but is not valid JSON — left untouched."
    if not isinstance(data, dict):
        return None, f"{path} is not a JSON object — left untouched."
    return data, None


def _write_settings(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def _strip_emote_entries(matcher_groups: list) -> int:
    """Remove emote commands from a list of matcher groups, in place.
    Returns how many commands were removed; drops groups left empty."""
    removed = 0
    kept_groups = []
    for group in matcher_groups:
        if not isinstance(group, dict):
            kept_groups.append(group)
            continue
        inner = group.get("hooks")
        if isinstance(inner, list):
            kept_inner = []
            for hook in inner:
                if (
                    isinstance(hook, dict)
                    and isinstance(hook.get("command"), str)
                    and MARKER in hook["command"]
                ):
                    removed += 1
                else:
                    kept_inner.append(hook)
            group["hooks"] = kept_inner
            if not kept_inner:
                continue  # drop the now-empty group
        kept_groups.append(group)
    matcher_groups[:] = kept_groups
    return removed


def install(scope: str, mode: str | None = None) -> str:
    """Merge emote's Stop + Notification hooks into settings.json.

    Non-destructive and idempotent: unrelated keys and other hooks are
    preserved; any previous emote entries are replaced, not duplicated.
    """
    path = _settings_path(scope)
    data, error = _read_settings(path)
    if error:
        return f"Cannot install hooks: {error}"

    emote = _quote(_emote_command())
    mode_suffix = f" --mode {mode}" if mode else ""
    commands = {
        "Stop": f"{emote} hook stop{mode_suffix}",
        "Notification": f"{emote} hook notification",
    }

    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return f"Cannot install hooks: {path} has a non-object 'hooks' key — left untouched."

    for event, command in commands.items():
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            return (
                f"Cannot install hooks: {path} has a non-list hooks.{event} "
                "— left untouched."
            )
        _strip_emote_entries(groups)  # replace any previous emote entry
        groups.append({"hooks": [{"type": "command", "command": command}]})

    _write_settings(path, data)
    mode_note = f" (mode: {mode})" if mode else ""
    return (
        f"Installed emote hooks (Stop, Notification) into {path}{mode_note}.\n"
        "Claude Code will speak responses at the end of each turn. "
        "Run 'emote uninstall-hooks' to remove."
    )


def uninstall(scope: str) -> str:
    """Remove only hook commands containing the marker string 'emote hook'."""
    path = _settings_path(scope)
    if not path.exists():
        return f"No settings file at {path} — nothing to uninstall."
    data, error = _read_settings(path)
    if error:
        return f"Cannot uninstall hooks: {error}"

    hooks = data.get("hooks")
    removed = 0
    if isinstance(hooks, dict):
        for event in list(hooks):
            groups = hooks[event]
            if isinstance(groups, list):
                removed += _strip_emote_entries(groups)
                if not groups:
                    del hooks[event]
        if not hooks:
            del data["hooks"]

    if removed:
        _write_settings(path, data)
        return f"Removed {removed} emote hook(s) from {path}. Other hooks left intact."
    return f"No emote hooks found in {path} — nothing removed."


def _installed_events(path: Path) -> list:
    data, error = _read_settings(path)
    if error or not data:
        return []
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return []
    events = []
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            for hook in group.get("hooks") or []:
                if (
                    isinstance(hook, dict)
                    and isinstance(hook.get("command"), str)
                    and MARKER in hook["command"]
                ):
                    events.append(event)
                    break
            else:
                continue
            break
    return events


def status() -> str:
    """One line per scope: which emote hooks are installed where."""
    lines = []
    for scope in ("user", "project"):
        path = _settings_path(scope)
        events = _installed_events(path)
        if events:
            lines.append(f"{scope:8s} {path}: {', '.join(sorted(events))}")
        else:
            lines.append(f"{scope:8s} {path}: not installed")
    return "\n".join(lines)
