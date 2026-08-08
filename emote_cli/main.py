"""emote CLI: argparse surface, subcommand wiring, default speak path (args or stdin)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from . import __version__
from . import config as config_mod
from . import logo as logo_mod
from . import tts

MODES = ["verbose", "summarised", "important", "warnings", "code"]
EMOTIONS = ["auto", "neutral", "happy", "sad", "calm", "excited"]
SUBCOMMANDS = {
    "hook", "install-hooks", "uninstall-hooks", "doctor", "config", "here",
    "logo", "on", "off",
}
CONFIG_KEYS = ("mode", "voice", "interrupt", "enabled")  # settable via `emote config`


class _Parser(argparse.ArgumentParser):
    """ArgumentParser whose usage errors exit 1 (contract), never 2."""

    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(1)


def _extract(text: str, mode: str, max_sentences: int) -> list[dict]:
    """Lazy extract.extract; graceful fallback while the module is being built."""
    try:
        from . import extract
    except ImportError:
        print("emote: extract module not yet built — speaking text as-is",
              file=sys.stderr)
        return [{"text": text, "kind": "prose"}]
    return extract.extract(text, mode, max_sentences)


def _classify(text: str) -> tuple[str, str]:
    """Lazy sentiment.classify; neutral fallback while the module is being built."""
    try:
        from . import sentiment
    except ImportError:
        return ("neutral", "sentiment module not yet built")
    return sentiment.classify(text)


def _speak_parser() -> _Parser:
    p = _Parser(
        prog="emote",
        description="Speak text aloud with emotional tone (emote-chat TTS).",
        epilog="Subcommands: hook, install-hooks, uninstall-hooks, doctor, "
               "config, here, logo, on, off",
    )
    p.add_argument("text", nargs="*", metavar="TEXT",
                   help="text to speak (or pipe it on stdin)")
    p.add_argument("--mode", choices=MODES, help="extraction mode (default: config)")
    p.add_argument("--emotion", choices=EMOTIONS,
                   help="pin an emotion, or 'auto' for the sentiment classifier")
    p.add_argument("--voice", help="pin a single voice (bypasses emotion bank)")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="print '[emotion] text' lines instead of playing audio")
    p.add_argument("--digest", choices=["llm"], help="reserved (v1 stub)")
    p.add_argument("--version", action="version", version=f"emote {__version__}")
    return p


def _cmd_speak(argv: list[str]) -> int:
    parser = _speak_parser()
    args = parser.parse_args(argv)
    cfg = config_mod.load()

    text = " ".join(args.text).strip()
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
    if not text:
        parser.error("nothing to speak — pass TEXT or pipe stdin")

    if args.digest == "llm":
        print("emote: --digest llm is coming soon", file=sys.stderr)

    mode = args.mode or cfg["mode"]
    emotion_setting = args.emotion or cfg.get("emotion") or "auto"
    if args.voice is not None:
        cfg = {**cfg, "voice": args.voice}

    utterances = _extract(text, mode, cfg.get("max_sentences", 3))
    for utt in utterances:
        if emotion_setting == "auto":
            utt["emotion"], _reason = _classify(utt.get("text", ""))
        else:
            utt["emotion"] = emotion_setting

    try:
        tts.speak(utterances, cfg, quiet=args.quiet)
    except tts.ServerUnreachable as err:
        print(f"emote: {err}", file=sys.stderr)
        return 2
    except tts.TtsError as err:
        print(f"emote: {err}", file=sys.stderr)
        return 2
    return 0


def _cmd_hook(argv: list[str]) -> int:
    """Hook entrypoints ALWAYS exit 0 — a broken speaker must never fail a session."""
    try:
        parser = _Parser(prog="emote hook")
        parser.add_argument("kind", choices=["stop", "notification"])
        # install-hooks bakes "--mode <mode>" into the settings.json command.
        parser.add_argument("--mode", choices=MODES, default=None)
        args = parser.parse_args(argv)
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except ValueError:
            payload = {}
        cfg = config_mod.load()
        # Hook enabled gate: any OFF wins (config file AND EMOTE_ENABLED must
        # both permit). Dir overrides are applied later, inside run_hook.
        cfg["enabled"] = config_mod.hook_enabled()
        if args.mode:  # baked --mode beats EMOTE_MODE/config; dir override beats it
            cfg["mode"] = args.mode
        from . import hooks
        hooks.run_hook(args.kind, payload, cfg)
    except SystemExit:
        pass
    except Exception as err:
        print(f"emote hook: {err}", file=sys.stderr)
    return 0


def _cmd_install_hooks(argv: list[str]) -> int:
    parser = _Parser(prog="emote install-hooks")
    parser.add_argument("--scope", choices=["user", "project"], default="user")
    parser.add_argument("--mode", choices=MODES)
    args = parser.parse_args(argv)
    try:
        from . import hooks
    except ImportError:
        print("emote: hooks module not yet built", file=sys.stderr)
        return 1
    # Bake --mode into the installed command ONLY when passed explicitly;
    # otherwise the command is plain `... hook stop` and mode resolves at
    # fire time (dir override > baked > EMOTE_MODE > config > "summarised").
    print(hooks.install(args.scope, args.mode))
    return 0


def _cmd_uninstall_hooks(argv: list[str]) -> int:
    parser = _Parser(prog="emote uninstall-hooks")
    parser.add_argument("--scope", choices=["user", "project"], default="user")
    args = parser.parse_args(argv)
    try:
        from . import hooks
    except ImportError:
        print("emote: hooks module not yet built", file=sys.stderr)
        return 1
    print(hooks.uninstall(args.scope))
    return 0


def _cmd_doctor(_argv: list[str]) -> int:
    print(logo_mod.render(logo_mod.should_color()))
    print()
    cfg = config_mod.load()

    server_up = tts.health(cfg["server"])
    print(f"  server     {'ok — ' + cfg['server'] if server_up else 'DOWN'}")
    if not server_up:
        print(f"             {tts.SERVER_HELP}")

    afplay = shutil.which("afplay")
    print(f"  afplay     {'ok — ' + afplay if afplay else 'NOT FOUND'}")

    try:
        from . import hooks
        print(f"  hooks      {hooks.status()}")
    except ImportError:
        print("  hooks      (hooks module not yet built)")
    except Exception as err:
        print(f"  hooks      error: {err}")

    overrides = cfg.get("dir_overrides") or {}
    if overrides:
        cwd = os.path.realpath(os.getcwd())
        matched, _ov = config_mod.match_dir_override(overrides, cwd)
        prefix = "  overrides  "
        for path, override in overrides.items():
            parts = []
            if "enabled" in override:
                parts.append(f"enabled={json.dumps(override['enabled'])}")
            if "mode" in override:
                parts.append(f"mode={override['mode']}")
            desc = " ".join(parts) or "(empty)"
            marker = "   <- applies here" if path == matched else ""
            print(f"{prefix}{path}: {desc}{marker}")
            prefix = " " * 13
    else:
        print("  overrides  (none)")

    print(f"  enabled    {cfg['enabled']}   mode: {cfg['mode']}   "
          f"voice: {cfg['voice'] or 'emotion bank'}")
    print(f"  config     {config_mod.config_path()}")

    if server_up and afplay and cfg["enabled"]:
        print("\n  speaking a test line…")
        try:
            tts.speak([{"text": "Emote is up and running", "emotion": "happy"}], cfg)
        except tts.TtsError as err:
            print(f"  test line failed: {err}", file=sys.stderr)
    return 0 if server_up else 2


def _cmd_config(argv: list[str]) -> int:
    cfg = config_mod.load()
    if not argv:
        print(f"# {config_mod.config_path()}")
        print(json.dumps(cfg, indent=2))
        return 0
    key = argv[0]
    if key not in CONFIG_KEYS:
        print(f"emote: unknown config key {key!r} (settable: {', '.join(CONFIG_KEYS)})",
              file=sys.stderr)
        return 1
    if len(argv) == 1:
        print(json.dumps(cfg[key]))
        return 0
    value = argv[1]
    if key == "mode" and value not in MODES:
        print(f"emote: mode must be one of {', '.join(MODES)}", file=sys.stderr)
        return 1
    try:
        new = config_mod.set_value(key, value)
    except ValueError as err:
        print(f"emote: {err}", file=sys.stderr)
        return 1
    print(f"{key} = {json.dumps(new)}")
    return 0


HERE_NOTE = "(applies to Claude Code hook events only)"


def _cmd_here(argv: list[str]) -> int:
    """`emote here` — per-directory override for HOOK events, keyed by the
    symlink-resolved cwd. Explicit CLI speak invocations always speak."""
    cwd = os.path.realpath(os.getcwd())
    if not argv:
        overrides = config_mod.load().get("dir_overrides") or {}
        matched, override = config_mod.match_dir_override(overrides, cwd)
        if matched is None:
            print(f"no directory override for {cwd}")
            return 0
        print(f"override for {cwd} (registered at {matched}):")
        if "enabled" in override:
            print(f"  enabled = {json.dumps(override['enabled'])}")
        if "mode" in override:
            print(f"  mode = {json.dumps(override['mode'])}")
        return 0
    action = argv[0]
    if action in ("on", "off") and len(argv) == 1:
        value = action == "on"
        config_mod.update_dir_override(cwd, {"enabled": value})
        print(f"enabled = {json.dumps(value)} for {cwd}")
        print(HERE_NOTE)
        return 0
    if action == "mode":
        if len(argv) != 2 or argv[1] not in MODES:
            print(f"emote: here mode expects one of {', '.join(MODES)}",
                  file=sys.stderr)
            return 1
        config_mod.update_dir_override(cwd, {"mode": argv[1]})
        print(f"mode = {json.dumps(argv[1])} for {cwd}")
        print(HERE_NOTE)
        return 0
    if action == "clear" and len(argv) == 1:
        if config_mod.clear_dir_override(cwd):
            print(f"cleared override for {cwd}")
        else:
            print(f"no override registered at {cwd}")
        return 0
    print("usage: emote here [on|off|mode <mode>|clear]", file=sys.stderr)
    print(f"emote: error: unrecognized arguments: {' '.join(argv)}",
          file=sys.stderr)
    return 1


def _cmd_toggle(enabled: bool) -> int:
    config_mod.set_value("enabled", enabled)
    print(f"emote is {'on' if enabled else 'off'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in SUBCOMMANDS:
        cmd, rest = argv[0], argv[1:]
        if cmd == "hook":
            return _cmd_hook(rest)
        if cmd == "install-hooks":
            return _cmd_install_hooks(rest)
        if cmd == "uninstall-hooks":
            return _cmd_uninstall_hooks(rest)
        if cmd == "doctor":
            return _cmd_doctor(rest)
        if cmd == "config":
            return _cmd_config(rest)
        if cmd == "here":
            return _cmd_here(rest)
        if cmd == "logo":
            print(logo_mod.render(logo_mod.should_color()))
            return 0
        if cmd == "on":
            return _cmd_toggle(True)
        if cmd == "off":
            return _cmd_toggle(False)
    return _cmd_speak(argv)


if __name__ == "__main__":
    sys.exit(main())
