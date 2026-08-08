# emote — give Claude Code a voice

A standalone CLI that speaks text aloud with emotional tone — built to give
**Claude Code a voice**. Pipe any output into it, or install its Claude Code
hooks and hear each response read out in a voice that matches the mood: tests
pass and it sounds happy, a traceback and it sounds sad, an explanation comes
out calm. Synthesis is done by the local
[emote-chat](https://github.com/flipflop/emote-chat) server's TTS
(`/api/tts`); playback via macOS `afplay`.

Pure Python 3.11+ stdlib — no venv, no pip, no npm.

## The emote family

| Repo | What it is |
|------|------------|
| [emote-cli](https://github.com/flipflop/emote-cli) | **This repo** — the Python implementation |
| [emote-chat](https://github.com/flipflop/emote-chat) | The local TTS server (Kyutai pocket-tts) + browser voice-chat app that this CLI speaks through |
| [emote-go](https://github.com/flipflop/emote-go) | Standalone Go port with embedded TTS — no server needed |

This Python implementation is the **reference implementation of the family**:
it is kept as the behavioral spec and test oracle for the Go port
([DESIGN.md](DESIGN.md) is the contract, the test suite is the oracle). If
you want a single self-contained binary that speaks without running a server,
use [emote-go](https://github.com/flipflop/emote-go); if you want to hack on
the behavior in readable stdlib Python, you're in the right place.

## Goals and motivation

Working with Claude Code is a conversation, but a silent one — you have to
watch the terminal to know whether it finished, failed, or needs you.
`emote` exists so you can look away: it turns Claude Code's responses (or
anything you pipe into it) into short spoken summaries, with a tone that
carries the verdict before the words do. The design goals:

- **Zero-dependency**: Python stdlib only; nothing to install beyond the repo.
- **Never in the way**: hooks always exit 0 and fire-and-forget — a dead
  server or broken speaker never blocks or fails a Claude session.
- **Deterministic and testable**: sentiment, extraction, and hook behavior
  are pure functions with table-driven tests, so the Go port can match them
  byte for byte.

## Capabilities

- **Modes** — decide *what* gets spoken from markdown-ish text: `verbose`,
  `summarised` (default), `important`, `warnings`, and `code` (an
  accessibility mode that reads code aloud with symbols verbalised).
- **Sentiment → emotion** — a deterministic lexicon classifier picks a voice
  to match the mood (happy/sad/excited/calm/neutral).
- **Claude Code hooks** — `emote install-hooks` merges Stop + Notification
  hooks into your Claude Code settings, non-destructively and idempotently.
- **Per-directory and per-session control** — `emote here off`,
  `EMOTE_MODE=important claude`, and friends steer hooks without reinstalling.
- **Emoji spoken by name** — official Unicode CLDR short names ("🎉" →
  "party popper"), including skin tones, flags and ZWJ family sequences.
- **Piping** — `pytest 2>&1 | emote` speaks the verdict of anything.

## Limitations

- **macOS only** for playback (`afplay`). The TTS request itself is plain
  HTTP, so other players could be wired in, but none are today.
- **Needs the emote-chat server running** on `http://localhost:8123`. If you
  want the standalone, no-server experience, use
  [emote-go](https://github.com/flipflop/emote-go), which embeds the TTS
  models in a single binary.
- English-centric sentiment lexicon and extraction heuristics.

## Roadmap

- **LLM digest mode** — `--digest llm` is a reserved flag today; the plan is
  an optional mode where a small local model writes the spoken summary
  instead of the heuristic extractor.

## Requirements

- macOS (playback uses `afplay`)
- The [emote-chat](https://github.com/flipflop/emote-chat) server running on
  `http://localhost:8123` — start it with `run.sh` in your emote-chat
  checkout (e.g. `../roz-emote-chat/run.sh`)
- Python 3.11+ on `PATH`

## Install

Nothing to install — add the directory to your `PATH` or alias the launcher:

```sh
# Option A: PATH (from wherever you cloned this repo)
export PATH="$HOME/Projects/roz-emote-cli:$PATH"

# Option B: alias
alias emote="$HOME/Projects/roz-emote-cli/emote"
```

## Quick start

```sh
emote doctor                 # server health, afplay, hooks status, spoken test line
emote "All tests pass"       # speaks it (sentiment picks a happy voice)
pytest 2>&1 | emote          # pipe anything; stdin is spoken per the current mode
emote install-hooks          # give Claude Code a voice (user scope)
```

`emote doctor` is the first thing to run: it checks the server, `afplay`,
whether hooks are installed, and speaks a test line. If the server is down
you'll get a one-line pointer to `run.sh`, never a traceback.

## Modes

Modes decide *what* gets spoken from a block of markdown-ish text (code fences,
tables and ANSI codes are handled for you). Set per-call with `--mode`, or
persistently with `emote config mode <name>`.

| Mode         | Speaks                                                                 |
|--------------|------------------------------------------------------------------------|
| `verbose`    | Everything — every paragraph, heading, and code-block summary           |
| `summarised` | *(default)* Lead + final prose, capped at `max_sentences` (ships as 3)  |
| `important`  | Only errors, warnings, successes, and questions                          |
| `warnings`   | Only errors and warnings                                                 |
| `code`       | Code read aloud, symbols verbalised ("underscore", "open paren") — accessibility mode |

Code blocks are normally summarised as e.g. "a Python block, 14 lines"; tables
become "a table with N rows"; URLs are read as their domain; file paths as
their basename. Emoji are spoken as their official Unicode names ("🎉" →
"party popper", including skin tones, flags and family sequences); immediate
repeats collapse to a single name, and unrecognised pictographs are skipped
rather than garbled. The lookup table covers Emoji 17.0 and is regenerated
for future Unicode releases with `python3 scripts/gen_emoji_table.py`.

## Sentiment → voice

With `--emotion auto` (the default), a deterministic lexicon classifier picks
the voice bank used by `/api/tts`:

| Emotion   | Triggered by                                                        |
|-----------|---------------------------------------------------------------------|
| `sad`     | fail/failed, error, exception, traceback, broken, crash, denied     |
| `happy`   | pass/passed, fixed, success, works, resolved, completed, deployed   |
| `excited` | "all tests pass", "all green", shipped, breakthrough, big wins      |
| `calm`    | explanations ("because", "here's how"), questions, planning language |
| `neutral` | everything else                                                     |

Pin one with `--emotion happy`, or pin a single TTS voice with
`--voice <name>` (emotion is still logged, the voice stays fixed).

## Claude Code hooks

```sh
emote install-hooks                        # user scope: ~/.claude/settings.json
emote install-hooks --scope project        # this repo only: .claude/settings.json
emote install-hooks --mode important       # bake a mode into the hook command
emote uninstall-hooks [--scope user|project]
```

This merges a `Stop` hook (speaks the last assistant message at the end of
each turn) and a `Notification` hook (calmly announces things like "Claude
needs your permission to run a command") into the Claude Code settings file.
The merge is non-destructive and idempotent: your other settings and hooks are
untouched, and uninstall removes only entries containing `emote hook`. Restart
(or `/hooks`-refresh) any running Claude Code session to pick up changes.

Hooks always exit 0 and are fire-and-forget — a dead server or broken speaker
never blocks or fails a Claude session. Silence Claude temporarily with
`emote off` (and `emote on` to resume) — no need to uninstall.

## Per-session and per-project control

Hooks decide *at fire time* whether and how to speak, so you can steer them
per terminal session (env vars) or per directory (`emote here`) without
touching the installed hook commands.

Per **session** — launch Claude Code with an env override:

```sh
EMOTE_ENABLED=0 claude          # this session stays silent
EMOTE_MODE=important claude     # this session speaks only errors/warnings/successes
```

Per **project** — register a directory override (keyed by the
symlink-resolved current directory; applies to that directory and everything
under it):

```sh
emote here                 # what applies here, and which registered path matched
emote here off             # silence hooks in this project
emote here on              # re-enable them
emote here mode verbose    # this project gets the full reading
emote here clear           # remove the override registered at this directory
```

From *inside* a Claude Code session, use the `!` bash prefix:

```
!emote here off
!emote here mode important
```

Precedence for the mode a hook uses:
**dir override > baked `--mode` (from `install-hooks --mode`) > `EMOTE_MODE`
env > config file > `summarised`**. For enabled, **any OFF wins**: the dir
override, `EMOTE_ENABLED`, and `emote config enabled` must all permit.

Scope: overrides and the enabled gates apply to Claude Code **hook events
only** — an explicit `emote ...` invocation always speaks, because you asked
it to. `emote doctor` lists all registered overrides and flags the one that
applies to the current directory. Matching is per path component: an override
on `/a/b` covers `/a/b/c` but never `/a/bc`.

## Piping examples

```sh
pytest 2>&1 | emote                      # hear the verdict, mood included
make build 2>&1 | emote --mode warnings  # speak only if something's wrong
git log -1 --format=%B | emote --emotion calm
emote --quiet "what would you say?"      # print, don't speak (no server needed)
```

## Config reference

`~/.config/emote/config.json` (created on first use). `emote config` shows it,
`emote config <key> <value>` sets a key.

| Key             | Default                  | Meaning                                            |
|-----------------|--------------------------|----------------------------------------------------|
| `mode`          | `"summarised"`           | Default extract mode                               |
| `voice`         | `"jane"`                 | TTS voice (CC BY 4.0). Set `null` for the per-emotion voice bank |
| `emotion`       | `"auto"`                 | `auto` = sentiment classifier, or pin an emotion   |
| `interrupt`     | `true`                   | New speech kills current playback; `false` = skip if busy |
| `enabled`       | `true`                   | Master switch (`emote off` / `emote on`)           |
| `server`        | `http://localhost:8123`  | emote-chat server base URL                         |
| `max_sentences` | `3`                      | Cap for `summarised` mode                          |

Env overrides: `EMOTE_SERVER`, `EMOTE_MODE`, `EMOTE_ENABLED=0`.

## Usage considerations: voice licensing

All voice data lives server-side in
[emote-chat](https://github.com/flipflop/emote-chat) — this repo distributes
no voice models or audio. Which voices you may use commercially depends on
the license of each voice's source dataset; see the **"Voice licensing"**
table in the emote-chat README for the full per-voice breakdown. The default
voice, `jane`, comes from the CSTR VCTK Corpus (**CC BY 4.0** — commercially
safe with attribution). The per-emotion voice bank (`voice: null`) is built
from the Expresso dataset (**CC BY-NC 4.0** — personal/research use only) and
must be built locally on the server; it is never distributed.

## Troubleshooting

- **"emote-chat server is not running"** — start it with `run.sh` in your
  emote-chat checkout (e.g. `../roz-emote-chat/run.sh`), then `emote doctor`.
- **Hooks installed but nothing is spoken** — check `emote config` shows
  `enabled: true` (you may have run `emote off`), then look at the event log:
  `tail ~/.config/emote/emote.log` (one line per hook event, ring-truncated
  at 200 KB). Hooks never print errors into Claude Code by design.
- **Claude speaks twice / talks over itself** — that's `interrupt: false`
  queueing behaviour; set `emote config interrupt true` so new speech
  replaces old.
- **Wrong or missing hook entries** — `emote doctor` reports which scopes
  have hooks; the entries live under `"hooks"` in `~/.claude/settings.json`
  (user) or `.claude/settings.json` (project) and contain the marker
  `emote hook`.
- **No audio at all** — confirm `afplay` exists (`which afplay`; macOS only)
  and try `emote --quiet "test"` to separate TTS problems from playback ones.

## Tests

```sh
python3 -m unittest discover tests
```

Stdlib `unittest`, no network, no audio: synthetic transcripts, temp settings
files, and a mock TTS server. This suite doubles as the parity oracle for
[emote-go](https://github.com/flipflop/emote-go).

## Credits

- **[Kyutai pocket-tts](https://huggingface.co/kyutai/pocket-tts)** — the
  speech synthesis engine, used via the emote-chat server (MIT).
- **CSTR VCTK Corpus** — source of the default `jane` voice (CC BY 4.0; see
  [NOTICE.md](NOTICE.md) for attribution).
- **[Unicode CLDR](https://unicode.org)** — the emoji short-name data behind
  spoken emoji names (`emote_cli/emoji_names.py`).
- **Super-Enfabulator** — the markdown-to-speech extraction approach traces
  back to the `toSpoken` routine in this author's earlier Super-Enfabulator
  dictation game.

## License

MIT — see [LICENSE](LICENSE). Third-party data attributions in
[NOTICE.md](NOTICE.md).
