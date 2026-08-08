"""Tests for emote_cli.sentiment — table-driven, stdlib unittest only."""

import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(_HERE)
if _PROJECT not in sys.path:
    sys.path.insert(0, _PROJECT)
try:
    from emote_cli import sentiment
except ImportError:  # pragma: no cover - fallback if package import fails
    _PKG = os.path.join(_PROJECT, "emote_cli")
    if _PKG not in sys.path:
        sys.path.insert(0, _PKG)
    import sentiment


EMOTIONS = {"neutral", "happy", "sad", "calm", "excited"}


class TestClassifyTable(unittest.TestCase):
    # (text, expected emotion, substring the reason must contain)
    CASES = [
        # --- sad ---
        ("The build failed with a traceback", "sad", "traceback"),
        ("Two tests failed and one error remains", "sad", "tests failed"),
        ("Access denied: unable to write the file", "sad", "denied"),
        ("Everything is broken after the crash", "sad", "broken"),
        ("This introduced a regression and an exception", "sad", "regression"),
        # --- happy ---
        ("Fixed the failing test", "happy", "fixed"),
        ("The change works and the run completed", "happy", "works"),
        ("Deployment is complete", "happy", "complete"),
        ("The patch improved startup time", "happy", "improved"),
        ("FIXED THE TYPO", "happy", "fixed"),          # case-insensitive
        # --- excited: explicit phrases ---
        ("All tests pass!", "excited", "all tests pass"),
        ("All 47 tests passed, shipping it now", "excited", "all tests pass"),
        ("The dashboard is all green", "excited", "all green"),
        ("Huge breakthrough on the parser", "excited", "huge"),
        ("\U0001f389 Deployed to production", "excited", "\U0001f389"),
        # --- excited: escalation on happy score >= 3 ---
        ("Fixed the auth bug, resolved the flaky test, and the suite passed",
         "excited", "happy score"),
        # --- calm ---
        ("Here's how the loader works: because the file is parsed at "
         "startup, changes need a restart", "calm", "here's how"),
        ("Let me explain the plan step by step", "calm", "let me explain"),
        ("Would you like me to refactor this?", "calm", "would you like"),
        ("The plan: refactor the client, then re-run the linter", "calm",
         "plan"),
        # --- neutral ---
        ("The file contains twelve entries", "neutral", "no lexicon matches"),
        ("The test passed but the build failed", "neutral", "tie"),
        # word boundaries: compass/passport/membership must not match
        ("Use a compass at the passport office to renew a membership",
         "neutral", "no lexicon matches"),
    ]

    def test_cases(self):
        for text, expected, reason_part in self.CASES:
            with self.subTest(text=text):
                emotion, reason = sentiment.classify(text)
                self.assertEqual(emotion, expected)
                self.assertIn(reason_part.lower(), reason.lower())


class TestContract(unittest.TestCase):
    def test_returns_tuple_of_strings(self):
        for text in ("", "hello", "all tests pass", "it failed"):
            result = sentiment.classify(text)
            self.assertIsInstance(result, tuple)
            self.assertEqual(len(result), 2)
            emotion, reason = result
            self.assertIn(emotion, EMOTIONS)
            self.assertIsInstance(reason, str)
            self.assertTrue(reason)

    def test_empty_and_whitespace(self):
        self.assertEqual(sentiment.classify("")[0], "neutral")
        self.assertEqual(sentiment.classify("   \n\t ")[0], "neutral")

    def test_deterministic(self):
        texts = [t for t, _, _ in TestClassifyTable.CASES]
        for text in texts:
            self.assertEqual(sentiment.classify(text),
                             sentiment.classify(text))

    def test_reason_format(self):
        emotion, reason = sentiment.classify("The deploy failed")
        self.assertEqual(emotion, "sad")
        self.assertTrue(reason.startswith("matched: "))
        self.assertIn("failed", reason)


class TestWeighting(unittest.TestCase):
    def test_resolution_verb_beats_problem_noun(self):
        # Key documented judgment call: "fixed" (weight 2) must beat the
        # mentioned problem word "failing" (weight 1) -> happy, not sad,
        # and score 2 stays below the excited threshold of 3.
        emotion, reason = sentiment.classify("Fixed the failing test")
        self.assertEqual(emotion, "happy")
        self.assertIn("fixed", reason)

    def test_resolved_beats_error(self):
        emotion, _ = sentiment.classify("Resolved the error in the parser")
        self.assertEqual(emotion, "happy")

    def test_unresolved_problem_stays_sad(self):
        emotion, _ = sentiment.classify("Unable to fix the error")
        self.assertEqual(emotion, "sad")

    def test_phrase_consumes_contained_word(self):
        # "tests failed" (weight 2) masks "failed"; "error" adds 1 -> sad 3.
        # Reason must not double-report "failed" on its own.
        emotion, reason = sentiment.classify(
            "Two tests failed and one error remains")
        self.assertEqual(emotion, "sad")
        terms = [t.strip() for t in reason[len("matched: "):].split(",")]
        self.assertIn("tests failed", terms)
        self.assertNotIn("failed", terms)

    def test_strong_failure_outweighs_single_happy(self):
        emotion, _ = sentiment.classify(
            "The fix works but the tests failed again")
        self.assertEqual(emotion, "sad")  # sad 2 vs happy 1

    def test_excited_needs_happy_to_win(self):
        # Explicit excited phrase (3) vs heavy failure evidence (4):
        # sad wins, no escalation.
        emotion, _ = sentiment.classify(
            "All tests pass locally, but the deploy failed with a traceback "
            "and everything is broken")
        self.assertEqual(emotion, "sad")

    def test_happy_below_threshold_not_excited(self):
        emotion, _ = sentiment.classify("The run completed and it works")
        self.assertEqual(emotion, "happy")  # score 2 < 3

    def test_ship_word_boundary(self):
        emotion, _ = sentiment.classify("The shipment of membership cards")
        self.assertEqual(emotion, "neutral")

    def test_ship_is_excited(self):
        emotion, reason = sentiment.classify("Shipped the new release")
        self.assertEqual(emotion, "excited")
        self.assertIn("ship", reason)

    def test_question_mark_is_calm_cue(self):
        emotion, reason = sentiment.classify("Do we need the second cache?")
        self.assertEqual(emotion, "calm")
        self.assertIn("question", reason)

    def test_calm_explanation_beats_incidental_happy_word(self):
        emotion, _ = sentiment.classify(
            "Here's how the retry logic works under load")
        self.assertEqual(emotion, "calm")  # "here's how" 2 vs "works" 1

    def test_success_question_prefers_excited_result(self):
        # Closing line of a typical Claude reply: the explicit excited
        # phrase (3) beats the question cues (should I 1 + "?" 1 = 2).
        emotion, _ = sentiment.classify(
            "All 47 tests passed. Should I commit the changes?")
        self.assertEqual(emotion, "excited")


if __name__ == "__main__":
    unittest.main()
