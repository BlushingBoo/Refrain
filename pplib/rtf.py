"""Read and rewrite the RTF that ProPresenter stores on each slide."""

from __future__ import annotations

import re

_DESTINATIONS = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "object",
    "header",
    "footer",
    "listtable",
    "listoverridetable",
    "revtbl",
    "expandedcolortbl",
    "datastore",
    "themedata",
    "colorschememapping",
    "latentstyles",
    "xmlnstbl",
}


def rtf_to_text(rtf: str | bytes, repair_leading_stars: bool = True) -> str:
    if isinstance(rtf, bytes):
        raw = rtf.decode("latin-1")
    else:
        raw = rtf
    if not raw.startswith("{\\rtf"):
        return raw.replace("\r\n", "\n").replace("\r", "\n")

    out: list[str] = []
    i = 0
    n = len(raw)
    skip_depth = 0
    uc_skip = 1
    # After a \uN escape, RTF asks the reader to skip the next `uc` fallback chars.
    pending_skip = 0
    codepage = "cp1252"

    def decode_hex(hex_pair: str) -> str:
        try:
            return bytes([int(hex_pair, 16)]).decode(codepage, errors="replace")
        except ValueError:
            return ""

    while i < n:
        ch = raw[i]
        if ch == "{":
            if skip_depth:
                skip_depth += 1
            i += 1
            continue
        if ch == "}":
            if skip_depth:
                skip_depth -= 1
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = raw[i]
            if nxt in "{}\\":
                if not skip_depth and pending_skip == 0:
                    out.append(nxt)
                elif pending_skip:
                    pending_skip -= 1
                i += 1
                continue
            if nxt == "'":
                hex_pair = raw[i + 1 : i + 3]
                i += 3
                if skip_depth:
                    continue
                if pending_skip:
                    pending_skip -= 1
                    continue
                out.append(decode_hex(hex_pair))
                continue
            if nxt in "\r\n":
                i += 1
                continue
            if nxt == "*":
                # {\* ...} is an ignorable destination. ProPresenter writes three of
                # these before the lyric; treating * as text puts *** on the slide.
                i += 1
                skip_depth = max(skip_depth, 1)
                continue
            # Control word.
            start = i
            while i < n and raw[i].isalpha():
                i += 1
            word = raw[start:i]
            sign = 1
            if i < n and raw[i] == "-":
                sign = -1
                i += 1
            num_start = i
            while i < n and raw[i].isdigit():
                i += 1
            number = None
            if i > num_start:
                number = sign * int(raw[num_start:i])
            if i < n and raw[i] == " ":
                i += 1
            if word in _DESTINATIONS or word == "upr":
                skip_depth = max(skip_depth, 1)
                continue
            if skip_depth:
                continue
            if word == "ansicpg" and number:
                codepage = f"cp{number}"
                continue
            if word == "uc" and number is not None:
                uc_skip = max(0, number)
                continue
            if word == "u" and number is not None:
                code = number if number >= 0 else number + 65536
                if pending_skip == 0:
                    out.append(chr(code))
                pending_skip = uc_skip
                continue
            if pending_skip:
                # Control words do not count as the fallback character.
                pass
            if word in {"par", "line", "sect"}:
                out.append("\n")
            elif word == "tab":
                out.append("\t")
            elif word in {"emdash"}:
                out.append("—")
            elif word in {"endash"}:
                out.append("–")
            elif word in {"lquote"}:
                out.append("‘")
            elif word in {"rquote"}:
                out.append("’")
            elif word in {"ldblquote"}:
                out.append("“")
            elif word in {"rdblquote"}:
                out.append("”")
            elif word == "bullet":
                out.append("•")
            continue
        if ch in "\r\n":
            i += 1
            continue
        if skip_depth:
            i += 1
            continue
        if pending_skip:
            pending_skip -= 1
            i += 1
            continue
        out.append(ch)
        i += 1

    text = "".join(out)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # RTF often ends with a paragraph mark that is not part of the lyric.
    if text.endswith("\n"):
        text = text[:-1]
    if repair_leading_stars:
        return _drop_written_leading_stars(raw, text)
    return text


def _drop_written_leading_stars(raw: str, text: str) -> str:
    """Remove leading *** that an earlier save wrote after misreading ProPresenter RTF.

    Asterisks that are actually part of the lyric, including later in the line, stay.
    """
    if "{\\*" not in raw:
        return text
    while text.startswith("***"):
        text = text[3:]
        if text.startswith(" "):
            text = text[1:]
    return text


def text_to_rtf(text: str, template: str | bytes | None = None) -> bytes:
    """Rebuild RTF, keeping the template's font and paragraph header when possible."""
    preamble = _preamble(template)
    body = _escape_rtf(text)
    return (preamble + body + "}").encode("ascii")


def _first_lyric_index(raw: str) -> int:
    """Return the raw index where visible slide text begins."""
    i = 0
    n = len(raw)
    skip_depth = 0
    while i < n:
        ch = raw[i]
        if ch == "{":
            if skip_depth:
                skip_depth += 1
            i += 1
            continue
        if ch == "}":
            if skip_depth:
                skip_depth -= 1
            i += 1
            continue
        if ch == "\\":
            start = i
            i += 1
            if i >= n:
                break
            nxt = raw[i]
            if nxt in "{}\\'":
                if not skip_depth:
                    return start
                i += 3 if nxt == "'" else 2
                continue
            if nxt in "\r\n":
                i += 1
                continue
            if nxt == "*":
                i += 1
                skip_depth = max(skip_depth, 1)
                continue
            while i < n and raw[i].isalpha():
                i += 1
            word = raw[start + 1 : i]
            if i < n and raw[i] == "-":
                i += 1
            while i < n and raw[i].isdigit():
                i += 1
            if i < n and raw[i] == " ":
                i += 1
            if word in _DESTINATIONS or word == "upr" or word == "*":
                skip_depth = max(skip_depth, 1)
                continue
            if skip_depth:
                continue
            if word in {"u", "par", "line", "sect", "tab", "emdash", "endash", "lquote", "rquote", "ldblquote", "rdblquote", "bullet"}:
                return start
            continue
        if ch in "\r\n":
            i += 1
            continue
        if skip_depth:
            i += 1
            continue
        return i
    return n


def _preamble(template: str | bytes | None) -> str:
    default = (
        "{\\rtf1\\ansi\\ansicpg1252\\deff0"
        "{\\fonttbl{\\f0\\fnil Arial;}}"
        "{\\colortbl;\\red255\\green255\\blue255;}"
        "\\viewkind4\\uc1\\pard\\qc\\f0\\fs48 "
    )
    if template is None:
        return default
    raw = template.decode("latin-1") if isinstance(template, bytes) else template
    if not raw.startswith("{\\rtf"):
        return default
    # Stop before the first lyric character. \u escapes are lyric text, not formatting.
    end = _first_lyric_index(raw)
    if end <= 0 or end >= len(raw):
        return default
    preamble = raw[:end]
    if not preamble.endswith(" "):
        preamble += " "
    # Preamble must stay ASCII; drop anything that is not.
    try:
        preamble.encode("ascii")
    except UnicodeEncodeError:
        return default
    if preamble.count("{") <= preamble.count("}"):
        return default
    return preamble


def _escape_rtf(text: str) -> str:
    parts: list[str] = []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    for index, line in enumerate(lines):
        if index:
            parts.append("\\par\n")
        for ch in line:
            code = ord(ch)
            if ch in "\\{}":
                parts.append("\\" + ch)
            elif code < 128:
                parts.append(ch)
            else:
                signed = code if code < 32768 else code - 65536
                parts.append(f"\\u{signed}?")
    return "".join(parts)


def looks_like_rtf(data: bytes) -> bool:
    return data.startswith(b"{\\rtf")
