"""Mass text corrections with a preview step."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


ROMANIAN_MODERN = str.maketrans(
    {
        "ş": "ș",
        "Ş": "Ș",
        "ţ": "ț",
        "Ţ": "Ț",
        "\u015f": "ș",
        "\u015e": "Ș",
        "\u0163": "ț",
        "\u0162": "Ț",
    }
)


@dataclass
class EditSpec:
    find: str = ""
    replace: str = ""
    regex: bool = False
    case_sensitive: bool = False
    trim_lines: bool = False
    modern_romanian: bool = False
    collapse_spaces: bool = False
    repeat_brackets: bool = False
    whole_word: bool = False


@dataclass
class SlideChange:
    song_path: str
    song_title: str
    group: str
    slide_index: int
    before: str
    after: str


@dataclass
class PreviewResult:
    changes: list[SlideChange] = field(default_factory=list)
    songs_touched: int = 0
    error: str = ""


def apply_spec(text: str, spec: EditSpec) -> str:
    updated = text
    if spec.modern_romanian:
        updated = updated.translate(ROMANIAN_MODERN)
        updated = updated.replace("s\u0326", "ș").replace("S\u0326", "Ș")
        updated = updated.replace("t\u0326", "ț").replace("T\u0326", "Ț")
        updated = updated.replace("s\u0327", "ș").replace("S\u0327", "Ș")
        updated = updated.replace("t\u0327", "ț").replace("T\u0327", "Ț")
    if spec.find:
        updated = _replace(updated, spec)
    if spec.collapse_spaces:
        updated = "\n".join(re.sub(r"[^\S\n]{2,}", " ", line) for line in updated.split("\n"))
    if spec.trim_lines:
        updated = "\n".join(line.strip(" \t\u00a0\u200b\uFEFF") for line in updated.split("\n"))
    if spec.repeat_brackets:
        updated = "\n".join(fix_repeat_brackets(line) for line in updated.split("\n"))
    return updated


def fix_repeat_brackets(line: str) -> str:
    """Normalize /: and :/ repeat marks on one lyric line."""
    updated = re.sub(r"/\s*:", "/:", line)
    updated = re.sub(r":\s*/", ":/", updated)
    updated = re.sub(r"/:[^\S\n]+", "/: ", updated)
    updated = re.sub(r"/:(?=\S)", "/: ", updated)
    updated = re.sub(r"[^\S\n]+:/", " :/", updated)
    updated = re.sub(r"(?<=\S)(?<!/):/", " :/", updated)
    return updated


def compile_pattern(spec: EditSpec) -> re.Pattern[str] | None:
    if not spec.find:
        return None
    flags = re.MULTILINE
    if not spec.case_sensitive:
        flags |= re.IGNORECASE
    source = spec.find if spec.regex else re.escape(spec.find)
    if spec.whole_word and not spec.regex:
        source = rf"\b{source}\b"
    return re.compile(source, flags)


def _replace(text: str, spec: EditSpec) -> str:
    pattern = compile_pattern(spec)
    if pattern is None:
        return text
    replacement = spec.replace if spec.regex else spec.replace.replace("\\", "\\\\")
    if not spec.regex:
        return pattern.sub(lambda _match: spec.replace, text)
    return pattern.sub(replacement, text)


def spec_error(spec: EditSpec) -> str:
    if (
        not spec.find
        and not spec.trim_lines
        and not spec.modern_romanian
        and not spec.collapse_spaces
        and not spec.repeat_brackets
    ):
        return "Choose a correction, or enter text to find."
    if spec.find:
        try:
            compile_pattern(spec)
        except re.error as exc:
            return f"That regular expression is not valid: {exc}"
    return ""
