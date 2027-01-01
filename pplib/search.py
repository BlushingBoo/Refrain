"""Diacritic- and symbol-tolerant search with highlight spans."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_FOLD_CACHE: dict[str, str] = {}


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass
class SearchHit:
    score: int
    title_spans: list[Span]
    lyric_spans: list[Span]
    snippet: str
    snippet_spans: list[Span]


@dataclass
class PreparedText:
    text: str
    folded: str
    origin: list[int]
    compact: str
    compact_origin: list[int]


def fold_text(text: str) -> tuple[str, list[int]]:
    """Return case-folded text with diacritics removed, plus a map to original indexes."""
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        folded_char = _FOLD_CACHE.get(char)
        if folded_char is None:
            pieces = []
            for piece in unicodedata.normalize("NFKD", char):
                if not unicodedata.combining(piece):
                    pieces.append(piece.casefold())
            folded_char = "".join(pieces)
            _FOLD_CACHE[char] = folded_char
        for piece in folded_char:
            folded.append(piece)
            origin.append(index)
    return "".join(folded), origin


def compact_text(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, after folding, so punctuation and spaces do not block a match."""
    folded, origin = fold_text(text)
    return compact_folded(folded, origin)


def compact_folded(folded: str, origin: list[int]) -> tuple[str, list[int]]:
    compact: list[str] = []
    compact_origin: list[int] = []
    for char, source in zip(folded, origin):
        if char.isalnum():
            compact.append(char)
            compact_origin.append(source)
    return "".join(compact), compact_origin


def prepare_text(text: str) -> PreparedText:
    folded, origin = fold_text(text)
    compact, compact_origin = compact_folded(folded, origin)
    return PreparedText(text, folded, origin, compact, compact_origin)


def _spans_from_origin(origin: list[int], start: int, end: int) -> list[Span]:
    if start >= end or start >= len(origin):
        return []
    spans: list[Span] = []
    run_start = origin[start]
    run_end = origin[start] + 1
    for folded_index in range(start + 1, end):
        source = origin[folded_index]
        if source <= run_end:
            run_end = max(run_end, source + 1)
        else:
            spans.append(Span(run_start, run_end))
            run_start = source
            run_end = source + 1
    spans.append(Span(run_start, run_end))
    return spans


def find_spans(haystack: str, needle: str) -> list[Span]:
    return find_prepared(prepare_text(haystack), needle)


def _contains(haystack: PreparedText, folded_needle: str, compact_needle: str) -> bool:
    if folded_needle and folded_needle in haystack.folded:
        return True
    if compact_needle and compact_needle in haystack.compact:
        return True
    return False


def find_prepared(haystack: PreparedText, needle: str, folded_needle: str | None = None, compact_needle: str | None = None, limit: int | None = None) -> list[Span]:
    query = needle.strip()
    if not query or not haystack.text:
        return []
    spans: list[Span] = []
    if folded_needle is None:
        folded_needle, _ = fold_text(query)
    if compact_needle is None:
        compact_needle, _ = compact_text(query)
    if folded_needle:
        start = 0
        while True:
            found = haystack.folded.find(folded_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(haystack.origin, found, found + len(folded_needle)))
            if limit is not None and len(spans) >= limit:
                return _merge_spans(spans)
            start = found + max(1, len(folded_needle))

    if compact_needle and compact_needle != folded_needle:
        start = 0
        while True:
            found = haystack.compact.find(compact_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(haystack.compact_origin, found, found + len(compact_needle)))
            start = found + max(1, len(compact_needle))
    elif compact_needle and not spans:
        start = 0
        while True:
            found = haystack.compact.find(compact_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(haystack.compact_origin, found, found + len(compact_needle)))
            start = found + max(1, len(compact_needle))

    return _merge_spans(spans)


def _merge_spans(spans: list[Span]) -> list[Span]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda span: (span.start, span.end))
    merged = [ordered[0]]
    for span in ordered[1:]:
        last = merged[-1]
        if span.start <= last.end:
            merged[-1] = Span(last.start, max(last.end, span.end))
        else:
            merged.append(span)
    return merged


def tokens(query: str) -> list[str]:
    folded, _ = fold_text(query)
    parts: list[str] = []
    current: list[str] = []
    for char in folded:
        if char.isalnum():
            current.append(char)
        elif current:
            parts.append("".join(current))
            current = []
    if current:
        parts.append("".join(current))
    return parts


DEFAULT_TITLE_WEIGHT = 70


def search_song(title: str, lyrics: str, query: str, title_weight: int = DEFAULT_TITLE_WEIGHT) -> SearchHit | None:
    return search_prepared(prepare_text(title), prepare_text(lyrics), query, title_weight)


def search_prepared(
    title: PreparedText,
    lyrics: PreparedText,
    query: str,
    title_weight: int = DEFAULT_TITLE_WEIGHT,
) -> SearchHit | None:
    query = query.strip()
    if not query:
        return SearchHit(0, [], [], _snippet(lyrics.text, []), [])

    folded_needle, _ = fold_text(query)
    compact_needle, _ = compact_text(query)
    query_tokens = tokens(query)
    title_hit = _contains(title, folded_needle, compact_needle)
    lyric_hit = _contains(lyrics, folded_needle, compact_needle)
    token_hits = 0
    if query_tokens:
        for token in query_tokens:
            if token in title.compact or token in lyrics.compact:
                token_hits += 1
    if not title_hit and not lyric_hit and token_hits < len(query_tokens):
        return None
    if not title_hit and not lyric_hit and not query_tokens:
        return None

    title_spans = find_prepared(title, query, folded_needle, compact_needle) if title_hit else []
    lyric_spans = find_prepared(lyrics, query, folded_needle, compact_needle, limit=8) if lyric_hit else []
    # Highlight each token as well, so a multi-word query still lights up
    # when the words are present but separated by other lyric text.
    if query_tokens and token_hits == len(query_tokens) and not lyric_spans and not title_spans:
        for token in query_tokens:
            title_spans.extend(find_prepared(title, token))
            lyric_spans.extend(find_prepared(lyrics, token, limit=8))
        title_spans = _merge_spans(title_spans)
        lyric_spans = _merge_spans(lyric_spans)
    elif query_tokens and not title_spans:
        for token in query_tokens:
            if token in title.compact:
                title_spans.extend(find_prepared(title, token))
        title_spans = _merge_spans(title_spans)

    if not title_spans and not lyric_spans:
        return None

    score = _rank_score(
        title,
        lyrics,
        folded_needle,
        compact_needle,
        query_tokens,
        title_hit,
        lyric_hit,
        lyric_spans,
        title_weight,
    )

    snippet, snippet_spans = _snippet_with_spans(lyrics.text, lyric_spans)
    return SearchHit(score, title_spans, lyric_spans, snippet, snippet_spans)


def _rank_score(
    title: PreparedText,
    lyrics: PreparedText,
    folded_needle: str,
    compact_needle: str,
    query_tokens: list[str],
    title_hit: bool,
    lyric_hit: bool,
    lyric_spans: list[Span],
    title_weight: int,
) -> int:
    title_tokens = sum(1 for token in query_tokens if token in title.compact)
    lyric_tokens = sum(1 for token in query_tokens if token in lyrics.compact)
    title_points = 0.0
    if compact_needle and title.compact == compact_needle:
        title_points = 100
    elif title_hit:
        title_points = 62
        if _starts_with(title, folded_needle, compact_needle):
            title_points += 12
    elif query_tokens and title_tokens:
        title_points = 18 * title_tokens / len(query_tokens)
        if title.compact.startswith(query_tokens[0]):
            title_points += 6

    lyric_points = 0.0
    if lyric_hit:
        lyric_points = 36 + min(len(lyric_spans), 8)
    elif query_tokens and lyric_tokens:
        lyric_points = 10 * lyric_tokens / len(query_tokens)

    weight = max(0, min(100, int(title_weight))) / 100
    title_factor = 0.35 + weight * 1.3
    lyric_factor = 1.25 - weight * 0.7
    return int(round(title_points * title_factor * 10 + lyric_points * lyric_factor * 10))


def _starts_with(haystack: PreparedText, folded_needle: str, compact_needle: str) -> bool:
    if folded_needle and haystack.folded.startswith(folded_needle):
        return True
    if compact_needle and haystack.compact.startswith(compact_needle):
        return True
    return False


def _snippet(lyrics: str, spans: list[Span], radius: int = 70) -> str:
    text, _ = _snippet_with_spans(lyrics, spans, radius)
    return text


def _snippet_with_spans(lyrics: str, spans: list[Span], radius: int = 70) -> tuple[str, list[Span]]:
    flat = lyrics.replace("\n", " ")
    if not flat:
        return "", []
    if not spans:
        clipped = flat[: radius * 2]
        if len(flat) > len(clipped):
            clipped += "…"
        return clipped, []
    start = max(0, spans[0].start - radius)
    end = min(len(flat), spans[0].end + radius)
    prefix = "…" if start else ""
    suffix = "…" if end < len(flat) else ""
    snippet = prefix + flat[start:end] + suffix
    shift = len(prefix) - start
    adjusted = []
    for span in spans:
        if span.end <= start or span.start >= end:
            continue
        adjusted.append(Span(max(span.start, start) + shift, min(span.end, end) + shift))
    return snippet, adjusted


def highlight_html(text: str, spans: list[Span]) -> str:
    if not text:
        return ""
    escaped_parts: list[str] = []
    cursor = 0
    for span in _merge_spans(spans):
        start = max(0, min(len(text), span.start))
        end = max(start, min(len(text), span.end))
        escaped_parts.append(_escape(text[cursor:start]))
        escaped_parts.append("<span style=\"background:#f0c14b;color:#1c1f24;\">")
        escaped_parts.append(_escape(text[start:end]))
        escaped_parts.append("</span>")
        cursor = end
    escaped_parts.append(_escape(text[cursor:]))
    return "".join(escaped_parts).replace("\n", "<br>")


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
