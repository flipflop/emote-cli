"""Tests for emote_cli.tts: mock TTS http server, merging, quiet mode, pidfile."""

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from emote_cli import config as config_mod
from emote_cli import tts

FAKE_WAV = b"RIFF....WAVEfake-audio-bytes"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            body = b'{"status": "ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/tts":
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length))
            self.server.tts_requests.append(payload)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(FAKE_WAV)))
            self.end_headers()
            self.wfile.write(FAKE_WAV)
        else:
            self.send_error(404)

    def log_message(self, *args):  # keep test output clean
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TtsServerTestCase(unittest.TestCase):
    """Tests that talk to a mock emote-chat server running in a thread."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.httpd.tts_requests = []
        cls.server = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.httpd.tts_requests.clear()
        self._tmp = tempfile.TemporaryDirectory(prefix="emote-tts-")
        self.addCleanup(self._tmp.cleanup)
        self._old_dir = os.environ.get("EMOTE_CONFIG_DIR")
        os.environ["EMOTE_CONFIG_DIR"] = self._tmp.name

    def tearDown(self):
        if self._old_dir is None:
            os.environ.pop("EMOTE_CONFIG_DIR", None)
        else:
            os.environ["EMOTE_CONFIG_DIR"] = self._old_dir

    def _cfg(self, **over):
        cfg = dict(config_mod.DEFAULTS)
        cfg["server"] = self.server
        cfg.update(over)
        return cfg

    # -- health ---------------------------------------------------------------

    def test_health_up(self):
        self.assertTrue(tts.health(self.server))

    def test_health_down(self):
        self.assertFalse(tts.health(f"http://127.0.0.1:{_free_port()}", timeout=1.0))

    # -- fetch ----------------------------------------------------------------

    def test_fetch_posts_payload_and_writes_temp_wav(self):
        path = tts.fetch(self.server, "Hello there", "happy")
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        self.assertEqual(Path(path).read_bytes(), FAKE_WAV)
        self.assertTrue(path.endswith(".wav"))
        self.assertEqual(self.httpd.tts_requests,
                         [{"text": "Hello there", "emotion": "happy"}])

    def test_fetch_includes_voice_only_when_set(self):
        tts.fetch(self.server, "a", "calm", voice="nova")
        tts.fetch(self.server, "b", "calm", voice=None)
        self.assertEqual(self.httpd.tts_requests[0],
                         {"text": "a", "emotion": "calm", "voice": "nova"})
        self.assertNotIn("voice", self.httpd.tts_requests[1])

    def test_fetch_server_down_raises_friendly_error(self):
        dead = f"http://127.0.0.1:{_free_port()}"
        with self.assertRaises(tts.ServerUnreachable) as ctx:
            tts.fetch(dead, "x", "neutral")
        self.assertIn("run.sh", str(ctx.exception))
        self.assertIsInstance(ctx.exception, tts.TtsError)

    # -- speak ----------------------------------------------------------------

    def test_speak_quiet_prints_lines_and_makes_no_requests(self):
        utts = [{"text": "All good", "emotion": "happy"},
                {"text": "Next step", "emotion": "calm"}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tts.speak(utts, self._cfg(), quiet=True)
        self.assertEqual(out.getvalue(),
                         "[happy] All good.\n[calm] Next step.\n")
        self.assertEqual(self.httpd.tts_requests, [])

    def test_speak_merges_adjacent_same_emotion_into_one_request(self):
        utts = [{"text": "Tests passed", "emotion": "happy"},
                {"text": "Build is green", "emotion": "happy"},
                {"text": "One warning remains", "emotion": "sad"}]
        played = []
        orig_play = tts._play
        tts._play = lambda paths, pidfile: played.append(list(paths)) or 0
        try:
            tts.speak(utts, self._cfg())
        finally:
            tts._play = orig_play
        self.assertEqual(
            [r["text"] for r in self.httpd.tts_requests],
            ["Tests passed. Build is green.", "One warning remains."])
        self.assertEqual([r["emotion"] for r in self.httpd.tts_requests],
                         ["happy", "sad"])
        self.assertEqual(len(played), 1)
        self.assertEqual(len(played[0]), 2)
        for p in played[0]:
            self.addCleanup(lambda p=p: os.path.exists(p) and os.unlink(p))

    def test_speak_skips_when_playing_and_interrupt_false(self):
        proc = subprocess.Popen(["/bin/sh", "-c", "sleep 30"],
                                start_new_session=True)
        try:
            config_mod.pidfile_path().parent.mkdir(parents=True, exist_ok=True)
            config_mod.pidfile_path().write_text(str(proc.pid))
            tts.speak([{"text": "hi", "emotion": "neutral"}],
                      self._cfg(interrupt=False))
            self.assertEqual(self.httpd.tts_requests, [])  # skipped entirely
        finally:
            tts.stop()
            proc.wait(timeout=5)

    def test_speak_interrupts_current_playback(self):
        proc = subprocess.Popen(["/bin/sh", "-c", "sleep 30"],
                                start_new_session=True)
        config_mod.pidfile_path().parent.mkdir(parents=True, exist_ok=True)
        config_mod.pidfile_path().write_text(str(proc.pid))
        played = []
        orig_play = tts._play
        tts._play = lambda paths, pidfile: played.append(list(paths)) or 0
        try:
            tts.speak([{"text": "new thing", "emotion": "neutral"}],
                      self._cfg(interrupt=True))
        finally:
            tts._play = orig_play
        proc.wait(timeout=5)  # old playback was killed
        self.assertIsNotNone(proc.returncode)
        self.assertEqual(len(played), 1)
        for p in played[0]:
            self.addCleanup(lambda p=p: os.path.exists(p) and os.unlink(p))


class TtsUnitTestCase(unittest.TestCase):
    """Pure-logic tests: merging, pidfile bookkeeping, detached player."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="emote-tts-")
        self.addCleanup(self._tmp.cleanup)
        self._old_dir = os.environ.get("EMOTE_CONFIG_DIR")
        os.environ["EMOTE_CONFIG_DIR"] = self._tmp.name

    def tearDown(self):
        if self._old_dir is None:
            os.environ.pop("EMOTE_CONFIG_DIR", None)
        else:
            os.environ["EMOTE_CONFIG_DIR"] = self._old_dir

    def test_merge_runs_adjacent_only(self):
        runs = tts.merge_runs([
            {"text": "one", "emotion": "happy"},
            {"text": "two!", "emotion": "happy"},
            {"text": "three", "emotion": "sad"},
            {"text": "four", "emotion": "happy"},  # not adjacent: new run
        ])
        self.assertEqual(runs, [("happy", "one. two!"),
                                ("sad", "three."),
                                ("happy", "four.")])

    def test_merge_runs_skips_empty_and_defaults_emotion(self):
        runs = tts.merge_runs([{"text": "  ", "emotion": "happy"},
                               {"text": "hello"}])
        self.assertEqual(runs, [("neutral", "hello.")])

    def test_merge_runs_keeps_existing_punctuation(self):
        runs = tts.merge_runs([{"text": "Done!", "emotion": "happy"},
                               {"text": "Ready?", "emotion": "happy"}])
        self.assertEqual(runs, [("happy", "Done! Ready?")])

    def test_currently_playing_stale_pidfile_removed(self):
        pidfile = config_mod.pidfile_path()
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        pidfile.write_text(str(proc.pid))
        # give the pid a moment to be reaped; it is our child so it is gone
        self.assertIsNone(tts.currently_playing(pidfile))
        self.assertFalse(pidfile.exists())

    def test_play_is_detached_writes_pidfile_and_cleans_wavs(self):
        pidfile = config_mod.pidfile_path()
        wav = Path(self._tmp.name) / "t.wav"
        wav.write_bytes(b"x")
        orig = tts.PLAYER
        tts.PLAYER = "true"  # instant no-op "player"
        try:
            pid = tts._play([str(wav)], pidfile)
        finally:
            tts.PLAYER = orig
        self.assertEqual(pidfile.read_text().strip(), str(pid))
        tts._last_proc.wait(timeout=5)  # reap the detached shell
        for _ in range(50):  # wav is rm-ed by the detached shell
            if not wav.exists():
                break
            time.sleep(0.1)
        self.assertFalse(wav.exists())

    def test_stop_without_pidfile_is_a_noop(self):
        tts.stop()  # must not raise


if __name__ == "__main__":
    unittest.main()
