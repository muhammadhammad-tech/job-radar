"""Text helpers: clean HTML, match whole words or prefixes, guess the language."""
from __future__ import annotations

import html
import re
from functools import lru_cache

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_WORD = r"a-z0-9äöüß"


def clean(text: str | None) -> str:
    """Lowercase plain text from HTML or None."""
    if not text:
        return ""
    text = html.unescape(_TAG.sub(" ", text))
    return _SPACE.sub(" ", text).strip().lower()


@lru_cache(maxsize=4096)
def _pattern(term: str) -> re.Pattern:
    term = term.strip().lower()
    prefix = term.endswith("*")
    core = re.escape(term.rstrip("*"))
    right = "" if prefix else f"(?![{_WORD}])"
    return re.compile(f"(?<![{_WORD}]){core}{right}")


def has(text: str, term: str) -> bool:
    """True if term occurs as a whole word (or as a prefix, for 'term*')."""
    return bool(_pattern(term).search(text))


def found(text: str, terms: list[str]) -> list[str]:
    """All terms that occur in text, in config order."""
    return [t.rstrip("*") for t in terms if has(text, t)]


_EN = {"the", "and", "you", "with", "our", "we", "for", "your", "are", "will", "of", "to", "in", "is"}
_DE = {"und", "die", "der", "wir", "sie", "mit", "für", "ihre", "das", "zu", "bei", "im", "ist", "ein", "eine", "unser"}


def language(text: str) -> str:
    """'en', 'de' or '?' from common short words."""
    words = re.findall(f"[{_WORD}]+", text)
    if len(words) < 30:
        return "?"
    en = sum(w in _EN for w in words)
    de = sum(w in _DE for w in words)
    if en > 1.5 * de:
        return "en"
    if de > 1.5 * en:
        return "de"
    return "?"
