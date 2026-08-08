"""TTS client: POST /api/tts via urllib, temp WAV, detached afplay, pidfile interrupt."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import tempfile
import urllib.error
import urllib.request

from . import config as config_mod

PLAYER = "afplay"  # patchable in tests

SERVER_HELP = (
    "emote-chat server is not running — start it with run.sh in your "
    "emote-chat checkout (e.g. ../roz-emote-chat/run.sh)"
)


class TtsError(Exception):
    """The TTS request could not be completed. Printed nicely, never a traceback."""


class ServerUnreachable(TtsError):
    """Server down / connection refused (CLI exit code 2)."""

    def __init__(self, server: str):
        super().__init__(SERVER_HELP)
        self.server = server


def health(server: str, timeout: float = 2.0) -> bool:
    """GET /api/health; True iff the server answers 2xx within timeout."""
    try:
        req = urllib.request.Request(server.rstrip("/") + "/api/health")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def merge_runs(utterances: list[dict]) -> list[tuple[str, str]]:
    """[{'text','emotion',...}] -> [(emotion, text)] merging ADJACENT same-emotion
    utterances into one text with sentence spacing (one TTS call per run)."""
    runs: list[tuple[str, str]] = []
    for utt in utterances:
        text = (utt.get("text") or "").strip()
        if not text:
            continue
        if text[-1] not in ".!?…:;,":
            text += "."
        emotion = utt.get("emotion") or "neutral"
        if runs and runs[-1][0] == emotion:
            runs[-1] = (emotion, runs[-1][1] + " " + text)
        else:
            runs.append((emotion, text))
    return runs


def fetch(server: str, text: str, emotion: str, voice: str | None = None,
          timeout: float = 60.0) -> str:
    """POST /api/tts, stream response to a temp WAV under $TMPDIR; return its path."""
    payload: dict = {"text": text, "emotion": emotion}
    if voice:
        payload["voice"] = voice
    req = urllib.request.Request(
        server.rstrip("/") + "/api/tts",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            fd, path = tempfile.mkstemp(prefix="emote-", suffix=".wav")
            with os.fdopen(fd, "wb") as out:
                while chunk := resp.read(65536):
                    out.write(chunk)
            return path
    except urllib.error.HTTPError as err:  # server up but request failed
        raise TtsError(f"TTS server error: HTTP {err.code} {err.reason}") from err
    except (urllib.error.URLError, OSError) as err:
        raise ServerUnreachable(server) from err


def currently_playing(pidfile=None) -> int | None:
    """Pid from pidfile if that process is still alive, else None (stale file removed)."""
    pidfile = pidfile or config_mod.pidfile_path()
    try:
        pid = int(pidfile.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
        return pid
    except (ProcessLookupError, PermissionError):
        pidfile.unlink(missing_ok=True)
        return None


def stop(pidfile=None) -> None:
    """Kill any playback recorded in the pidfile (whole process group)."""
    pidfile = pidfile or config_mod.pidfile_path()
    pid = currently_playing(pidfile)
    if pid is not None:
        for kill in (os.killpg, os.kill):
            try:
                kill(pid, signal.SIGTERM)
                break
            except (ProcessLookupError, PermissionError, OSError):
                continue
    pidfile.unlink(missing_ok=True)


_last_proc: subprocess.Popen | None = None  # kept for tests / clean finalization


def _play(paths: list[str], pidfile) -> int:
    """Play WAVs sequentially in ONE detached shell (own session), record its pid."""
    global _last_proc
    quoted = [shlex.quote(p) for p in paths]
    script = " && ".join(f"{PLAYER} {q}" for q in quoted) + "; rm -f " + " ".join(quoted)
    proc = subprocess.Popen(
        ["/bin/sh", "-c", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # detached: fire-and-forget, killable via killpg
    )
    _last_proc = proc
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(str(proc.pid))
    return proc.pid


def speak(utterances: list[dict], cfg: dict, quiet: bool = False) -> None:
    """Speak utterances (dicts with 'text' and 'emotion'). Quiet mode prints
    '[emotion] text' lines instead of audio. Honors cfg['interrupt']."""
    runs = merge_runs(utterances)
    if not runs:
        return
    if quiet:
        for emotion, text in runs:
            print(f"[{emotion}] {text}")
        return
    pidfile = config_mod.pidfile_path()
    if currently_playing(pidfile) is not None:
        if cfg.get("interrupt", True):
            stop(pidfile)
        else:
            return  # something is playing and we must not interrupt
    voice = cfg.get("voice")
    paths = [fetch(cfg["server"], text, emotion, voice) for emotion, text in runs]
    _play(paths, pidfile)
