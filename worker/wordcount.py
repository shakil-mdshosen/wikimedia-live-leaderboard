"""Word counting for created articles, ported from Feather.

A Python port of RIFAT712/feather-lite ``backend/internal/wikitext``
(``htmlcount.go``: ``CountRenderedWords``; ``wikitext.go``: ``CountRefs``), as
of 31 Dec 2026. Since 8 Dec 2026 Feather counts MediaWiki's rendered HTML
instead of cleaning the wikitext, because the wikitext alone cannot tell what a
template shows.

Counted: paragraphs, headings, lists, tables, infobox values and captions.
Not counted: text that templates generate (references, banners, navigation
boxes, hatnotes, the table of contents, infobox labels), numbers, and
Latin-only words on a page whose main script is not Latin (left untranslated).

One difference from Feather is on purpose: Feather counts the latest version of
a submission, this tool counts the version the editor created (see
``worker.poller``).
"""
import re
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser

# Raise this when the counting rules change: saved counts made with other
# rules are then ignored and counted again.
RULES_VERSION = 2

# Classes on text that templates generate rather than the writer.
SKIP_CLASSES = frozenset({
    "reference", "references", "reflist", "mw-references-wrap",
    "ambox", "mbox-small", "navbox", "vertical-navbox",
    "hatnote", "toc", "mw-editsection", "catlinks",
    "infobox-label", "infobox-header",
})

# These end a word: text in two cells, list items or paragraphs is never glued.
BLOCK_TAGS = frozenset({
    "p", "div", "li", "dd", "dt", "td", "th", "tr", "table", "br",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "figcaption", "caption", "ul", "ol", "dl", "blockquote",
})

VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


class _TextCollector(HTMLParser):
    """Collects the text a writer wrote. Input is MediaWiki's own output,
    which is always well formed, so a simple stack of open tags is enough."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stack = []  # (tag, skipped, in_infobox) for every open element

    def handle_starttag(self, tag, attrs):
        _, skipped, in_infobox = self.stack[-1] if self.stack else ("", False, False)
        classes = [c for key, value in attrs if key == "class" for c in (value or "").split()]
        if not skipped:
            skipped = (
                tag in ("style", "script")
                or ("id", "toc") in attrs
                or not SKIP_CLASSES.isdisjoint(classes)
                or (in_infobox and tag == "th")  # labels come from the template
            )
        in_infobox = in_infobox or (tag == "table" and "infobox" in classes)
        if tag in BLOCK_TAGS and not skipped:
            self.parts.append(" ")
        if tag not in VOID_TAGS:
            self.stack.append((tag, skipped, in_infobox))

    def handle_endtag(self, tag):
        if not any(open_tag == tag for open_tag, _, _ in self.stack):
            return
        while self.stack:
            open_tag, skipped, _ = self.stack.pop()
            if open_tag in BLOCK_TAGS and not skipped:
                self.parts.append(" ")
            if open_tag == tag:
                return

    def handle_data(self, data):
        if not (self.stack and self.stack[-1][1]):
            self.parts.append(data)


# Hyphens (লুনা-মেরি), ZWNJ and ZWJ (র‍্যাব), dots (এ.সি.পি.এস.) and
# apostrophes (doesn’t) stay inside a word.
_WORD_JOINERS = frozenset("-.'\u2019\u200c\u200d")


@lru_cache(maxsize=None)
def _is_separator(ch: str) -> bool:
    if ch in _WORD_JOINERS:
        return False
    return ch.isspace() or unicodedata.category(ch)[0] in "PS"


# Main-script candidates in Feather's order, so a tie picks the same script.
SCRIPTS = (
    "LATIN", "BENGALI", "DEVANAGARI", "ARABIC", "CYRILLIC", "GREEK", "HEBREW",
    "GURMUKHI", "GUJARATI", "ORIYA", "TAMIL", "TELUGU", "KANNADA", "MALAYALAM",
    "SINHALA", "ARMENIAN", "GEORGIAN", "ETHIOPIC", "HANGUL",
    "HAN", "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN",
)
COMMON = "COMMON"  # a letter of any other script

# Scripts written without spaces: each letter counts as one word.
NO_SPACE_SCRIPTS = frozenset({"HAN", "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN"})

# Python has no script property, so scripts are read from character names.
# These are the characters whose name does not say their script.
_LATIN_RANGES = (
    (0xAA, 0xAA), (0xBA, 0xBA), (0x2B0, 0x2B8), (0x2E0, 0x2E4), (0x1D2C, 0x1D5C),
    (0x1D62, 0x1D65), (0x1D6B, 0x1D77), (0x1D79, 0x1DBE), (0x2071, 0x2071),
    (0x207F, 0x207F), (0x2090, 0x209C), (0x212A, 0x212B), (0x2132, 0x2132),
)
_SHARED_MARKS = ((0x64B, 0x655), (0x670, 0x670), (0x951, 0x954))
_SHARED_LETTERS = frozenset({0x640, 0x30FC, 0xFF70})
_HAN_MARKS = frozenset({0x3005, 0x303B})


@lru_cache(maxsize=None)
def _script_of(ch: str):
    """Script of a letter or vowel sign (Bengali, Devanagari and Thai write
    vowels as combining marks), or None for anything else. Kana is grouped with
    Han, so a Japanese page has one main script."""
    kind = unicodedata.category(ch)[0]
    if kind not in "LM":
        return None
    code = ord(ch)
    if any(lo <= code <= hi for lo, hi in _SHARED_MARKS):
        return None
    if code in _SHARED_LETTERS:
        return COMMON
    if any(lo <= code <= hi for lo, hi in _LATIN_RANGES):
        return "LATIN"
    if code in _HAN_MARKS:
        return "HAN"
    name = unicodedata.name(ch, "").removeprefix("FULLWIDTH ").removeprefix("HALFWIDTH ")
    first = name.split(" ", 1)[0]
    if first in ("HIRAGANA", "KATAKANA") or name.startswith(("CJK UNIFIED", "CJK COMPATIBILITY")):
        return "HAN"
    if first in SCRIPTS:
        return first
    return None if kind == "M" else COMMON


def _token_words(token: str, main: str) -> int:
    """How many words a token adds: 0 when it holds no letter (numbers, dates)
    or is Latin-only on a non-Latin page."""
    spaced = no_space = 0
    latin_only = True
    for ch in token:
        script = _script_of(ch)
        if script is None:
            continue
        if script != "LATIN":
            latin_only = False
        if script in NO_SPACE_SCRIPTS:
            if unicodedata.category(ch)[0] == "L":  # a Thai tone mark is not a word
                no_space += 1
        else:
            spaced = 1
    if not spaced and not no_space:
        return 0
    if latin_only and main != "LATIN":
        return 0
    return spaced + no_space


def count_rendered_words(page: str) -> int:
    """Count the words a writer wrote in a page, from its rendered HTML."""
    if not page:
        return 0
    collector = _TextCollector()
    collector.feed(page)
    collector.close()
    text = "".join(collector.parts)
    tokens = "".join(" " if _is_separator(ch) else ch for ch in text).split(" ")

    letters = {}
    for ch in text:
        script = _script_of(ch)
        if script:
            letters[script] = letters.get(script, 0) + 1
    main, best = COMMON, letters.get(COMMON, 0)
    for script in SCRIPTS:
        if letters.get(script, 0) > best:
            main, best = script, letters[script]

    return sum(_token_words(token, main) for token in tokens if token)


_RE_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_RE_NOWIKI = re.compile(r"<nowiki\s*>.*?</nowiki\s*>", re.S | re.I)
_RE_REF_TAG = re.compile(r"<ref[\s/>]", re.I)


def count_refs(raw: str) -> int:
    """Count references (<ref> tags) in raw wikitext. A ref inside a comment
    or <nowiki> is not rendered, so it does not count."""
    if not raw:
        return 0
    return len(_RE_REF_TAG.findall(_RE_NOWIKI.sub("", _RE_COMMENTS.sub("", raw))))
