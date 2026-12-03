"""Word counting for created articles, ported from Feather.

This is a Python port of the word-count logic in RIFAT712/feather-lite
(``backend/internal/wikitext/wikitext.go``: ``CleanWikitext`` /
``CountWords`` / ``CountRefs`` / ``IsScriptioContinua``). Feather counts the
words of an article from its creation revision's wikitext; we do the same —
see ``worker.poller.fetch_user_stats`` — so the numbers here match the
numbers Feather reports for the same article.

How it counts: strip comments, math, references, templates (balanced
``{{...}}`` removal, nesting included), tables and other non-prose markup
from the raw wikitext, then split what is left on whitespace and count the
tokens containing at least one letter or digit. Punctuation — including the
Bengali danda (।) — separates words.

Known limitation, same as upstream: ``IsScriptioContinua`` exists but is
never called by the counting path, so CJK / Thai / Lao / Khmer text (scripts
without spaces) undercounts. It is ported here for completeness.
"""
import re

_RE_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_RE_MATH = re.compile(r"<math\b[^>]*>.*?</math\s*>", re.S | re.I)
# Refs: self-closing ones (<ref name="x" />) must go first and a paired
# ref may only open at a tag that is not self-closing. (Feather comment:
# the old pattern <ref.*?>.*?</ref> started at <ref name="x"/> and deleted
# all prose up to the next </ref>.)
_RE_REF_SELF = re.compile(r"<ref\b[^>]*/\s*>", re.I)
_RE_REF_PAIRED = re.compile(r"<ref\b[^>]*>.*?</ref\s*>", re.S | re.I)
_RE_REF_STRAY = re.compile(r"</?ref\b[^>]*>", re.I)
_RE_REFERENCES = re.compile(
    r"<references\b[^>]*/\s*>|<references\b[^>]*>.*?</references\s*>", re.S | re.I
)
_RE_NAMESPACED_LINK_LINE = re.compile(r"^[ \t]*\[\[[^\[\]|\n]+:[^\[\]\n]*\]\][ \t]*$", re.M)
_RE_MEDIA_LINKS = re.compile(
    r"\[\[[^\[\]|\n]*?:[^\[\]\n]*?\.(?:jpe?g|png|gif|svg|webp|tiff?|bmp|xcf|ogg|oga|ogv|mp3|mp4|wav|flac|webm|pdf|djvu).*?\]\]",
    re.S | re.I,
)
_RE_OPAQUE_BLOCKS = re.compile(
    r"<(gallery|timeline|syntaxhighlight|source|score|graph|mapframe|maplink|imagemap)\b[^>]*>.*?</(gallery|timeline|syntaxhighlight|source|score|graph|mapframe|maplink|imagemap)>",
    re.S | re.I,
)
_RE_TABLE_OPEN = re.compile(r"^\s*\{\|.*$", re.M)
_RE_TABLE_ROW = re.compile(r"^\s*\|-.*$", re.M)
_RE_TABLE_CLOSE = re.compile(r"^\s*\|\}.*$", re.M)
_RE_CELL_ATTRS = re.compile(r"^([!|]{1,2})[^|\n]*?=[^|\n]*?\|([^|\n]|$)", re.M)
_RE_INLINE_CELL_ATTRS = re.compile(r"(?:\|\||!!)[^|\n]*?=[^|\n]*?\|([^|\n]|$)")
_RE_URL = re.compile(r"(?:https?:)?//\S+|\bwww\.[^\s|\]]+", re.I)
_RE_HTML_TAG = re.compile(r"<[^>]+>")
_RE_HEADING = re.compile(r"^==+.*==+$", re.M)
_RE_LIST_MARKER = re.compile(r"^[;:*#]+", re.M)
_RE_PUNCTUATION = re.compile(r"[।॥\.,\?\!\(\)\[\]\{\}:;=\-_\|\"«»“”‘’…、。！？，]")
_RE_REF_TAG = re.compile(r"<ref[\s/>]", re.I)


def strip_templates(text: str) -> str:
    """Remove every {{...}} call, contents and all, nesting included."""
    if not text:
        return ""
    spans = []
    depth = 0
    start = 0
    i = 0
    length = len(text)
    while i < length - 1:
        pair = text[i : i + 2]
        if pair == "{{":
            if depth == 0:
                start = i
            depth += 1
            i += 2
            continue
        if pair == "}}" and depth > 0:
            depth -= 1
            i += 2
            if depth == 0:
                spans.append((start, i))
            continue
        i += 1
    if not spans:
        return text
    out = []
    cursor = 0
    for s, e in spans:
        out.append(text[cursor:s])
        out.append(" ")  # Space prevents adjacent words from merging
        cursor = e
    out.append(text[cursor:])
    return "".join(out)


def clean_wikitext(raw: str) -> str:
    """Clean raw wikitext into plain prose suitable for word counting."""
    if not raw:
        return ""
    text = _RE_COMMENTS.sub("", raw)
    text = _RE_MATH.sub(" ", text)
    text = _RE_REFERENCES.sub(" ", text)
    text = _RE_REF_SELF.sub(" ", text)
    text = _RE_REF_PAIRED.sub(" ", text)
    text = _RE_REF_STRAY.sub(" ", text)
    text = _RE_OPAQUE_BLOCKS.sub(" ", text)
    text = _RE_NAMESPACED_LINK_LINE.sub("", text)
    text = _RE_MEDIA_LINKS.sub("", text)
    text = strip_templates(text)

    # Tables after templates
    text = _RE_TABLE_OPEN.sub(" ", text)
    text = _RE_TABLE_ROW.sub(" ", text)
    text = _RE_TABLE_CLOSE.sub(" ", text)
    text = _RE_CELL_ATTRS.sub(r" \2", text)
    text = _RE_INLINE_CELL_ATTRS.sub(r" \1", text)
    text = _RE_URL.sub(" ", text)
    text = _RE_HTML_TAG.sub(" ", text)

    text = text.replace("'''", "")
    text = text.replace("''", "")

    text = _RE_HEADING.sub("", text)
    text = _RE_LIST_MARKER.sub("", text)

    # Link syntax: pipes become spaces so [[Target|Label]] contributes "Label"
    text = _RE_PUNCTUATION.sub(" ", text)
    return text


def has_word_token(token: str) -> bool:
    """Check whether a token contains at least one letter or digit."""
    return any(ch.isalpha() or ch.isdecimal() for ch in token)


def count_words(raw: str) -> int:
    """Clean raw wikitext and count valid prose words (whitespace-delimited)."""
    tokens = clean_wikitext(raw).split()
    return sum(1 for t in tokens if has_word_token(t))


def count_refs(raw: str) -> int:
    """Count the number of references (<ref> tags) in raw wikitext."""
    if not raw:
        return 0
    return len(_RE_REF_TAG.findall(raw))


def is_scriptio_continua(text: str, threshold: float = 0.2) -> bool:
    """True if text is primarily scripts without spaces (CJK, Thai, Lao, Khmer)."""
    if not text:
        return False
    if threshold <= 0:
        threshold = 0.2
    sample = text[:4000]
    letters = 0
    continua = 0
    for r in sample:
        if r.isalpha():
            letters += 1
            o = ord(r)
            if (
                (0x3040 <= o <= 0x30FF)
                or (0x3400 <= o <= 0x4DBF)
                or (0x4E00 <= o <= 0x9FFF)
                or (0xF900 <= o <= 0xFAFF)
                or (0x0E00 <= o <= 0x0E7F)  # Thai
                or (0x0E80 <= o <= 0x0EFF)  # Lao
                or (0x1780 <= o <= 0x17FF)  # Khmer
            ):
                continua += 1
    if letters == 0:
        return False
    return continua / letters >= threshold
