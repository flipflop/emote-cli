"""Tests for emote_cli.hooks — settings.json install/uninstall and the
Stop / Notification hook runtime.

No network, no audio: tts is never touched (the _speak bridge is patched, and
quiet mode short-circuits before any tts import).  Uses a temp HOME so the
real ~/.claude and ~/.config are never modified.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from emote_cli import hooks


def _base_config(**overrides):
    config = {
        "mode": "summarised",
        "voice": None,
        "emotion": "auto",
        "interrupt": True,
        "enabled": True,
        "server": "http://localhost:8123",
        "max_sentences": 3,
    }
    config.update(overrides)
    return config


class TempHomeTestCase(unittest.TestCase):
    """Isolate HOME and cwd in a temp directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self.project = Path(self._tmp.name) / "project"
        self.home.mkdir()
        self.project.mkdir()
        self._old_home = os.environ.get("HOME")
        self._old_cwd = os.getcwd()
        os.environ["HOME"] = str(self.home)
        os.chdir(self.project)

    def tearDown(self):
        os.chdir(self._old_cwd)
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def settings_path(self, scope="user"):
        if scope == "user":
            return self.home / ".claude" / "settings.json"
        return self.project / ".claude" / "settings.json"

    def read_settings(self, scope="user"):
        with open(self.settings_path(scope), encoding="utf-8") as fh:
            return json.load(fh)

    def write_settings(self, data, scope="user"):
        path = self.settings_path(scope)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    @staticmethod
    def emote_commands(data, event):
        """All emote hook commands registered for an event."""
        found = []
        for group in data.get("hooks", {}).get(event, []):
            for hook in group.get("hooks", []):
                if hooks.MARKER in hook.get("command", ""):
                    found.append(hook["command"])
        return found


# ---------------------------------------------------------------------------
# install / uninstall / status
# ---------------------------------------------------------------------------

class TestInstall(TempHomeTestCase):
    def test_install_creates_settings_with_both_events(self):
        summary = hooks.install("user")
        self.assertIn("Stop", summary)
        data = self.read_settings("user")
        stop = self.emote_commands(data, "Stop")
        notif = self.emote_commands(data, "Notification")
        self.assertEqual(len(stop), 1)
        self.assertEqual(len(notif), 1)
        self.assertIn("emote hook stop", stop[0])
        self.assertIn("emote hook notification", notif[0])
        # Command must reference the launcher by absolute path.
        self.assertTrue(stop[0].lstrip('"').startswith("/"))

    def test_install_schema_shape(self):
        hooks.install("user")
        data = self.read_settings("user")
        group = data["hooks"]["Stop"][0]
        self.assertEqual(list(group.keys()), ["hooks"])
        entry = group["hooks"][0]
        self.assertEqual(entry["type"], "command")
        self.assertIn("emote hook stop", entry["command"])

    def test_install_preserves_unrelated_keys_and_other_hooks(self):
        existing = {
            "model": "claude-fable-5[1m]",
            "theme": "dark",
            "hooks": {
                "Stop": [
                    {"hooks": [{"type": "command", "command": "say done"}]}
                ],
                "PostToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [{"type": "command", "command": "log-it.sh"}],
                    }
                ],
            },
        }
        self.write_settings(existing)
        hooks.install("user")
        data = self.read_settings("user")
        self.assertEqual(data["model"], "claude-fable-5[1m]")
        self.assertEqual(data["theme"], "dark")
        # Foreign Stop hook still present alongside ours.
        commands = [
            h["command"]
            for g in data["hooks"]["Stop"]
            for h in g["hooks"]
        ]
        self.assertIn("say done", commands)
        self.assertEqual(len(self.emote_commands(data, "Stop")), 1)
        # Unrelated event untouched.
        self.assertEqual(
            data["hooks"]["PostToolUse"][0]["hooks"][0]["command"], "log-it.sh"
        )

    def test_install_twice_is_idempotent(self):
        hooks.install("user")
        first = self.read_settings("user")
        hooks.install("user")
        second = self.read_settings("user")
        self.assertEqual(first, second)
        self.assertEqual(len(self.emote_commands(second, "Stop")), 1)
        self.assertEqual(len(self.emote_commands(second, "Notification")), 1)

    def test_install_with_mode_flag(self):
        hooks.install("user", mode="warnings")
        stop = self.emote_commands(self.read_settings("user"), "Stop")[0]
        self.assertIn("--mode warnings", stop)
        # Re-install without mode replaces (not duplicates) the entry.
        hooks.install("user")
        stop = self.emote_commands(self.read_settings("user"), "Stop")
        self.assertEqual(len(stop), 1)
        self.assertNotIn("--mode", stop[0])

    def test_install_project_scope(self):
        hooks.install("project")
        self.assertTrue(self.settings_path("project").exists())
        self.assertFalse(self.settings_path("user").exists())
        data = self.read_settings("project")
        self.assertEqual(len(self.emote_commands(data, "Stop")), 1)

    def test_install_refuses_to_clobber_invalid_json(self):
        path = self.settings_path("user")
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        summary = hooks.install("user")
        self.assertIn("not valid JSON", summary)
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")


class TestUninstall(TempHomeTestCase):
    def test_uninstall_removes_only_emote(self):
        self.write_settings(
            {
                "theme": "dark",
                "hooks": {
                    "Stop": [
                        {"hooks": [{"type": "command", "command": "say done"}]}
                    ]
                },
            }
        )
        hooks.install("user")
        summary = hooks.uninstall("user")
        self.assertIn("Removed 2", summary)
        data = self.read_settings("user")
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(self.emote_commands(data, "Stop"), [])
        self.assertEqual(self.emote_commands(data, "Notification"), [])
        # The foreign hook survives; the emptied Notification list is gone.
        self.assertEqual(
            data["hooks"]["Stop"][0]["hooks"][0]["command"], "say done"
        )
        self.assertNotIn("Notification", data["hooks"])

    def test_uninstall_round_trip_restores_original(self):
        original = {"model": "opus", "hooks": {"PreToolUse": []}}
        self.write_settings(original)
        hooks.install("user")
        hooks.uninstall("user")
        data = self.read_settings("user")
        self.assertEqual(data["model"], "opus")
        self.assertNotIn("Stop", data.get("hooks", {}))
        self.assertNotIn("Notification", data.get("hooks", {}))

    def test_uninstall_missing_file(self):
        summary = hooks.uninstall("user")
        self.assertIn("nothing to uninstall", summary)

    def test_uninstall_when_not_installed(self):
        self.write_settings({"theme": "dark"})
        summary = hooks.uninstall("user")
        self.assertIn("nothing removed", summary.lower())
        self.assertEqual(self.read_settings("user"), {"theme": "dark"})


class TestStatus(TempHomeTestCase):
    def test_status_reports_both_scopes(self):
        report = hooks.status()
        self.assertEqual(report.count("not installed"), 2)
        hooks.install("user")
        report = hooks.status()
        self.assertIn("Notification, Stop", report)
        self.assertEqual(report.count("not installed"), 1)
        hooks.install("project")
        self.assertNotIn("not installed", hooks.status())


# ---------------------------------------------------------------------------
# Hook runtime: stop
# ---------------------------------------------------------------------------

def _entry(role, content, msg_id=None):
    message = {"role": role, "content": content}
    if msg_id:
        message["id"] = msg_id
    return json.dumps(
        {"type": role if role == "assistant" else "user", "message": message}
    )


class StopHookTestCase(TempHomeTestCase):
    """Common scaffolding: synthetic transcript + patched bridges."""

    def setUp(self):
        super().setUp()
        self.speak = mock.Mock()
        patches = [
            mock.patch.object(hooks, "_speak", self.speak),
            mock.patch.object(
                hooks,
                "_extract",
                lambda text, mode, config: [{"text": text, "kind": "prose"}],
            ),
            mock.patch.object(hooks, "_classify", lambda text: ("happy", "test")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def make_transcript(self, lines):
        path = self.project / "transcript.jsonl"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def multi_turn_transcript(self):
        """A realistic multi-turn transcript: one assistant turn is split
        across several JSONL lines (one content block each, same message.id),
        with thinking and tool_use blocks mixed in."""
        return self.make_transcript(
            [
                _entry("user", "run the tests"),
                _entry("assistant", [{"type": "thinking", "thinking": "hmm"}], "m1"),
                _entry("assistant", [{"type": "text", "text": "Old reply."}], "m1"),
                _entry(
                    "assistant",
                    [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}],
                    "m1",
                ),
                _entry("user", [{"type": "tool_result", "tool_use_id": "t1"}]),
                _entry("assistant", [{"type": "thinking", "thinking": "ok"}], "m2"),
                _entry(
                    "assistant",
                    [{"type": "text", "text": "All tests pass."}],
                    "m2",
                ),
                _entry(
                    "assistant",
                    [{"type": "text", "text": "Ship it."}],
                    "m2",
                ),
            ]
        )

    def spoken_text(self):
        utterances = self.speak.call_args.args[0]
        return "\n\n".join(u["text"] for u in utterances)


class TestStopHook(StopHookTestCase):
    def test_speaks_last_assistant_message_joined(self):
        stdin = {"transcript_path": self.multi_turn_transcript()}
        rc = hooks.run_hook("stop", stdin, _base_config())
        self.assertEqual(rc, 0)
        self.speak.assert_called_once()
        self.assertEqual(self.spoken_text(), "All tests pass.\n\nShip it.")
        self.assertNotIn("Old reply", self.spoken_text())
        # emotion from the (patched) classifier
        self.assertEqual(self.speak.call_args.args[1], "happy")

    def test_trailing_tool_use_only_turn_falls_back(self):
        path = self.make_transcript(
            [
                _entry("assistant", [{"type": "text", "text": "Real answer."}], "m1"),
                _entry(
                    "assistant",
                    [{"type": "tool_use", "id": "t9", "name": "Bash", "input": {}}],
                    "m2",
                ),
            ]
        )
        hooks.run_hook("stop", {"transcript_path": path}, _base_config())
        self.assertEqual(self.spoken_text(), "Real answer.")

    def test_pinned_emotion_bypasses_classifier(self):
        stdin = {"transcript_path": self.multi_turn_transcript()}
        hooks.run_hook("stop", stdin, _base_config(emotion="sad"))
        self.assertEqual(self.speak.call_args.args[1], "sad")

    def test_loop_guard(self):
        stdin = {
            "transcript_path": self.multi_turn_transcript(),
            "stop_hook_active": True,
        }
        rc = hooks.run_hook("stop", stdin, _base_config())
        self.assertEqual(rc, 0)
        self.speak.assert_not_called()

    def test_disabled_config(self):
        stdin = {"transcript_path": self.multi_turn_transcript()}
        rc = hooks.run_hook("stop", stdin, _base_config(enabled=False))
        self.assertEqual(rc, 0)
        self.speak.assert_not_called()

    def test_missing_transcript_returns_zero(self):
        rc = hooks.run_hook(
            "stop", {"transcript_path": "/nope/nowhere.jsonl"}, _base_config()
        )
        self.assertEqual(rc, 0)
        self.speak.assert_not_called()

    def test_no_transcript_path_returns_zero(self):
        self.assertEqual(hooks.run_hook("stop", {}, _base_config()), 0)
        self.speak.assert_not_called()

    def test_garbage_lines_are_skipped(self):
        path = self.make_transcript(
            [
                "not json at all",
                '{"half": true',
                '"just a string"',
                _entry("assistant", [{"type": "text", "text": "Survived."}], "m1"),
                "",
            ]
        )
        hooks.run_hook("stop", {"transcript_path": path}, _base_config())
        self.assertEqual(self.spoken_text(), "Survived.")

    def test_speak_failure_still_returns_zero(self):
        self.speak.side_effect = RuntimeError("no speakers")
        stdin = {"transcript_path": self.multi_turn_transcript()}
        self.assertEqual(hooks.run_hook("stop", stdin, _base_config()), 0)

    def test_unknown_kind_returns_zero(self):
        self.assertEqual(hooks.run_hook("wibble", {}, _base_config()), 0)
        self.speak.assert_not_called()


class TestDirOverrides(StopHookTestCase):
    """Per-directory overrides applied from the hook payload's `cwd` field.
    Hook events only; longest component-prefix match; any OFF wins."""

    def setUp(self):
        super().setUp()
        self.modes_seen = []
        patcher = mock.patch.object(
            hooks, "_extract",
            lambda text, mode, config: (
                self.modes_seen.append(mode) or [{"text": text, "kind": "prose"}]
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.base = os.path.realpath(str(self.project))

    def stdin(self, cwd=None, **extra):
        payload = {"transcript_path": self.multi_turn_transcript(), **extra}
        if cwd is not None:
            payload["cwd"] = cwd
        return payload

    def test_override_mode_beats_config_mode(self):
        cfg = _base_config(mode="warnings",
                           dir_overrides={self.base: {"mode": "verbose"}})
        hooks.run_hook("stop", self.stdin(cwd=self.base), cfg)
        self.assertEqual(self.modes_seen, ["verbose"])

    def test_override_applies_to_subdirectory(self):
        sub = os.path.join(self.base, "deep", "er")
        cfg = _base_config(dir_overrides={self.base: {"mode": "code"}})
        hooks.run_hook("stop", self.stdin(cwd=sub), cfg)
        self.assertEqual(self.modes_seen, ["code"])

    def test_sibling_name_prefix_does_not_match(self):
        # override on <base>/a must not fire for <base>/ab
        a = os.path.join(self.base, "a")
        cfg = _base_config(mode="summarised",
                           dir_overrides={a: {"mode": "verbose"}})
        hooks.run_hook("stop", self.stdin(cwd=a + "b"), cfg)
        self.assertEqual(self.modes_seen, ["summarised"])

    def test_override_disabled_silences_stop(self):
        cfg = _base_config(dir_overrides={self.base: {"enabled": False}})
        hooks.run_hook("stop", self.stdin(cwd=self.base), cfg)
        self.speak.assert_not_called()

    def test_override_enabled_true_cannot_revive_disabled_config(self):
        cfg = _base_config(enabled=False,
                           dir_overrides={self.base: {"enabled": True}})
        hooks.run_hook("stop", self.stdin(cwd=self.base), cfg)
        self.speak.assert_not_called()

    def test_missing_cwd_means_no_override(self):
        cfg = _base_config(mode="warnings",
                           dir_overrides={self.base: {"enabled": False,
                                                      "mode": "verbose"}})
        hooks.run_hook("stop", self.stdin(), cfg)
        self.speak.assert_called_once()
        self.assertEqual(self.modes_seen, ["warnings"])

    def test_unmatched_cwd_means_no_override(self):
        cfg = _base_config(dir_overrides={"/nowhere/else": {"enabled": False}})
        hooks.run_hook("stop", self.stdin(cwd=self.base), cfg)
        self.speak.assert_called_once()

    def test_notification_respects_dir_override(self):
        cfg = _base_config(dir_overrides={self.base: {"enabled": False}})
        hooks.run_hook("notification",
                       {"message": "hello", "cwd": self.base}, cfg)
        self.speak.assert_not_called()
        # but an unmatched cwd still speaks
        cfg2 = _base_config(dir_overrides={"/nowhere": {"enabled": False}})
        hooks.run_hook("notification",
                       {"message": "hello", "cwd": self.base}, cfg2)
        self.speak.assert_called_once()

    def test_caller_config_not_mutated(self):
        cfg = _base_config(dir_overrides={self.base: {"mode": "verbose",
                                                      "enabled": False}})
        hooks.run_hook("stop", self.stdin(cwd=self.base), cfg)
        self.assertEqual(cfg["mode"], "summarised")
        self.assertTrue(cfg["enabled"])


class TestQuietMode(TempHomeTestCase):
    def test_quiet_prints_instead_of_tts(self):
        """quiet short-circuits before any tts import, so this passes with no
        server and even before tts.py exists."""
        with contextlib.redirect_stdout(io.StringIO()) as out:
            hooks._speak(
                [{"text": "hello there", "kind": "prose"}],
                "happy",
                _base_config(quiet=True),
            )
        self.assertIn("hello there", out.getvalue())


# ---------------------------------------------------------------------------
# Hook runtime: notification
# ---------------------------------------------------------------------------

class TestNotificationHook(TempHomeTestCase):
    def setUp(self):
        super().setUp()
        self.speak = mock.Mock()
        patcher = mock.patch.object(hooks, "_speak", self.speak)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_speaks_message_calmly(self):
        rc = hooks.run_hook(
            "notification",
            {"message": "Claude needs your permission to run a command"},
            _base_config(),
        )
        self.assertEqual(rc, 0)
        utterances, emotion, _config = self.speak.call_args.args
        self.assertEqual(emotion, "calm")
        self.assertIn("permission", utterances[0]["text"])

    def test_long_message_truncated(self):
        hooks.run_hook(
            "notification", {"message": "blah " * 200}, _base_config()
        )
        text = self.speak.call_args.args[0][0]["text"]
        self.assertLessEqual(len(text), hooks.NOTIFICATION_MAX_CHARS)

    def test_disabled(self):
        rc = hooks.run_hook(
            "notification", {"message": "hi"}, _base_config(enabled=False)
        )
        self.assertEqual(rc, 0)
        self.speak.assert_not_called()

    def test_empty_message(self):
        self.assertEqual(hooks.run_hook("notification", {}, _base_config()), 0)
        self.speak.assert_not_called()


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

class TestLog(TempHomeTestCase):
    def test_log_writes_one_line(self):
        hooks._log("hello log")
        content = hooks._log_path().read_text(encoding="utf-8")
        self.assertEqual(content.count("\n"), 1)
        self.assertIn("hello log", content)

    def test_log_ring_truncates_at_200kb(self):
        line = "x" * 1000
        for _ in range(250):  # ~250 KB
            hooks._log(line)
        size = hooks._log_path().stat().st_size
        self.assertLessEqual(size, hooks.LOG_MAX_BYTES)
        # Newest content survives, and the file still starts at a line boundary.
        text = hooks._log_path().read_text(encoding="utf-8")
        self.assertTrue(text.endswith(line + "\n"))
        self.assertRegex(text.splitlines()[0], r"^\d{4}-")

    def test_log_never_raises_on_unwritable_dir(self):
        with mock.patch.object(
            hooks, "_log_path", return_value=Path("/nonexistent-root/x/y.log")
        ):
            hooks._log("should not raise")


if __name__ == "__main__":
    unittest.main()
