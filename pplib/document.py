"""Read and update ProPresenter song files."""

from __future__ import annotations

import base64
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from pplib.rtf import looks_like_rtf, rtf_to_text, text_to_rtf
from pplib.wire import (
    Field,
    Message,
    decode_text,
    make_field_message,
    make_field_string,
    parse_message,
    serialize_message,
    set_bytes,
    try_parse,
    uuid_string,
)

SONG_SUFFIXES = {".pro", ".pro4", ".pro5", ".pro6"}


@dataclass
class SlideText:
    group: str
    text: str
    # Location used when writing the edited text back.
    kind: str
    ref: object


@dataclass
class SongDocument:
    path: Path
    title: str
    library: str
    format: str
    uuid: str
    slides: list[SlideText] = field(default_factory=list)
    error: str = ""

    @property
    def lyrics(self) -> str:
        blocks = []
        for slide in self.slides:
            if slide.text.strip():
                blocks.append(slide.text)
        return "\n".join(blocks)


def load_song(path: Path, library_root: Path | None = None) -> SongDocument:
    library = _library_name(path, library_root)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return SongDocument(path, path.stem, library, "unreadable", "", error=str(exc))
    suffix = path.suffix.lower()
    if suffix in {".pro4", ".pro5", ".pro6"} or data.lstrip().startswith(b"<?xml") or data.lstrip().startswith(b"<RV"):
        return _load_xml(path, data, library)
    return _load_pro(path, data, library)


def save_song(song: SongDocument, slide_texts: list[str]) -> None:
    if len(slide_texts) != len(song.slides):
        raise ValueError("Slide count changed during edit")
    if song.format == "pro":
        _write_pro_texts(song.path, slide_texts)
    elif song.format == "xml":
        _save_xml(song, slide_texts)
    else:
        raise ValueError(f"Cannot edit {song.path.name}")
    for slide, text in zip(song.slides, slide_texts):
        slide.text = text


def _library_name(path: Path, library_root: Path | None) -> str:
    if library_root is None:
        return path.parent.name
    try:
        relative = path.parent.relative_to(library_root)
    except ValueError:
        return path.parent.name
    if str(relative) == ".":
        return library_root.name
    return relative.parts[0]


def read_selected_arrangement(path: Path) -> tuple[str, str]:
    """Return the arrangement ProPresenter uses for this song, if the file records one."""
    if path.suffix.lower() != ".pro" or not path.is_file():
        return "", ""
    message = try_parse(path.read_bytes(), verify=False)
    if message is None:
        return "", ""
    selected = uuid_string(message.message(10))
    arrangements: list[tuple[str, str]] = []
    for arrangement in message.messages(11):
        arrangement_uuid = uuid_string(arrangement.message(1))
        if arrangement_uuid:
            arrangements.append((arrangement_uuid, arrangement.string(2)))
    if selected:
        for arrangement_uuid, name in arrangements:
            if arrangement_uuid.casefold() == selected.casefold():
                return arrangement_uuid, name
        return selected, ""
    if arrangements:
        return arrangements[0]
    return "", ""


def _load_pro(path: Path, data: bytes, library: str) -> SongDocument:
    message = try_parse(data, verify=False)
    if message is None:
        return SongDocument(path, path.stem, library, "pro", "", error="Not a readable ProPresenter document")
    title = message.string(3) or path.stem
    song_uuid = uuid_string(message.message(2))
    slides = _slides_from_presentation(message)
    if not slides:
        slides = _fallback_rtf_slides(message)
    return SongDocument(path, title, library, "pro", song_uuid, slides)


def _slides_from_presentation(presentation: Message, repair_leading_stars: bool = True) -> list[SlideText]:
    groups = _group_names(presentation)
    slides: list[SlideText] = []
    for cue_field in presentation.all(13):
        if cue_field.children is None:
            continue
        cue = Message(cue_field.children)
        cue_id = uuid_string(cue.message(1))
        group = groups.get(cue_id, "")
        for action_field in cue.all(10):
            if action_field.children is None:
                continue
            action = Message(action_field.children)
            slide_field = action.first(23)
            if slide_field is None or slide_field.children is None:
                continue
            slide_type = Message(slide_field.children)
            presentation_slide_field = slide_type.first(2)
            if presentation_slide_field is None or presentation_slide_field.children is None:
                continue
            presentation_slide = Message(presentation_slide_field.children)
            base_field = presentation_slide.first(1)
            if base_field is None or base_field.children is None:
                continue
            base = Message(base_field.children)
            for rtf_field in _rtf_fields_in_slide(base):
                slides.append(
                    SlideText(group, rtf_to_text(rtf_field.data, repair_leading_stars), "pro", rtf_field)
                )
    return slides


def _rtf_fields_in_slide(base: Message) -> list[Field]:
    found: list[Field] = []
    for element_field in base.all(1):
        if element_field.children is None:
            continue
        element = Message(element_field.children)
        graphics_field = element.first(1)
        if graphics_field is None or graphics_field.children is None:
            continue
        graphics = Message(graphics_field.children)
        text_field = graphics.first(13)
        if text_field is None or text_field.children is None:
            continue
        text = Message(text_field.children)
        rtf_field = text.first(5)
        if rtf_field is None or rtf_field.wire_type != 2:
            continue
        if rtf_field.data and not looks_like_rtf(rtf_field.data) and rtf_field.children is not None:
            continue
        found.append(rtf_field)
    return found


def _group_names(presentation: Message) -> dict[str, str]:
    names: dict[str, str] = {}
    for cue_group_field in presentation.all(12):
        if cue_group_field.children is None:
            continue
        cue_group = Message(cue_group_field.children)
        group_message = cue_group.message(1)
        name = group_message.string(2) if group_message else ""
        if not name and group_message:
            name = group_message.string(6)
        for ident_field in cue_group.all(2):
            if ident_field.children is None:
                continue
            cue_id = uuid_string(Message(ident_field.children))
            if cue_id:
                names[cue_id] = name
    return names


def _fallback_rtf_slides(message: Message, repair_leading_stars: bool = True) -> list[SlideText]:
    slides: list[SlideText] = []

    def walk(node: Message) -> None:
        for item in node.fields:
            if item.wire_type == 2 and looks_like_rtf(item.data):
                slides.append(SlideText("", rtf_to_text(item.data, repair_leading_stars), "pro", item))
            elif item.children is not None:
                walk(Message(item.children))

    walk(message)
    return slides


def stored_slide_texts(song: SongDocument) -> list[str]:
    """Return slide text as stored, including leading stars an earlier save wrote."""
    if song.format != "pro" or not song.path.is_file():
        return [slide.text for slide in song.slides]
    try:
        data = song.path.read_bytes()
        message = try_parse(data, verify=False)
        if message is None:
            return [slide.text for slide in song.slides]
        slides = _slides_from_presentation(message, repair_leading_stars=False)
        if not slides:
            slides = _fallback_rtf_slides(message, repair_leading_stars=False)
        return [slide.text for slide in slides]
    except OSError:
        return [slide.text for slide in song.slides]


def _write_pro_texts(path: Path, slide_texts: list[str]) -> None:
    data = path.read_bytes()
    message = parse_message(data)
    slides = _slides_from_presentation(message)
    if not slides:
        slides = _fallback_rtf_slides(message)
    if len(slides) != len(slide_texts):
        raise ValueError(f"{path.name} changed on disk; rescan before saving")
    for slide, text in zip(slides, slide_texts):
        rtf_field: Field = slide.ref  # type: ignore[assignment]
        stored = rtf_to_text(rtf_field.data, repair_leading_stars=False)
        if slide.text == text and stored == text:
            continue
        set_bytes(rtf_field, text_to_rtf(text, rtf_field.data))
    _atomic_write(path, serialize_message(message))


def _all_rtf_fields(message: Message) -> list[Field]:
    found: list[Field] = []

    def walk(node: Message) -> None:
        for item in node.fields:
            if item.wire_type == 2 and looks_like_rtf(item.data):
                found.append(item)
            elif item.children is not None:
                walk(Message(item.children))

    walk(message)
    return found


def _load_xml(path: Path, data: bytes, library: str) -> SongDocument:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        return SongDocument(path, path.stem, library, "xml", "", error=f"XML error: {exc}")
    title = root.attrib.get("name") or root.attrib.get("CCLISongTitle") or path.stem
    song_uuid = root.attrib.get("uuid") or root.attrib.get("UUID") or ""
    return SongDocument(path, title, library, "xml", song_uuid, _xml_slides(root))


def _xml_slides(root: ET.Element) -> list[SlideText]:
    slides: list[SlideText] = []
    for grouping in root.iter():
        if _local(grouping.tag) != "RVSlideGrouping":
            continue
        group = grouping.attrib.get("name", "")
        for slide in list(grouping):
            # Slides live in the grouping's slides array; walk that subtree only.
            for node in slide.iter():
                if _local(node.tag) != "RVDisplaySlide":
                    continue
                for element in node.iter():
                    if _local(element.tag) != "RVTextElement":
                        continue
                    plain = _nsstring(element, "PlainText")
                    rtf = _nsstring(element, "RTFData")
                    flow = _nsstring(element, "WinFlowData")
                    text = plain or (rtf_to_text(rtf) if rtf else "") or _flow_to_text(flow)
                    slides.append(SlideText(group, text, "xml", element))
    return slides


def _save_xml(song: SongDocument, slide_texts: list[str]) -> None:
    tree = ET.parse(song.path)
    slides = _xml_slides(tree.getroot())
    if len(slides) != len(slide_texts):
        raise ValueError(f"{song.path.name} changed on disk; rescan before saving")
    for slide, text in zip(slides, slide_texts):
        element: ET.Element = slide.ref  # type: ignore[assignment]
        if slide.text != text:
            _write_xml_element(element, text)
    temporary = song.path.with_name(song.path.name + ".tmp")
    tree.write(temporary, encoding="utf-8", xml_declaration=True)
    temporary.replace(song.path)


def _write_xml_element(element: ET.Element, text: str) -> None:
    existing_rtf = _nsstring(element, "RTFData")
    _set_nsstring(element, "PlainText", text)
    _set_nsstring(element, "RTFData", text_to_rtf(text, existing_rtf).decode("ascii"))
    flow = _nsstring(element, "WinFlowData")
    if flow or _ns_node(element, "WinFlowData") is not None:
        _set_nsstring(element, "WinFlowData", _text_to_flow(text, flow))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _ns_node(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if _local(child.tag) == "NSString" and child.attrib.get("rvXMLIvarName") == name:
            return child
    return None


def _nsstring(element: ET.Element, name: str) -> str:
    node = _ns_node(element, name)
    if node is None or not node.text:
        return ""
    raw = node.text.strip()
    try:
        decoded = base64.b64decode(raw)
    except Exception:
        return raw
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return decoded.decode(encoding)
        except UnicodeDecodeError:
            continue
    return decoded.decode("utf-8", errors="replace")


def _set_nsstring(element: ET.Element, name: str, text: str) -> None:
    node = _ns_node(element, name)
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    if node is None:
        node = ET.SubElement(element, "NSString")
        node.set("rvXMLIvarName", name)
    node.text = encoded


def _flow_to_text(flow: str) -> str:
    if not flow:
        return ""
    try:
        root = ET.fromstring(flow)
    except ET.ParseError:
        return ""
    lines: list[str] = []
    for paragraph in root.iter():
        if _local(paragraph.tag) != "Paragraph":
            continue
        bits = []
        for node in paragraph.iter():
            if node.text and _local(node.tag) in {"Run", "Paragraph"}:
                bits.append(node.text)
            if node.tail and _local(node.tag) == "Run":
                bits.append(node.tail)
        lines.append("".join(bits))
    return "\n".join(lines)


def _text_to_flow(text: str, template: str) -> str:
    font = "Arial"
    size = "48"
    color = "#FFFFFFFF"
    align = "Center"
    if template:
        try:
            root = ET.fromstring(template)
            for node in root.iter():
                if _local(node.tag) == "Paragraph":
                    align = node.attrib.get("TextAlignment", align)
                if _local(node.tag) == "Run":
                    font = node.attrib.get("FontFamily", font)
                    size = node.attrib.get("FontSize", size)
                    color = node.attrib.get("Foreground", color)
                    break
        except ET.ParseError:
            pass
    paragraphs = []
    for line in text.split("\n"):
        safe = (
            line.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        paragraphs.append(
            f'<Paragraph TextAlignment="{align}"><Run FontFamily="{font}" FontSize="{size}" Foreground="{color}">{safe}</Run></Paragraph>'
        )
    body = "".join(paragraphs) or '<Paragraph TextAlignment="Center"><Run></Run></Paragraph>'
    return (
        '<FlowDocument xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" '
        f'PagePadding="0,0,0,0" AllowDrop="True">{body}</FlowDocument>'
    )


def new_uuid() -> str:
    return str(uuid.uuid4()).upper()


def _atomic_write(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


# serialize helpers imported for playlist writer
__all__ = [
    "SONG_SUFFIXES",
    "SongDocument",
    "SlideText",
    "load_song",
    "save_song",
    "decode_text",
    "make_field_message",
    "make_field_string",
]
