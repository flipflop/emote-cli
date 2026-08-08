"""Tests for emote_cli.config: defaults, file merge, env overrides, set/coerce."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from emote_cli import config as config_mod

_ENV_KEYS = ("EMOTE_CONFIG_DIR", "EMOTE_SERVER", "EMOTE_MODE", "EMOTE_ENABLED")


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = {k: os.environ.get(k) for k in _ENV_KEYS}
        for k in _ENV_KEYS:
            os.environ.pop(k, None)
        self._tmp = tempfile.TemporaryDirectory(prefix="emote-cfg-")
        self.addCleanup(self._tmp.cleanup)
        os.environ["EMOTE_CONFIG_DIR"] = self._tmp.name

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_defaults_when_no_file(self):
        cfg = config_mod.load()
        self.assertEqual(cfg, config_mod.DEFAULTS)
        self.assertEqual(cfg["mode"], "summarised")
        self.assertEqual(cfg["voice"], "jane")
        self.assertTrue(cfg["interrupt"])
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["server"], "http://localhost:8123")
        self.assertEqual(cfg["max_sentences"], 3)

    def test_file_values_merge_over_defaults(self):
        config_mod.config_path().write_text(
            json.dumps({"mode": "verbose", "voice": "nova", "unknown_key": 1}))
        cfg = config_mod.load()
        self.assertEqual(cfg["mode"], "verbose")
        self.assertEqual(cfg["voice"], "nova")
        self.assertEqual(cfg["server"], "http://localhost:8123")  # default kept
        self.assertNotIn("unknown_key", cfg)  # unknown keys dropped

    def test_corrupt_file_falls_back_to_defaults(self):
        config_mod.config_path().write_text("{not json!!")
        self.assertEqual(config_mod.load(), config_mod.DEFAULTS)

    def test_env_overrides(self):
        config_mod.config_path().write_text(
            json.dumps({"mode": "verbose", "server": "http://filehost:1"}))
        os.environ["EMOTE_SERVER"] = "http://envhost:9"
        os.environ["EMOTE_MODE"] = "warnings"
        os.environ["EMOTE_ENABLED"] = "0"
        cfg = config_mod.load()
        self.assertEqual(cfg["server"], "http://envhost:9")
        self.assertEqual(cfg["mode"], "warnings")
        self.assertFalse(cfg["enabled"])

    def test_emote_enabled_truthy_and_falsy(self):
        for raw, expected in (("0", False), ("false", False), ("no", False),
                              ("", False), ("1", True), ("true", True)):
            os.environ["EMOTE_ENABLED"] = raw
            self.assertEqual(config_mod.load()["enabled"], expected, raw)
        os.environ.pop("EMOTE_ENABLED")

    def test_save_load_roundtrip(self):
        cfg = config_mod.load()
        cfg["mode"] = "important"
        cfg["max_sentences"] = 5
        config_mod.save(cfg)
        again = config_mod.load()
        self.assertEqual(again["mode"], "important")
        self.assertEqual(again["max_sentences"], 5)
        # file contains exactly the known keys (dir_overrides omitted when empty)
        on_disk = json.loads(config_mod.config_path().read_text())
        self.assertEqual(set(on_disk), set(config_mod.DEFAULTS) - {"dir_overrides"})

    def test_set_value_coerces_bools_and_ints(self):
        self.assertIs(config_mod.set_value("enabled", "false"), False)
        self.assertIs(config_mod.set_value("interrupt", "on"), True)
        self.assertEqual(config_mod.set_value("max_sentences", "7"), 7)
        cfg = config_mod.load()
        self.assertFalse(cfg["enabled"])
        self.assertTrue(cfg["interrupt"])
        self.assertEqual(cfg["max_sentences"], 7)

    def test_set_value_voice_null(self):
        config_mod.set_value("voice", "nova")
        self.assertEqual(config_mod.load()["voice"], "nova")
        config_mod.set_value("voice", "null")
        self.assertIsNone(config_mod.load()["voice"])

    def test_set_value_ignores_env_overrides_when_persisting(self):
        os.environ["EMOTE_MODE"] = "warnings"  # env must not leak into the file
        config_mod.set_value("voice", "ash")
        on_disk = json.loads(config_mod.config_path().read_text())
        self.assertEqual(on_disk["mode"], "summarised")
        self.assertEqual(on_disk["voice"], "ash")

    def test_set_value_rejects_bad_input(self):
        with self.assertRaises(KeyError):
            config_mod.set_value("nope", "x")
        with self.assertRaises(ValueError):
            config_mod.set_value("enabled", "maybe")

    # -- dir_overrides ----------------------------------------------------

    def test_dir_overrides_roundtrip_and_byte_format(self):
        config_mod.update_dir_override("/a/b", {"enabled": False})
        config_mod.update_dir_override("/a/b", {"mode": "verbose"})
        config_mod.update_dir_override("/z", {"enabled": True})
        cfg = config_mod.load()
        self.assertEqual(cfg["dir_overrides"], {
            "/a/b": {"enabled": False, "mode": "verbose"},
            "/z": {"enabled": True},
        })
        # Byte format must match the Go implementation exactly (sorted keys,
        # enabled-then-mode value order, indent=2, trailing newline).
        want = (
            '{\n'
            '  "mode": "summarised",\n'
            '  "voice": "jane",\n'
            '  "emotion": "auto",\n'
            '  "interrupt": true,\n'
            '  "enabled": true,\n'
            '  "server": "http://localhost:8123",\n'
            '  "max_sentences": 3,\n'
            '  "dir_overrides": {\n'
            '    "/a/b": {\n'
            '      "enabled": false,\n'
            '      "mode": "verbose"\n'
            '    },\n'
            '    "/z": {\n'
            '      "enabled": true\n'
            '    }\n'
            '  }\n'
            '}\n'
        )
        self.assertEqual(config_mod.config_path().read_text(), want)
        # A save/load round trip must be byte-stable.
        config_mod.save(config_mod.load())
        self.assertEqual(config_mod.config_path().read_text(), want)

    def test_empty_dir_overrides_omitted_from_file(self):
        config_mod.config_path().write_text(json.dumps(
            {"mode": "verbose", "dir_overrides": {}}))
        config_mod.save(config_mod._load_file())
        on_disk = json.loads(config_mod.config_path().read_text())
        self.assertNotIn("dir_overrides", on_disk)
        self.assertEqual(on_disk["mode"], "verbose")

    def test_malformed_dir_overrides_dropped(self):
        config_mod.config_path().write_text(json.dumps({"dir_overrides": {
            "relative/path": {"enabled": False},   # not absolute -> dropped
            "/ok/": {"enabled": "yes", "mode": 3},  # bad types -> stripped
            "/x": "nope",                           # not an object -> dropped
            "/keep": {"mode": "important", "junk": 1},
        }}))
        cfg = config_mod.load()
        self.assertEqual(cfg["dir_overrides"], {
            "/keep": {"mode": "important"},
            "/ok": {},
        })

    def test_match_dir_override_component_prefix(self):
        ovs = {"/a/b": {"mode": "verbose"}, "/a": {"mode": "code"}}
        self.assertEqual(config_mod.match_dir_override(ovs, "/a/b/c")[0], "/a/b")
        self.assertEqual(config_mod.match_dir_override(ovs, "/a/b")[0], "/a/b")
        # component boundary: /a/bc is under /a, NOT /a/b
        self.assertEqual(config_mod.match_dir_override(ovs, "/a/bc")[0], "/a")
        # /ab is not under /a at all
        self.assertEqual(config_mod.match_dir_override(ovs, "/ab"), (None, None))
        self.assertEqual(config_mod.match_dir_override(ovs, "/other"), (None, None))
        # longest match wins over shorter parents
        matched, override = config_mod.match_dir_override(ovs, "/a/b/deep/est")
        self.assertEqual((matched, override), ("/a/b", {"mode": "verbose"}))
        # root override applies everywhere
        self.assertEqual(
            config_mod.match_dir_override({"/": {"enabled": False}}, "/any/where")[0],
            "/")
        # trailing slash on the candidate is tolerated
        self.assertEqual(config_mod.match_dir_override(ovs, "/a/b/")[0], "/a/b")

    def test_clear_dir_override(self):
        config_mod.update_dir_override("/a/b", {"enabled": False})
        self.assertFalse(config_mod.clear_dir_override("/a/b/child"))
        self.assertTrue(config_mod.clear_dir_override("/a/b"))
        self.assertFalse(config_mod.clear_dir_override("/a/b"))
        self.assertEqual(config_mod.load()["dir_overrides"], {})

    def test_hook_enabled_all_gates_must_permit(self):
        cases = [
            # (file enabled, EMOTE_ENABLED env or None, expected)
            (True, None, True),
            (True, "1", True),
            (True, "0", False),
            (False, None, False),
            (False, "1", False),  # truthy env cannot re-enable a config off
            (False, "0", False),
        ]
        for file_enabled, env, expected in cases:
            config_mod.config_path().write_text(
                json.dumps({"enabled": file_enabled}))
            os.environ.pop("EMOTE_ENABLED", None)
            if env is not None:
                os.environ["EMOTE_ENABLED"] = env
            self.assertEqual(config_mod.hook_enabled(), expected,
                             (file_enabled, env))
        os.environ.pop("EMOTE_ENABLED", None)

    def test_paths_live_under_config_dir(self):
        base = Path(self._tmp.name)
        self.assertEqual(config_mod.config_path(), base / "config.json")
        self.assertEqual(config_mod.pidfile_path(), base / "afplay.pid")
        self.assertEqual(config_mod.log_path(), base / "emote.log")


if __name__ == "__main__":
    unittest.main()
