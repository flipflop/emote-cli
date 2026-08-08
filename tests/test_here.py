"""Tests for the `emote here` subcommand, the un-baked install-hooks default,
and the full hook-time precedence chain:

  mode:    dir override > baked --mode > EMOTE_MODE > config file > "summarised"
  enabled: any OFF wins (dir override, EMOTE_ENABLED, config "enabled")

All through the real CLI entrypoints (main.main / main._cmd_hook) with a temp
config dir, temp HOME and synthetic stdin hook payloads.  No network, no audio.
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

from emote_cli import config as config_mod
from emote_cli import hooks, main

_ENV_KEYS = ("EMOTE_CONFIG_DIR", "EMOTE_SERVER", "EMOTE_MODE", "EMOTE_ENABLED",
             "HOME")


class HereTestCase(unittest.TestCase):
    """Temp config dir + temp HOME + temp cwd."""

    def setUp(self):
        self._saved_env = {k: os.environ.get(k) for k in _ENV_KEYS}
        for k in _ENV_KEYS:
            if k != "HOME":
                os.environ.pop(k, None)
        self._tmp = tempfile.TemporaryDirectory(prefix="emote-here-")
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        (base / "cfg").mkdir()
        (base / "home").mkdir()
        self.project = base / "project"
        self.project.mkdir()
        os.environ["EMOTE_CONFIG_DIR"] = str(base / "cfg")
        os.environ["HOME"] = str(base / "home")
        self._old_cwd = os.getcwd()
        os.chdir(self.project)
        self.cwd = os.path.realpath(os.getcwd())

    def tearDown(self):
        os.chdir(self._old_cwd)
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()


# ---------------------------------------------------------------------------
# `emote here` subcommand
# ---------------------------------------------------------------------------

class TestHereSubcommand(HereTestCase):
    def test_here_off_registers_resolved_cwd(self):
        rc, out = self.run_cli(["here", "off"])
        self.assertEqual(rc, 0)
        self.assertIn(f"enabled = false for {self.cwd}", out)
        self.assertIn("hook events only", out)
        self.assertEqual(config_mod.load()["dir_overrides"],
                         {self.cwd: {"enabled": False}})

    def test_here_on_and_mode_merge(self):
        self.run_cli(["here", "off"])
        rc, out = self.run_cli(["here", "mode", "verbose"])
        self.assertEqual(rc, 0)
        self.assertIn(f'mode = "verbose" for {self.cwd}', out)
        rc, _out = self.run_cli(["here", "on"])
        self.assertEqual(rc, 0)
        self.assertEqual(config_mod.load()["dir_overrides"],
                         {self.cwd: {"enabled": True, "mode": "verbose"}})

    def test_here_show_no_override(self):
        rc, out = self.run_cli(["here"])
        self.assertEqual(rc, 0)
        self.assertIn(f"no directory override for {self.cwd}", out)

    def test_here_show_reports_matched_parent(self):
        self.run_cli(["here", "off"])
        self.run_cli(["here", "mode", "important"])
        sub = self.project / "sub" / "dir"
        sub.mkdir(parents=True)
        os.chdir(sub)
        rc, out = self.run_cli(["here"])
        self.assertEqual(rc, 0)
        subcwd = os.path.realpath(str(sub))
        self.assertIn(f"override for {subcwd} (registered at {self.cwd}):", out)
        self.assertIn("enabled = false", out)
        self.assertIn('mode = "important"', out)

    def test_here_clear_is_exact_key_only(self):
        self.run_cli(["here", "off"])
        sub = self.project / "sub"
        sub.mkdir()
        os.chdir(sub)
        rc, out = self.run_cli(["here", "clear"])
        self.assertEqual(rc, 0)
        self.assertIn("no override registered at", out)
        os.chdir(self.project)
        rc, out = self.run_cli(["here", "clear"])
        self.assertEqual(rc, 0)
        self.assertIn(f"cleared override for {self.cwd}", out)
        self.assertEqual(config_mod.load()["dir_overrides"], {})

    def test_here_bad_action_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            rc, _ = self.run_cli(["here", "bogus"])
        self.assertEqual(rc, 1)
        with contextlib.redirect_stderr(io.StringIO()):
            rc, _ = self.run_cli(["here", "mode", "bogus"])
        self.assertEqual(rc, 1)


# ---------------------------------------------------------------------------
# install-hooks no longer bakes --mode unless explicit
# ---------------------------------------------------------------------------

class TestInstallUnbaked(HereTestCase):
    def test_default_install_passes_no_mode(self):
        config_mod.set_value("mode", "verbose")  # must NOT leak into the command
        with mock.patch.object(hooks, "install", return_value="ok") as install:
            rc, _ = self.run_cli(["install-hooks"])
        self.assertEqual(rc, 0)
        install.assert_called_once_with("user", None)

    def test_explicit_mode_is_baked(self):
        with mock.patch.object(hooks, "install", return_value="ok") as install:
            rc, _ = self.run_cli(["install-hooks", "--mode", "warnings"])
        self.assertEqual(rc, 0)
        install.assert_called_once_with("user", "warnings")

    def test_real_install_default_has_no_mode_flag(self):
        rc, _ = self.run_cli(["install-hooks"])
        self.assertEqual(rc, 0)
        settings = json.loads(
            (Path(os.environ["HOME"]) / ".claude" / "settings.json").read_text())
        stop_cmd = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("hook stop", stop_cmd)
        self.assertNotIn("--mode", stop_cmd)


# ---------------------------------------------------------------------------
# Hook-time precedence via the real `emote hook stop` entrypoint
# ---------------------------------------------------------------------------

class TestHookPrecedence(HereTestCase):
    def setUp(self):
        super().setUp()
        self.speak = mock.Mock()
        self.modes_seen = []
        patches = [
            mock.patch.object(hooks, "_speak", self.speak),
            mock.patch.object(
                hooks, "_extract",
                lambda text, mode, config: (
                    self.modes_seen.append(mode)
                    or [{"text": text, "kind": "prose"}])),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        transcript = self.project / "transcript.jsonl"
        transcript.write_text(json.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "id": "m1",
                        "content": [{"type": "text", "text": "Done."}]},
        }) + "\n", encoding="utf-8")
        self.transcript = str(transcript)

    def fire(self, argv=("stop",), cwd=None, env=None):
        payload = {"transcript_path": self.transcript}
        if cwd is not None:
            payload["cwd"] = cwd
        saved = {}
        for key, value in (env or {}).items():
            saved[key] = os.environ.get(key)
            os.environ[key] = value
        try:
            with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))):
                rc = main._cmd_hook(list(argv))
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        return rc

    def effective_mode(self):
        self.assertEqual(len(self.modes_seen), 1, "hook did not speak exactly once")
        return self.modes_seen[0]

    def test_default_mode_is_summarised(self):
        self.fire()
        self.assertEqual(self.effective_mode(), "summarised")

    def test_config_file_beats_default(self):
        config_mod.set_value("mode", "important")
        self.fire()
        self.assertEqual(self.effective_mode(), "important")

    def test_env_beats_config_file(self):
        config_mod.set_value("mode", "important")
        self.fire(env={"EMOTE_MODE": "code"})
        self.assertEqual(self.effective_mode(), "code")

    def test_baked_flag_beats_env(self):
        config_mod.set_value("mode", "important")
        self.fire(argv=("stop", "--mode", "warnings"), env={"EMOTE_MODE": "code"})
        self.assertEqual(self.effective_mode(), "warnings")

    def test_dir_override_beats_baked_flag(self):
        config_mod.set_value("mode", "important")
        config_mod.update_dir_override(self.cwd, {"mode": "verbose"})
        self.fire(argv=("stop", "--mode", "warnings"), cwd=self.cwd,
                  env={"EMOTE_MODE": "code"})
        self.assertEqual(self.effective_mode(), "verbose")

    def test_enabled_env_off_wins(self):
        rc = self.fire(env={"EMOTE_ENABLED": "0"})
        self.assertEqual(rc, 0)
        self.speak.assert_not_called()

    def test_enabled_truthy_env_cannot_revive_config_off(self):
        config_mod.set_value("enabled", "false")
        self.fire(env={"EMOTE_ENABLED": "1"})
        self.speak.assert_not_called()

    def test_enabled_dir_override_off_wins(self):
        config_mod.update_dir_override(self.cwd, {"enabled": False})
        self.fire(cwd=self.cwd)
        self.speak.assert_not_called()

    def test_all_gates_permitting_speaks(self):
        config_mod.update_dir_override(self.cwd, {"enabled": True})
        self.fire(cwd=self.cwd, env={"EMOTE_ENABLED": "1"})
        self.speak.assert_called_once()

    def test_explicit_cli_speak_ignores_hook_gates(self):
        # Scope rule: dir overrides and enabled gates are for HOOK events only.
        config_mod.set_value("enabled", "false")
        config_mod.update_dir_override(self.cwd, {"enabled": False})
        rc, out = self.run_cli(["--quiet", "hello", "there"])
        self.assertEqual(rc, 0)
        self.assertIn("hello there", out)


if __name__ == "__main__":
    unittest.main()
