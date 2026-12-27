"""Build small ProPresenter files for tests and for trying the app."""

from __future__ import annotations

import base64
from pathlib import Path

from pplib.rtf import text_to_rtf
from pplib.wire import (
    Message,
    make_field_message,
    make_field_string,
    make_field_varint,
    serialize_message,
)


MASTER_ARRANGEMENT_UUID = "55555555-5555-5555-5555-555555555555"


def write_pro(
    path: Path,
    title: str,
    slides: list[tuple[str, str]],
    song_uuid: str = "11111111-1111-1111-1111-111111111111",
    arrangement_uuid: str = MASTER_ARRANGEMENT_UUID,
) -> None:
    cues = []
    groups: dict[str, list[str]] = {}
    for index, (group, text) in enumerate(slides):
        cue_id = f"22222222-2222-2222-2222-{index:012d}"
        groups.setdefault(group, []).append(cue_id)
        cues.append(_cue(cue_id, text))
    presentation = Message(
        [
            make_field_message(2, Message([make_field_string(1, song_uuid)])),
            make_field_string(3, title),
            make_field_message(10, Message([make_field_string(1, arrangement_uuid)])),
        ]
    )
    for group_index, (group, cue_ids) in enumerate(groups.items()):
        group_message = Message(
            [
                make_field_message(1, Message([make_field_string(1, f"33333333-3333-3333-3333-{group_index:012d}")])),
                make_field_string(2, group),
            ]
        )
        cue_group = Message([make_field_message(1, group_message)])
        for cue_id in cue_ids:
            cue_group.fields.append(make_field_message(2, Message([make_field_string(1, cue_id)])))
        presentation.fields.append(make_field_message(12, cue_group))
    for cue in cues:
        presentation.fields.append(make_field_message(13, cue))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(serialize_message(presentation))


def write_pro6(path: Path, title: str, slides: list[tuple[str, str]]) -> None:
    groups: dict[str, list[str]] = {}
    for group, text in slides:
        groups.setdefault(group, []).append(text)
    group_xml = []
    for group, texts in groups.items():
        slide_xml = []
        for text in texts:
            plain = base64.b64encode(text.encode("utf-8")).decode("ascii")
            rtf = base64.b64encode(text_to_rtf(text)).decode("ascii")
            slide_xml.append(
                "<RVDisplaySlide UUID=\"slide\" label=\"\">"
                "<array rvXMLIvarName=\"displayElements\">"
                "<RVTextElement displayName=\"Default\">"
                f"<NSString rvXMLIvarName=\"PlainText\">{plain}</NSString>"
                f"<NSString rvXMLIvarName=\"RTFData\">{rtf}</NSString>"
                "</RVTextElement></array></RVDisplaySlide>"
            )
        group_xml.append(
            f"<RVSlideGrouping name=\"{group}\" uuid=\"group\">"
            f"<array rvXMLIvarName=\"slides\">{''.join(slide_xml)}</array>"
            "</RVSlideGrouping>"
        )
    xml = (
        "<?xml version=\"1.0\" encoding=\"utf-8\"?>"
        f"<RVPresentationDocument name=\"{title}\" uuid=\"pro6-song\">"
        f"<array rvXMLIvarName=\"groups\">{''.join(group_xml)}</array>"
        "</RVPresentationDocument>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")


def write_playlist(path: Path, name: str) -> None:
    items = Message([])
    root = Message(
        [
            make_field_message(1, Message([make_field_string(1, "44444444-4444-4444-4444-444444444444")])),
            make_field_string(2, name),
            make_field_varint(3, 1),
            make_field_message(13, items),
        ]
    )
    document = Message(
        [
            make_field_varint(2, 1),
            make_field_message(3, root),
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(serialize_message(document))


def write_sample_library(root: Path) -> Path:
    libraries = root / "Libraries" / "Default"
    playlists = root / "Playlists"
    write_pro(
        libraries / "Mare Este Dumnezeu.pro",
        "Mare Este Dumnezeu",
        [
            ("Vers 1", "  Mare este Dumnezeu  \nşi mare e dragostea Lui"),
            ("Refren", "Cântaţi-I, căci El este bun"),
        ],
        "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    )
    write_pro(
        libraries / "Sfânt.pro",
        "Sfânt",
        [("Vers 1", "Sfânt, sfânt, sfânt este Domnul")],
        "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    )
    write_pro6(
        libraries / "Vechi.pro6",
        "Cântare veche",
        [("Vers 1", "Doamne, Tu eşti bun")],
    )
    write_playlist(playlists / "Duminică", "Duminică")
    return root


def _cue(cue_id: str, text: str) -> Message:
    rtf = text_to_rtf(text)
    text_message = Message([make_field_bytes_rtf(rtf)])
    graphics = Message([make_field_message(13, text_message)])
    slide_element = Message([make_field_message(1, graphics)])
    base = Message([make_field_message(1, slide_element)])
    presentation_slide = Message([make_field_message(1, base)])
    slide_type = Message([make_field_message(2, presentation_slide)])
    action = Message(
        [
            make_field_varint(9, 11),
            make_field_message(23, slide_type),
        ]
    )
    return Message(
        [
            make_field_message(1, Message([make_field_string(1, cue_id)])),
            make_field_message(10, action),
        ]
    )


def make_field_bytes_rtf(rtf: bytes):
    from pplib.wire import make_field_bytes

    return make_field_bytes(5, rtf)
