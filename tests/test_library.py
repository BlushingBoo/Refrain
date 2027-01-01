from pathlib import Path

from pplib.document import load_song, save_song
from pplib.paths import load_api_port, save_api_port
from pplib.edits import EditSpec, apply_spec
from pplib.library import LibraryIndex
from pplib.playlist import append_song, read_playlist
from pplib.rtf import rtf_to_text, text_to_rtf
from pplib.sample import write_playlist, write_pro, write_pro6, write_sample_library
from pplib.search import find_spans, search_song
from pplib.wire import parse_message, serialize_message


PROPRESENTER_RTF = (
    r"{\rtf0\ansi\ansicpg1252{\fonttbl\f0\fnil ArialMT;}"
    r"{\colortbl\red255\green255\blue255;}"
    r"{\*\expandedcolortbl\csgenericrgb\c100000\c100000\c100000\c100000;}"
    r"{\*\listtable}{\*\listoverridetable}"
    r"\uc1\pard\qc\f0\fs200\nosupersub "
)


def test_propresenter_rtf_does_not_turn_destinations_into_stars():
    raw = PROPRESENTER_RTF + "Voi canta bunatatea Ta,}"
    assert rtf_to_text(raw) == "Voi canta bunatatea Ta,"
    rewritten = text_to_rtf(rtf_to_text(raw), raw)
    assert rtf_to_text(rewritten) == "Voi canta bunatatea Ta,"
    assert b"***" not in rewritten


def test_leading_stars_written_by_an_earlier_save_are_removed():
    raw = PROPRESENTER_RTF + "***Voi canta bunatatea Ta,}"
    assert rtf_to_text(raw) == "Voi canta bunatatea Ta,"
    twice = PROPRESENTER_RTF + "******Voi canta bunatatea Ta,}"
    assert rtf_to_text(twice) == "Voi canta bunatatea Ta,"


def test_diacritic_rewrite_replaces_a_leading_rtf_escape():
    from pplib.edits import EditSpec, apply_spec

    raw = r"{\rtf0\ansi\uc1\pard\qc\f0\fs200 \u351?i mul\u355?umire, Doamne}"
    text = rtf_to_text(raw)
    fixed = apply_spec(text, EditSpec(modern_romanian=True))
    rewritten = text_to_rtf(fixed, raw)
    assert rtf_to_text(rewritten) == "și mulțumire, Doamne"
    assert rewritten.count(b"\\u351") == 0
    damaged = r"{\rtf0\ansi\uc1\pard\qc\f0\fs200 \u351 \u537?i mul\u539?umire, Doamne}"
    repaired = text_to_rtf(apply_spec(rtf_to_text(damaged), EditSpec(modern_romanian=True)), damaged)
    assert rtf_to_text(repaired) == "și mulțumire, Doamne"


def test_rtf_round_trip_romanian():
    text = "Şi ţara\nDomnului"
    rtf = text_to_rtf(text)
    assert rtf_to_text(rtf) == text


def test_protobuf_round_trip_keeps_unknown_bytes(tmp_path: Path):
    song = tmp_path / "song.pro"
    write_pro(song, "Test", [("Vers 1", "Harul Tău")])
    original = song.read_bytes()
    assert serialize_message(parse_message(original)) == original


def test_title_weight_can_reorder_search_results(tmp_path: Path):
    from pplib.sample import write_pro

    root = tmp_path / "Libraries" / "Default"
    write_pro(root / "Mare.pro", "Mare Este Dumnezeu", [("Vers 1", "Alt text")])
    write_pro(
        root / "Cantec.pro",
        "Cantec",
        [("Vers 1", "mare mare mare mare mare mare mare mare")],
        "cccccccc-cccc-cccc-cccc-cccccccccccc",
    )
    index = LibraryIndex(tmp_path / "Libraries")
    index.scan()
    title_first = [song.title for song in index.search("mare", 100)]
    lyric_first = [song.title for song in index.search("mare", 0)]
    default_order = [song.title for song in index.search("mare")]
    assert title_first[0] == "Mare Este Dumnezeu"
    assert lyric_first[0] == "Cantec"
    assert default_order[0] == "Mare Este Dumnezeu"


def test_search_ignores_diacritics_and_symbols():
    hit = search_song("Mare Este Dumnezeu", "Ma-re este\nDomnul!", "mare este")
    assert hit is not None
    assert hit.lyric_spans
    folded = search_song("Sfânt", "Sfant este Domnul", "sfant")
    assert folded is not None
    spans = find_spans("Cântaţi-I", "cantati")
    assert spans


def test_old_romanian_and_trim():
    spec = EditSpec(trim_lines=True, modern_romanian=True)
    assert apply_spec("  şi ţine  ", spec) == "și ține"


def test_punctuation_spacing():
    spec = EditSpec(tidy_punctuation=True)
    assert apply_spec("Domnul , mare.", spec) == "Domnul, mare."
    assert apply_spec("Domnul,mare", spec) == "Domnul, mare"
    assert apply_spec("Cine ?El a zis !", spec) == "Cine? El a zis!"
    assert apply_spec("Ioan 3:16", spec) == "Ioan 3:16"
    assert apply_spec("spune„pace ”", spec) == "spune „pace”"
    assert apply_spec("/: Domnul :/", spec) == "/: Domnul :/"
    assert apply_spec("Amin...", spec) == "Amin..."
    assert apply_spec("Amin...El vine", spec) == "Amin... El vine"


def test_repeat_brackets():
    spec = EditSpec(repeat_brackets=True)
    assert apply_spec("/:Domnul  :/", spec) == "/: Domnul :/"
    assert apply_spec("/ : Cântați : /", spec) == "/: Cântați :/"
    assert apply_spec("/:  Mare :/", spec) == "/: Mare :/"
    assert apply_spec("Amin", spec) == "Amin"


def test_pro_edit_preview_and_save(tmp_path: Path):
    root = tmp_path / "ProPresenter"
    write_sample_library(root)
    index = LibraryIndex(root / "Libraries")
    index.scan()
    assert len(index.songs) == 3
    hits = index.search("mare")
    assert hits[0].title == "Mare Este Dumnezeu"
    seen: list[tuple[int, int]] = []
    preview = index.preview(
        EditSpec(trim_lines=True, modern_romanian=True),
        progress=lambda done, total: seen.append((done, total)),
    )
    assert preview.songs_touched >= 1
    assert seen[-1] == (len(index.songs), len(index.songs))
    failures = index.apply_preview(preview, tmp_path / "backup")
    assert failures == []
    edited = load_song(root / "Libraries" / "Default" / "Mare Este Dumnezeu.pro")
    assert edited.slides[0].text.startswith("Mare este Dumnezeu")
    assert "şi" not in edited.slides[0].text
    assert "ș" in edited.slides[0].text


def test_pro6_edit(tmp_path: Path):
    path = tmp_path / "old.pro6"
    write_pro6(path, "Vechi", [("Vers 1", "  ţine  ")])
    song = load_song(path)
    assert song.slides[0].text == "  ţine  "
    save_song(song, ["ține"])
    again = load_song(path)
    assert again.slides[0].text == "ține"


def test_playlist_append(tmp_path: Path):
    song = tmp_path / "song.pro"
    write_pro(song, "Test", [("Vers 1", "Text")])
    playlist = tmp_path / "Duminică"
    write_playlist(playlist, "Duminică")
    append_song(playlist, song, "Test")
    loaded = read_playlist(playlist)
    assert loaded.entries
    assert loaded.entries[0].name == "Test"


def test_second_scan_reuses_cache(tmp_path: Path, monkeypatch):
    root = tmp_path / "Libraries"
    write_sample_library(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    first = LibraryIndex(root)
    first.scan()
    assert len(first.songs) == 3
    second = LibraryIndex(root)
    second.scan()
    assert [song.title for song in second.songs] == [song.title for song in first.songs]
    assert second.songs[0].document.slides[0].text == first.songs[0].document.slides[0].text


def test_reads_propresenter_network_port(tmp_path: Path, monkeypatch):
    from pplib.paths import read_propresenter_api_port
    from pplib.wire import Message, make_field_message, make_field_string, make_field_varint, serialize_message

    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    preferences = tmp_path / "Roaming" / "RenewedVision" / "ProPresenter" / "Preferences"
    preferences.mkdir(parents=True)
    network = Message(
        [
            make_field_varint(1, 1),
            make_field_string(2, "Booth"),
            make_field_varint(3, 1025),
        ]
    )
    document = Message([make_field_message(5, Message([make_field_message(1, network)]))])
    (preferences / "network.pref").write_bytes(serialize_message(document))
    assert read_propresenter_api_port() == 1025


def test_api_port_is_remembered(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert load_api_port() == 50001
    save_api_port(1025)
    assert load_api_port() == 1025


def test_regex_replace():
    spec = EditSpec(find=r"\s+$", replace="", regex=True)
    assert apply_spec("linie   \nalta", spec) == "linie\nalta"
