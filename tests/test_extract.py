"""Tests for emote_cli.extract — table-driven, stdlib unittest only."""

import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(_HERE)
if _PROJECT not in sys.path:
    sys.path.insert(0, _PROJECT)
try:
    from emote_cli import extract
except ImportError:  # pragma: no cover - fallback if package import fails
    _PKG = os.path.join(_PROJECT, "emote_cli")
    if _PKG not in sys.path:
        sys.path.insert(0, _PKG)
    import extract


# A realistic Claude Code response: heading, prose with inline code / a file
# path / a URL, a fenced Python block, a bullet list, a markdown table, a
# warning line, and a closing success + question paragraph.
FIXTURE = """## Fix applied

I updated `emote_cli/tts.py` to retry the request. Details at https://docs.python.org/3/library/urllib.html today.

```python
def speak(text):
    resp = post(url, data)
    return resp
```

Key changes:
- Added a retry loop
- Removed the `time.sleep(5)` call

| File | Status |
| ---- | ------ |
| tts.py | updated |
| main.py | unchanged |

Warning: the server must be restarted.

All 47 tests passed. Should I commit the changes?
"""

LEAD = "I updated tts.py to retry the request. Details at docs.python.org today."
BULLETS = "Key changes: Added a retry loop. Removed the time.sleep(5) call."
WARNING = "Warning: the server must be restarted."
CLOSING = "All 47 tests passed. Should I commit the changes?"

# ANSI-colored CLI output, as pasted from a terminal.
ANSI_FIXTURE = (
    "\x1b[33mwarning:\x1b[0m deprecated API used\n"
    "\n"
    "\x1b[1m\x1b[32m\u2713 All 12 checks passed\x1b[0m\n"
)

TRACEBACK_FIXTURE = """The command crashed:

Traceback (most recent call last):
  File "/Users/rchivers/proj/app.py", line 10, in <module>
    main()
ZeroDivisionError: division by zero
"""


class TestPreprocessing(unittest.TestCase):
    def test_ansi_stripped_everywhere(self):
        utts = extract.extract(ANSI_FIXTURE, "verbose")
        for u in utts:
            self.assertNotIn("\x1b", u["text"])

    def test_ansi_fixture_kinds(self):
        utts = extract.extract(ANSI_FIXTURE, "verbose")
        self.assertEqual([u["kind"] for u in utts], ["warning", "success"])
        self.assertEqual(utts[0]["text"], "warning: deprecated API used")
        self.assertEqual(utts[1]["text"], "\u2713 All 12 checks passed")

    def test_inline_code_kept_literal(self):
        utts = extract.extract("run `npm test` now", "verbose")
        self.assertEqual(utts[0]["text"], "run npm test now")

    def test_markdown_symbols_stripped(self):
        utts = extract.extract("This is **bold** and *emphasis* and _quiet_.",
                               "verbose")
        self.assertEqual(utts[0]["text"],
                         "This is bold and emphasis and quiet.")

    def test_link_becomes_text(self):
        utts = extract.extract("See [the docs](https://example.com/page) here.",
                               "verbose")
        self.assertEqual(utts[0]["text"], "See the docs here.")

    def test_bare_url_becomes_domain(self):
        utts = extract.extract(
            "POST to http://localhost:8123/api/tts with JSON.", "verbose")
        self.assertEqual(utts[0]["text"], "POST to localhost with JSON.")

    def test_paths_become_basenames(self):
        utts = extract.extract(
            "Edit tests/test_extract.py and ~/.config/emote/config.json now.",
            "verbose")
        self.assertEqual(utts[0]["text"],
                         "Edit test_extract.py and config.json now.")

    def test_non_path_slashes_untouched(self):
        utts = extract.extract("Choose one and/or both, open 24/7.", "verbose")
        self.assertEqual(utts[0]["text"], "Choose one and/or both, open 24/7.")

    def test_empty_input(self):
        for mode in ("verbose", "summarised", "important", "warnings", "code"):
            self.assertEqual(extract.extract("", mode), [])
            self.assertEqual(extract.extract("   \n\n", mode), [])

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            extract.extract("hello", "bogus")

    def test_utterance_shape(self):
        for mode in ("verbose", "summarised", "important", "warnings", "code"):
            for u in extract.extract(FIXTURE, mode):
                self.assertEqual(sorted(u.keys()), ["kind", "text"])
                self.assertIsInstance(u["text"], str)
                self.assertIn(u["kind"], ("prose", "heading", "error",
                                          "warning", "success", "question",
                                          "code_summary"))


class TestEmoji(unittest.TestCase):
    """Emoji sequences -> CLDR short names (table-driven)."""

    def _one(self, text):
        utts = extract.extract(text, "verbose")
        self.assertEqual(len(utts), 1)
        return utts[0]["text"]

    def test_emoji_table(self):
        cases = [
            # single emoji, sentence flow
            ("Great job! 🎉", "Great job! party popper"),
            ("I fixed it 😊 today.", "I fixed it smiling face with smiling eyes today."),
            # emoji before punctuation attaches without a space
            ("You did it 🎉!", "You did it party popper!"),
            ("Done (🎉) now.", "Done (party popper) now."),
            # immediate repeats collapse to one name
            ("Great job! 🎉🎉🎉 You did it!",
             "Great job! party popper You did it!"),
            ("Nice 😊😊.", "Nice smiling face with smiling eyes."),
            # skin tone sequence, longest match wins
            ("Thanks 👍🏽 a lot.", "Thanks thumbs up medium skin tone a lot."),
            # repeat collapse must not steal the base of a longer sequence
            ("Vote 👍👍🏽 now.",
             "Vote thumbs up thumbs up medium skin tone now."),
            # ZWJ family sequence is one name
            ("The 👨‍👩‍👧‍👦 arrived.",
             "The family man, woman, girl, boy arrived."),
            # flag (regional indicator pair)
            ("Deployed to 🇫🇷 first.", "Deployed to flag France first."),
            # unknown Extended_Pictographic codepoint is dropped silently
            ("weird \U0001F0C0 glyph", "weird glyph"),
            ("all \U0001F0C0\U0001F02C gone", "all gone"),
            # variation selectors handled (fully- and unqualified forms)
            ("Careful ⚠️ here.", "Careful warning here."),
            ("Careful ⚠ here.", "Careful warning here."),
            # non-emoji unicode untouched
            ("It’s 25° outside — café time.", "It’s 25° outside — café time."),
            # adjacent different emoji each get a name
            ("Ship it 🚀🎉 today.", "Ship it rocket party popper today."),
            # emoji jammed between words gets spaced
            ("mid🎉word", "mid party popper word"),
            # mixed prose
            ("Great job! 🎉🎉 You did it! 😊",
             "Great job! party popper You did it! smiling face with smiling eyes"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(self._one(text), expected)

    def test_emoji_only_paragraph_of_unknowns_vanishes(self):
        self.assertEqual(extract.extract("\U0001F0C0\U0001F0D0", "verbose"), [])

    def test_emoji_in_heading(self):
        utts = extract.extract("## Deploy complete 🎉", "verbose")
        self.assertEqual(utts, [{"text": "Deploy complete party popper",
                                 "kind": "heading"}])

    def test_emoji_in_code_mode_lines(self):
        utts = extract.extract('```python\nprint("done ✅")\n```', "code")
        self.assertIn("check mark button", utts[1]["text"])
        self.assertNotIn("✅", utts[1]["text"])


class TestCodeSummaries(unittest.TestCase):
    def test_language_and_line_count(self):
        cases = [
            ("```python\na = 1\nb = 2\nc = 3\n```", "a Python block, 3 lines"),
            ("```js\nconst x = 1;\n```", "a JavaScript block, 1 line"),
            ("```\nfoo\nbar\n```", "a code block, 2 lines"),
            ("```elm\nmain = text\n```", "a elm block, 1 line"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                utts = extract.extract(text, "verbose")
                self.assertEqual(len(utts), 1)
                self.assertEqual(utts[0], {"text": expected,
                                           "kind": "code_summary"})

    def test_unterminated_fence_is_code(self):
        utts = extract.extract("intro\n\n```python\nx = 1\ny = 2", "verbose")
        self.assertEqual(utts[0]["kind"], "prose")
        self.assertEqual(utts[1], {"text": "a Python block, 2 lines",
                                   "kind": "code_summary"})


class TestTables(unittest.TestCase):
    def test_table_with_header_and_separator(self):
        text = "| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n| 5 | 6 |"
        utts = extract.extract(text, "verbose")
        self.assertEqual(utts, [{"text": "a table with 3 rows",
                                 "kind": "prose"}])

    def test_table_single_row(self):
        text = "| a | b |\n| --- | --- |\n| 1 | 2 |"
        utts = extract.extract(text, "verbose")
        self.assertEqual(utts[0]["text"], "a table with 1 row")


class TestVerboseMode(unittest.TestCase):
    def test_fixture_full_sequence(self):
        utts = extract.extract(FIXTURE, "verbose")
        self.assertEqual(utts, [
            {"text": "Fix applied", "kind": "heading"},
            {"text": LEAD, "kind": "prose"},
            {"text": "a Python block, 3 lines", "kind": "code_summary"},
            {"text": BULLETS, "kind": "prose"},
            {"text": "a table with 2 rows", "kind": "prose"},
            {"text": WARNING, "kind": "warning"},
            {"text": CLOSING, "kind": "question"},
        ])


class TestKindClassification(unittest.TestCase):
    def test_kinds(self):
        cases = [
            ("Traceback (most recent call last): boom", "error"),
            ("2 tests failed in the suite.", "error"),
            ("The build is broken.", "error"),
            ("Warning: this API is deprecated.", "warning"),
            ("All 47 tests passed.", "success"),
            ("Deployed successfully.", "success"),
            ("Would you like me to continue?", "question"),
            ("The config lives in one file.", "prose"),
            # precedence: mentions of failure beat success wording
            ("Fixed 3 tests but 1 still failed.", "error"),
            # precedence: a trailing question beats success wording
            ("Everything passed, shall we merge?", "question"),
        ]
        for text, kind in cases:
            with self.subTest(text=text):
                utts = extract.extract(text, "verbose")
                self.assertEqual(len(utts), 1)
                self.assertEqual(utts[0]["kind"], kind)


class TestSummarisedMode(unittest.TestCase):
    def test_fixture_lead_plus_final(self):
        utts = extract.extract(FIXTURE, "summarised")
        self.assertEqual(utts, [
            {"text": LEAD, "kind": "prose"},
            {"text": "All 47 tests passed.", "kind": "question"},
        ])

    def test_max_sentences_cap(self):
        text = "One. Two. Three. Four. Five."
        utts = extract.extract(text, "summarised", max_sentences=2)
        self.assertEqual(utts, [{"text": "One. Two.", "kind": "prose"}])

    def test_default_cap_is_three(self):
        text = "One. Two. Three. Four. Five."
        utts = extract.extract(text, "summarised")
        self.assertEqual(utts[0]["text"], "One. Two. Three.")

    def test_multiple_final_paragraphs_fit_budget(self):
        text = "Lead sentence.\n\nMiddle one.\n\nSecond last.\n\nLast one."
        utts = extract.extract(text, "summarised", max_sentences=3)
        # lead + the two final paragraphs fit in 3 sentences; "Middle one."
        # does not make the cut.
        self.assertEqual([u["text"] for u in utts],
                         ["Lead sentence.", "Second last.", "Last one."])

    def test_skips_code_summary_when_prose_exists(self):
        utts = extract.extract(FIXTURE, "summarised")
        self.assertTrue(all(u["kind"] != "code_summary" for u in utts))

    def test_code_summary_when_nothing_else(self):
        utts = extract.extract("```python\nx = 1\n```", "summarised")
        self.assertEqual(utts, [{"text": "a Python block, 1 line",
                                 "kind": "code_summary"}])

    def test_headings_only_when_nothing_else_qualifies(self):
        utts = extract.extract("# Title\n\n## Section", "summarised")
        self.assertEqual([u["kind"] for u in utts], ["heading", "heading"])
        self.assertEqual([u["text"] for u in utts], ["Title", "Section"])

    def test_headings_skipped_when_prose_exists(self):
        utts = extract.extract("# Title\n\nSome prose here.", "summarised")
        self.assertEqual(utts, [{"text": "Some prose here.", "kind": "prose"}])

    def test_lead_not_prose_uses_final_only(self):
        text = "```js\nx()\n```\n\nDone, the fix is in place."
        utts = extract.extract(text, "summarised")
        self.assertEqual([u["text"] for u in utts],
                         ["Done, the fix is in place."])


class TestImportantAndWarningsModes(unittest.TestCase):
    def test_important_fixture(self):
        utts = extract.extract(FIXTURE, "important")
        self.assertEqual(utts, [
            {"text": WARNING, "kind": "warning"},
            {"text": CLOSING, "kind": "question"},
        ])

    def test_important_success_line(self):
        utts = extract.extract("Intro text.\n\nAll 47 tests passed.",
                               "important")
        self.assertEqual(utts, [{"text": "All 47 tests passed.",
                                 "kind": "success"}])

    def test_warnings_fixture(self):
        utts = extract.extract(FIXTURE, "warnings")
        self.assertEqual(utts, [{"text": WARNING, "kind": "warning"}])

    def test_warnings_traceback(self):
        utts = extract.extract(TRACEBACK_FIXTURE, "warnings")
        self.assertEqual([u["kind"] for u in utts], ["error", "error"])
        self.assertEqual(utts[0]["text"], "The command crashed:")
        self.assertIn('File "app.py", line 10', utts[1]["text"])
        self.assertNotIn("/Users/", utts[1]["text"])

    def test_important_empty_when_only_prose(self):
        self.assertEqual(extract.extract("Just plain prose here.",
                                         "important"), [])


class TestCodeMode(unittest.TestCase):
    def test_fixture_reads_code_and_summarised_prose(self):
        utts = extract.extract(FIXTURE, "code")
        self.assertEqual([u["text"] for u in utts], [
            LEAD,
            "Python code, 3 lines",
            "def speak open paren text close paren colon",
            "resp equals post open paren url comma data close paren",
            "return resp",
            "All 47 tests passed.",
        ])
        self.assertEqual([u["kind"] for u in utts[1:5]], ["code_summary"] * 4)

    def test_symbol_verbalisation(self):
        cases = [
            ("```python\ndef fetch_data(url) -> dict:\n```",
             "def fetch underscore data open paren url close paren "
             "arrow dict colon"),
            ("```python\nif a == b:\n```", "if a double equals b colon"),
            ("```python\nx = items[0]\n```",
             "x equals items open bracket 0 close bracket"),
            ("```python\ntotal += 1\n```", "total plus equals 1"),
        ]
        for text, spoken in cases:
            with self.subTest(text=text):
                utts = extract.extract(text, "code")
                self.assertEqual(utts[1]["text"], spoken)

    def test_language_announced(self):
        utts = extract.extract("```rust\nlet x;\n```", "code")
        self.assertEqual(utts[0]["text"], "Rust code, 1 line")

    def test_no_language_announced_as_code(self):
        utts = extract.extract("```\nfoo\n```", "code")
        self.assertEqual(utts[0]["text"], "Code, 1 line")

    def test_blank_code_lines_skipped(self):
        utts = extract.extract("```python\na = 1\n\nb = 2\n```", "code")
        # announcement says 3 lines, but only 2 are read aloud
        self.assertEqual(utts[0]["text"], "Python code, 3 lines")
        self.assertEqual(len(utts), 3)

    def test_code_mode_without_code_is_summarised(self):
        self.assertEqual(extract.extract("Only prose here.", "code"),
                         extract.extract("Only prose here.", "summarised"))


if __name__ == "__main__":
    unittest.main()
