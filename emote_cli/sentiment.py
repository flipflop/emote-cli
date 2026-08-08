"""sentiment.py — deterministic lexicon classifier: text -> (emotion, reason).

classify(text) -> (emotion, reason)
emotions: neutral | happy | sad | calm | excited

Case-insensitive, word-boundary lexicon with weights; the strongest total
wins; ties -> neutral. Multiword phrases are matched first and *consume*
their span so contained single words are not double-counted ("tests failed"
hides "failed"; "all tests pass" hides "pass").

Excited escalation: if the happy family wins AND either an explicit excited
phrase matched ("all tests pass", "all green", ship/shipped, huge,
breakthrough, celebration emoji) or the happy score is >= 3, the result is
escalated from happy to excited.

Weighting judgment calls (documented):
  * Resolution verbs (fixed, resolved) weigh 2 so that a sentence describing
    a fixed problem beats the mentioned problem noun: "fixed the failing
    test" scores happy 2 vs sad 1 -> happy wins.
  * Strong failure evidence weighs 2: a literal traceback, or the phrase
    "tests failed".
  * Explicit excited phrases weigh 3, so they win outright against a single
    mentioned problem word.
  * A "?" anywhere adds 1 to calm (counted once, labelled "question") —
    questions to the user are a calm cue per DESIGN.md.

Pure stdlib. No imports from the rest of the package.
"""

import re


def _entry(emotion, label, pattern, weight, excited=False):
    return (emotion, label, re.compile(pattern, re.I), weight, excited)


def _word(emotion, word, weight=1, label=None):
    return _entry(emotion, label or word, r"\b%s\b" % word, weight)


# Ordered lexicon: phrases (and excited terms) first so they consume their
# span before the single words inside them are tried.
_LEXICON = []

# --- excited (explicit phrases; scored into the happy family, weight 3) ---
for label, pattern in [
    ("all tests pass", r"\ball\s+(?:\d+\s+)?tests?\s+(?:pass|passed|passing|green)\b"),
    ("all green", r"\ball\s+green\b"),
    ("ship", r"\b(?:ship|ships|shipped|shipping)\b"),
    ("huge", r"\bhuge\b"),
    ("breakthrough", r"\bbreakthroughs?\b"),
    ("amazing", r"\bamazing\b"),
    ("incredible", r"\bincredible\b"),
    ("fantastic", r"\bfantastic\b"),
    ("awesome", r"\bawesome\b"),
    ("🎉", "🎉"),
    ("🚀", "🚀"),
    ("🥳", "🥳"),
    ("✨", "✨"),
]:
    _LEXICON.append(_entry("happy", label, pattern, 3, excited=True))

# --- sad phrases / strong evidence -----------------------------------------
_LEXICON.append(_entry("sad", "tests failed",
                       r"\btests?\s+(?:fail|fails|failed|failing)\b", 2))
_LEXICON.append(_word("sad", "traceback", 2))

# --- calm phrases -----------------------------------------------------------
for label, pattern, weight in [
    ("here's how", r"\bhere[’']?s\s+how\b|\bhere\s+is\s+how\b", 2),
    ("let me explain", r"\blet\s+me\s+explain\b", 2),
    ("let's walk through", r"\blet[’']?s\s+walk\s+through\b", 2),
    ("walk through", r"\bwalk(?:ing)?\s+through\b", 1),
    ("step by step", r"\bstep\s+by\s+step\b", 2),
    ("in other words", r"\bin\s+other\s+words\b", 1),
    ("would you like", r"\bwould\s+you\s+like\b", 1),
    ("do you want", r"\bdo\s+you\s+want\b", 1),
    ("should I", r"\bshould\s+i\b", 1),
    ("shall I", r"\bshall\s+i\b", 1),
    ("next steps", r"\bnext\s+steps?\b", 1),
]:
    _LEXICON.append(_entry("calm", label, pattern, weight))

# --- single words -----------------------------------------------------------
for w in ("fail", "fails", "failed", "failing", "failure", "failures",
          "error", "errors", "exception", "exceptions", "broken",
          "crash", "crashes", "crashed", "regression", "regressions",
          "denied", "unable"):
    _LEXICON.append(_word("sad", w))

_LEXICON.append(_word("happy", "fixed", 2))
_LEXICON.append(_word("happy", "resolved", 2))
for w in ("pass", "passes", "passed", "passing", "success", "successful",
          "successfully", "works", "working", "complete", "completed",
          "deployed", "improved", "improvement", "improvements"):
    _LEXICON.append(_word("happy", w))

_LEXICON.append(_word("calm", "because"))
_LEXICON.append(_entry("calm", "plan", r"\bplan(?:s|ned|ning)?\b", 1))


def _unique(seq):
    seen, out = set(), []
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def classify(text):
    """Classify text -> (emotion, reason). Deterministic."""
    if not text or not text.strip():
        return ("neutral", "empty text")

    scores = {"sad": 0, "happy": 0, "calm": 0}
    matched = {"sad": [], "happy": [], "calm": []}
    excited_hit = False
    consumed = [False] * len(text)

    for emotion, label, rx, weight, excited in _LEXICON:
        for m in rx.finditer(text):
            if any(consumed[m.start():m.end()]):
                continue  # already claimed by a longer phrase
            for k in range(m.start(), m.end()):
                consumed[k] = True
            scores[emotion] += weight
            matched[emotion].append(label)
            if excited:
                excited_hit = True

    # Question-to-the-user cue: counted once.
    if "?" in text:
        scores["calm"] += 1
        matched["calm"].append("question")

    best = max(scores.values())
    if best == 0:
        return ("neutral", "no lexicon matches")

    winners = sorted(e for e, s in scores.items() if s == best)
    if len(winners) > 1:
        return ("neutral",
                "tie: " + " vs ".join("%s %d" % (e, scores[e]) for e in winners))

    winner = winners[0]
    reason = "matched: " + ", ".join(_unique(matched[winner])[:4])

    if winner == "happy":
        if excited_hit:
            return ("excited", reason)
        if scores["happy"] >= 3:
            return ("excited", reason + " (happy score %d)" % scores["happy"])

    return (winner, reason)
