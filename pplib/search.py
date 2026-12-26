"""Diacritic- and symbol-tolerant search with highlight spans."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass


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


def fold_text(text: str) -> tuple[str, list[int]]:
    """Return case-folded text with diacritics removed, plus a map to original indexes."""
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        decomposed = unicodedata.normalize("NFKD", char)
        for piece in decomposed:
            if unicodedata.combining(piece):
                continue
            folded.append(piece.casefold())
            origin.append(index)
    return "".join(folded), origin


def compact_text(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, after folding, so punctuation and spaces do not block a match."""
    folded, origin = fold_text(text)
    compact: list[str] = []
    compact_origin: list[int] = []
    for char, source in zip(folded, origin):
        if char.isalnum():
            compact.append(char)
            compact_origin.append(source)
    return "".join(compact), compact_origin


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
    query = needle.strip()
    if not query or not haystack:
        return []
    spans: list[Span] = []

    folded_hay, folded_origin = fold_text(haystack)
    folded_needle, _ = fold_text(query)
    if folded_needle:
        start = 0
        while True:
            found = folded_hay.find(folded_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(folded_origin, found, found + len(folded_needle)))
            start = found + max(1, len(folded_needle))

    compact_hay, compact_origin = compact_text(haystack)
    compact_needle, _ = compact_text(query)
    if compact_needle and compact_needle != folded_needle:
        start = 0
        while True:
            found = compact_hay.find(compact_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(compact_origin, found, found + len(compact_needle)))
            start = found + max(1, len(compact_needle))
    elif compact_needle and not spans:
        start = 0
        while True:
            found = compact_hay.find(compact_needle, start)
            if found < 0:
                break
            spans.extend(_spans_from_origin(compact_origin, found, found + len(compact_needle)))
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


def search_song(title: str, lyrics: str, query: str) -> SearchHit | None:
    query = query.strip()
    if not query:
        return SearchHit(0, [], [], _snippet(lyrics, []), [])

    title_spans = find_spans(title, query)
    lyric_spans = find_spans(lyrics, query)
    query_tokens = tokens(query)
    title_compact, _ = compact_text(title)
    lyric_compact, _ = compact_text(lyrics)

    token_hits = 0
    if query_tokens:
        for token in query_tokens:
            if token in title_compact or token in lyric_compact:
                token_hits += 1
                if token not in compact_text(query)[0]:
                    pass
        # Highlight each token as well, so a multi-word query still lights up
        # when the words are present but separated by other lyric text.
        if token_hits == len(query_tokens) and not lyric_spans and not title_spans:
            for token in query_tokens:
                title_spans.extend(find_spans(title, token))
                lyric_spans.extend(find_spans(lyrics, token))
            title_spans = _merge_spans(title_spans)
            lyric_spans = _merge_spans(lyric_spans)

    if not title_spans and not lyric_spans and token_hits < len(query_tokens):
        return None
    if not title_spans and not lyric_spans and not query_tokens:
        return None
    if not title_spans and not lyric_spans:
        return None

    score = 0
    query_compact, _ = compact_text(query)
    if title_compact == query_compact:
        score += 1000
    elif title_spans:
        score += 400
    if lyric_spans:
        score += 120
    score += token_hits * 10
    score += min(len(lyric_spans), 8)

    snippet, snippet_spans = _snippet_with_spans(lyrics, lyric_spans)
    return SearchHit(score, title_spans, lyric_spans, snippet, snippet_spans)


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
