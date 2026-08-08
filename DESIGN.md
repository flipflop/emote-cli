# emote — design contract

A standalone CLI that speaks text (especially Claude Code responses) aloud with
emotional tone, using the emote-chat server's TTS (`http://localhost:8123/api/tts`).
Pure Python 3.11+ **stdlib only** — no venv, no pip. Playback via macOS `afplay`.

## Package layout

```
roz-emote-cli/
├─ emote                  # executable launcher: #!/usr/bin/env python3, adds dir to path, calls emote_cli.main
├─ emote_cli/
│  ├─ __init__.py         # __version__
│  ├─ main.py             # argparse CLI, subcommands, wiring
│  ├─ logo.py             # ASCII art + ANSI color rendering (see Logo)
│  ├─ config.py           # load/save JSON config; defaults; env overrides
│  ├─ extract.py          # markdown/transcript → list[Utterance] per mode
│  ├─ sentiment.py        # lexicon classifier: text → emotion + reason
│  ├─ tts.py              # HTTP client to /api/tts + /api/health; afplay playback; interrupt/queue
│  └─ hooks.py            # Claude Code hook entrypoints + install/uninstall into settings.json
├─ tests/                 # stdlib unittest; run: python3 -m unittest discover tests
├─ DESIGN.md              # this file
└─ README.md
```

## CLI surface

```
emote [TEXT...]                     # speak args; with no args and piped stdin, speak stdin
  --mode verbose|summarised|important|warnings|code   (default: from config, ships as summarised)
  --emotion auto|neutral|happy|sad|calm|excited       (default auto = sentiment classifier)
  --voice <name>                    # passthrough to /api/tts "voice" (else emotion bank)
  --quiet / -q                      # print what would be spoken, no audio (also for tests)
  --digest llm                      # v1: reserved flag, prints "coming soon" note (stub only)
emote hook stop                     # Claude Code Stop hook entrypoint (JSON on stdin)
emote hook notification             # Notification hook entrypoint (JSON on stdin)
emote install-hooks [--scope user|project] [--mode ...]   # writes hooks into settings.json
                                    # --mode is baked into the command ONLY when passed
                                    # explicitly; otherwise mode resolves at fire time
emote uninstall-hooks [--scope user|project]
emote doctor                        # server health, afplay presence, hooks installed?,
                                    # dir overrides (flagging the one applying to cwd), spoken test line
emote config [key value]            # show config, or set: mode, voice, interrupt, enabled
emote here                          # show the dir override affecting cwd + which registered path matched
emote here on|off                   # per-directory enable/disable, keyed by symlink-resolved cwd
emote here mode <mode>              # per-directory mode override
emote here clear                    # remove the override registered exactly at cwd
emote logo                          # print the logo
emote off / emote on                # toggle config "enabled" (hooks become no-ops when off)
```

Exit codes: 0 ok; 1 usage error; 2 server unreachable (printed nicely, NEVER a traceback).
Hook entrypoints must ALWAYS exit 0 (a broken speaker must never fail a Claude session)
and finish fast — audio playback is fire-and-forget (detached subprocess).

## Config

`~/.config/emote/config.json` — `{"mode": "summarised", "voice": "jane", "emotion": "auto",
"interrupt": true, "enabled": true, "server": "http://localhost:8123", "max_sentences": 3}`.
Env overrides: `EMOTE_SERVER`, `EMOTE_MODE`, `EMOTE_ENABLED=0`.
`interrupt: true` → a new utterance kills any currently playing one (pkill by pidfile
`~/.config/emote/afplay.pid`); false → skip speaking if something is already playing.

Optional key `"dir_overrides": {"<abs path>": {"enabled": bool?, "mode": "<mode>"?}}` —
per-directory overrides for HOOK events, managed by `emote here` (keys are
symlink-resolved absolute paths; values are partial). Canonical persistence (shared with
the Go port, byte-compatible): sorted path keys, trailing slashes stripped, value keys in
enabled-then-mode order, and the whole key OMITTED from the file when empty. Malformed
entries are dropped on load, never raised on.

## Per-session / per-directory control (HOOK events only)

Mode precedence at hook fire time:
**dir override > baked `--mode` flag (from `install-hooks --mode`) > `EMOTE_MODE` env >
config file > `"summarised"`**.
Enabled: **any OFF wins** — the dir override, `EMOTE_ENABLED` env, and config
`"enabled"` must ALL permit speech (a truthy env cannot re-enable a config off).

Scope rule: dir overrides and the enabled gates apply to HOOK events only; an explicit
CLI speak invocation (`emote "text"`, piped stdin) always speaks — user intent is
explicit.

Hook matching uses the hook payload's `cwd` field (a standard field of Claude Code's
hook stdin JSON alongside `session_id`/`transcript_path`); when absent, no override
applies. Matching is the LONGEST path-prefix match on path components: an override
registered at `/a/b` applies to `/a/b` and `/a/b/c`, never to `/a/bc`.

## Modes (extract.py)

Input: markdown-ish text. Output: `list[Utterance]` where `Utterance = {"text": str, "kind": str}`
kinds: `prose | heading | error | warning | success | question | code_summary`.
Common preprocessing for ALL modes: strip ANSI codes; fenced code blocks are REPLACED by a
code_summary utterance ("a Python block, 14 lines"); inline code kept as its literal text;
markdown symbols (#, *, backticks, links) stripped to plain speech; file paths shortened to
basename; tables → "a table with N rows"; URLs → domain only; emoji sequences (ZWJ
families, skin tones, flags) → their Unicode CLDR short names spoken as words
("🎉" → "party popper"), immediate repeats collapsed to one name, unknown
Extended_Pictographic codepoints dropped silently (table `emote_cli/emoji_names.py`,
generated by `scripts/gen_emoji_table.py`).

- **verbose**: every resulting utterance.
- **summarised** (default): the lead paragraph if it is prose, plus the final prose
  paragraph(s), capped at config.max_sentences sentences total; skip code_summary
  unless nothing else remains. Headings spoken only if nothing else qualifies.
- **important**: only utterances classified error / warning / success / question.
- **warnings**: only error / warning.
- **code**: code blocks are read aloud (language announced, then content line by line,
  symbols verbalised: "underscore", "open paren"…), plus summarised prose. (Accessibility mode.)

## Sentiment (sentiment.py)

`classify(text) -> (emotion, reason)`. Deterministic, case-insensitive, word-boundary lexicon
with weights; strongest total wins; ties → neutral. Mapping:
- sad: fail/failed/failure, error, exception, traceback, broken, crash, regression, "tests failed", denied, unable
- happy: pass/passed/passing, fixed, success/successful(ly), works/working, resolved, complete/completed, deployed, improved/improvement
- excited: "all tests pass", "all green", ship/shipped, "huge", breakthrough, 🎉-class phrasing, multiple happy hits (score ≥ 3)
- calm: explanation cues (because, "here's how", "let me explain"), questions to the user, planning language
- neutral: default.
The chosen emotion feeds /api/tts's emotion field (voice bank), unless --voice pins a single
voice, in which case emotion is still logged but the voice stays fixed.

## Claude Code hooks (hooks.py)

Hook config installed under `hooks` in `~/.claude/settings.json` (user scope) or
`.claude/settings.json` (project scope). Merge non-destructively: never remove other hooks;
uninstall removes only entries whose command contains the marker string `emote hook`.
Install BOTH:
- `Stop` → `<abs path to>/emote hook stop` — stdin JSON contains `transcript_path`; read the
  JSONL, find the LAST assistant message, join its text blocks, run extract(mode) + sentiment,
  speak. If `stop_hook_active` is true in the JSON, do nothing (loop guard).
- `Notification` → `emote hook notification` — stdin JSON has `message`; speak it briefly
  (calm voice), e.g. "Claude needs your permission to run a command."
Respect the enabled gates (config.enabled AND `EMOTE_ENABLED` AND any dir override —
see "Per-session / per-directory control"); when off, exit 0 silently. `install-hooks`
appends `--mode <m>` to the Stop command ONLY when the user passed `--mode` explicitly.
Log one line per event to `~/.config/emote/emote.log` (ring-truncate at 200 KB).

## tts.py

POST `{server}/api/tts` JSON `{"text", "emotion", "voice"?}` (voice omitted when null) with
urllib; stream response to a temp WAV under `$TMPDIR`; play with `afplay` via detached
`subprocess.Popen`; write pid to pidfile for interrupt. `speak(utterances)` joins utterance
texts with sentence spacing into ONE tts call per emotion run (adjacent same-emotion
utterances merge) to avoid choppy per-line calls. Health check GET `/api/health` with 2s
timeout for doctor/first-use error message: "emote-chat server is not running — start it
with run.sh in your emote-chat checkout (e.g. ../roz-emote-chat/run.sh)".

## Logo (logo.py)

Wordmark **EMOTE** in 5-line block letters flanked by a stylised soundwave, rendered with a
truecolor ANSI gradient (warm coral → amber, theme distinct from Claude Code's orange), with
a one-line strapline underneath: “your code, spoken with feeling” and version. Faces/emoji
kept subtle. Provide `render(color: bool)` — plain ASCII when not a TTY. Shown by `emote logo`
and at the top of `emote doctor`.

## Testing

stdlib `unittest`, no network: extract.py and sentiment.py get thorough table-driven tests
(synthetic Claude transcripts incl. code fences, ANSI, tables); hooks.py tested against temp
settings.json files and synthetic JSONL transcripts; tts.py tested with a mock http server
(http.server in a thread) + `--quiet`. Everything runs via `python3 -m unittest discover tests`.
