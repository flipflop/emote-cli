# NOTICE

emote (this CLI) is released under the MIT License (see [LICENSE](LICENSE)).
It distributes no voice models or audio; synthesis happens in the
[emote-chat](https://github.com/flipflop/emote-chat) server, whose own
NOTICE covers the TTS engine and voice datasets. The items below cover data
and provenance relevant to this repository.

## Voice data (used via the emote-chat server)

This project's default voice (`jane`) uses voice data from the
**CSTR VCTK Corpus, CC BY 4.0**. Attribution and the full per-voice license
table live in the emote-chat repository ("Voice licensing" in its README and
its NOTICE.md).

## Unicode CLDR emoji data

`emote_cli/emoji_names.py` is generated from Unicode's `emoji-test.txt` and
`emoji-data.txt` (CLDR short names and Extended_Pictographic ranges),
© Unicode, Inc., used under the
[Unicode License](https://www.unicode.org/license.txt).
Regenerate with `python3 scripts/gen_emoji_table.py`.

## Provenance

The markdown-to-speech extraction approach (`emote_cli/extract.py`) traces
back to the `toSpoken` text-normalisation routine in the author's earlier
Super-Enfabulator dictation game.
