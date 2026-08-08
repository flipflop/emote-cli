#!/usr/bin/env python3
"""gen_emoji_table.py — generate the emoji -> spoken-name tables.

Downloads Unicode's emoji data and emits BOTH generated files:

  * ../emote_cli/emoji_names.py            (Python dict, used by extract.py)
  * ../../roz-emote-go/internal/extract/emoji_names.go  (Go map, used by extract.go)

Sources:
  * https://unicode.org/Public/emoji/latest/emoji-test.txt
      -> sequence -> CLDR short name (the machine-readable source behind
         Unicode's full-emoji-list chart). ALL statuses are kept
         (fully-qualified, minimally-qualified, unqualified, component) so
         text lacking a variation selector still resolves to the same name.
  * https://www.unicode.org/Public/UCD/latest/ucd/emoji/emoji-data.txt
      -> Extended_Pictographic ranges (used to DROP unknown emoji-range
         codepoints instead of letting the TTS garble them).

Name transform: CLDR short names are kept verbatim except that ":" is
removed, so "thumbs up: medium skin tone" -> "thumbs up medium skin tone"
and "flag: France" -> "flag France" (reads naturally when spoken).

Usage:  python3 scripts/gen_emoji_table.py [--test-file F] [--data-file F]
        (the --*-file flags read local copies instead of downloading)

Run from anywhere; paths are resolved relative to this script. Pure stdlib.
"""

import argparse
import datetime
import os
import re
import subprocess
import sys
import urllib.request

TEST_URL = "https://unicode.org/Public/emoji/latest/emoji-test.txt"
DATA_URL = "https://www.unicode.org/Public/UCD/latest/ucd/emoji/emoji-data.txt"

HERE = os.path.dirname(os.path.abspath(__file__))
PY_OUT = os.path.join(HERE, "..", "emote_cli", "emoji_names.py")
GO_OUT = os.path.join(HERE, "..", "..", "roz-emote-go", "internal", "extract",
                      "emoji_names.go")

REGEN_CMD = "python3 scripts/gen_emoji_table.py  (from roz-emote-cli/)"

_ENTRY_RE = re.compile(
    r"^([0-9A-F ]+?)\s*;\s*"
    r"(component|fully-qualified|minimally-qualified|unqualified)\s*"
    r"#\s*\S+\s+E[\d.]+\s+(.+?)\s*$")
_EP_RE = re.compile(
    r"^([0-9A-F]{4,6})(?:\.\.([0-9A-F]{4,6}))?\s*;\s*Extended_Pictographic\s*#")
_VERSION_RE = re.compile(r"^#\s*Version:\s*(\S+)")
_DATE_RE = re.compile(r"^#\s*Date:\s*([0-9-]+)")


def _fetch(url, local):
    if local:
        with open(local, encoding="utf-8") as fh:
            return fh.read()
    with urllib.request.urlopen(url) as resp:
        return resp.read().decode("utf-8")


def parse_emoji_test(text):
    """-> (version, date, {sequence_str: spoken_name})."""
    version = date = None
    table = {}
    for line in text.splitlines():
        if version is None:
            m = _VERSION_RE.match(line)
            if m:
                version = m.group(1)
        if date is None:
            m = _DATE_RE.match(line)
            if m:
                date = m.group(1)
        m = _ENTRY_RE.match(line)
        if not m:
            continue
        seq = "".join(chr(int(cp, 16)) for cp in m.group(1).split())
        name = m.group(3).replace(":", "")
        table.setdefault(seq, name)
    if not version or not table:
        raise SystemExit("failed to parse emoji-test.txt")
    return version, date, table


def parse_extended_pictographic(text):
    """-> merged, sorted [(lo, hi)] codepoint ranges."""
    ranges = []
    for line in text.splitlines():
        m = _EP_RE.match(line)
        if m:
            lo = int(m.group(1), 16)
            hi = int(m.group(2), 16) if m.group(2) else lo
            ranges.append((lo, hi))
    ranges.sort()
    merged = []
    for lo, hi in ranges:
        if merged and lo <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    if not merged:
        raise SystemExit("failed to parse emoji-data.txt")
    return merged


def _esc_key(seq):
    """Escape a sequence for a source string literal (same for Py and Go)."""
    out = []
    for ch in seq:
        cp = ord(ch)
        out.append("\\u%04X" % cp if cp <= 0xFFFF else "\\U%08X" % cp)
    return "".join(out)


def _esc_name(name):
    return name.replace("\\", "\\\\").replace('"', '\\"')


def _header(comment, version, src_date, n_names, n_ranges):
    today = datetime.date.today().isoformat()
    lines = [
        "GENERATED FILE — DO NOT EDIT BY HAND.",
        "",
        "Emoji sequence -> CLDR short name table + Extended_Pictographic ranges.",
        "Unicode/Emoji version: %s (emoji-test.txt dated %s)" % (version, src_date),
        "Sources: %s" % TEST_URL,
        "         %s" % DATA_URL,
        "Generated: %s by scripts/gen_emoji_table.py" % today,
        "Regenerate: %s" % REGEN_CMD,
        "Entries: %d sequences, %d Extended_Pictographic ranges." % (
            n_names, n_ranges),
    ]
    return "\n".join((comment + " " + l).rstrip() for l in lines)


def emit_python(path, version, src_date, table, ranges):
    keys = sorted(table, key=lambda s: [ord(c) for c in s])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_header("#", version, src_date, len(table), len(ranges)))
        fh.write("\n\nEMOJI_NAMES = {\n")
        for k in keys:
            fh.write('    "%s": "%s",\n' % (_esc_key(k), _esc_name(table[k])))
        fh.write("}\n\nEXTENDED_PICTOGRAPHIC = (\n")
        for lo, hi in ranges:
            fh.write("    (0x%04X, 0x%04X),\n" % (lo, hi))
        fh.write(")\n")


def emit_go(path, version, src_date, table, ranges):
    keys = sorted(table, key=lambda s: [ord(c) for c in s])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_header("//", version, src_date, len(table), len(ranges)))
        fh.write("\n\npackage extract\n\n")
        fh.write("// emojiNames maps each emoji sequence to its spoken CLDR short name.\n")
        fh.write("var emojiNames = map[string]string{\n")
        for k in keys:
            fh.write('\t"%s": "%s",\n' % (_esc_key(k), _esc_name(table[k])))
        fh.write("}\n\n")
        fh.write("// extendedPictographic holds the sorted, merged Extended_Pictographic\n")
        fh.write("// codepoint ranges; unknown codepoints in these ranges are dropped.\n")
        fh.write("var extendedPictographic = [][2]rune{\n")
        for lo, hi in ranges:
            fh.write("\t{0x%04X, 0x%04X},\n" % (lo, hi))
        fh.write("}\n")
    subprocess.run(["gofmt", "-w", path], check=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test-file", help="local emoji-test.txt (skip download)")
    ap.add_argument("--data-file", help="local emoji-data.txt (skip download)")
    args = ap.parse_args(argv)

    version, src_date, table = parse_emoji_test(
        _fetch(TEST_URL, args.test_file))
    ranges = parse_extended_pictographic(_fetch(DATA_URL, args.data_file))

    emit_python(os.path.normpath(PY_OUT), version, src_date, table, ranges)
    emit_go(os.path.normpath(GO_OUT), version, src_date, table, ranges)
    print("Unicode/Emoji %s: %d sequences, %d Extended_Pictographic ranges"
          % (version, len(table), len(ranges)))
    print("wrote %s" % os.path.normpath(PY_OUT))
    print("wrote %s" % os.path.normpath(GO_OUT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
