"""Read ProPresenter playlists and append songs to them."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from pplib.document import new_uuid
from pplib.wire import (
    Message,
    make_field_bytes,
    make_field_message,
    make_field_string,
    make_field_varint,
    parse_message,
    serialize_message,
    try_parse,
    uuid_string,
)

PLAYLIST_SKIP = {"playlisttemplates", "media", "audio"}


@dataclass
class PlaylistEntry:
    name: str
    path: str
    kind: str


@dataclass
class PlaylistFile:
    path: Path
    name: str
    kind: str
    entries: list[PlaylistEntry] = field(default_factory=list)
    error: str = ""


def list_playlists(folder: Path) -> list[PlaylistFile]:
    if not folder.is_dir():
        return []
    found: list[PlaylistFile] = []
    for path in sorted(folder.rglob("*"), key=lambda item: str(item).casefold()):
        if not path.is_file():
            continue
        if path.name.startswith("."):
            continue
        suffix = path.suffix.lower()
        if suffix not in {"", ".proplaylist", ".pro7playlist", ".pro6pl"} and path.name.casefold() not in {
            "library",
            "media",
            "audio",
        }:
            if suffix:
                continue
        playlist = read_playlist(path)
        if playlist.error:
            continue
        if playlist.kind == "audio":
            continue
        found.append(playlist)
    return found


def read_playlist(path: Path) -> PlaylistFile:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return PlaylistFile(path, path.stem, "unknown", error=str(exc))
    payload, _archive = _payload(raw)
    message = try_parse(payload)
    if message is None:
        return PlaylistFile(path, path.stem, "unknown", error="Not a playlist document")
    kind_value = message.varint(2, 0)
    kind = {1: "presentation", 2: "media", 3: "audio"}.get(kind_value, "presentation")
    root = message.message(3)
    name = path.stem
    entries: list[PlaylistEntry] = []
    if root is not None:
        name = root.string(2) or name
        entries = _collect_entries(root)
    return PlaylistFile(path, name, kind, entries)


def append_song(playlist_path: Path, song_path: Path, song_name: str) -> None:
    raw = playlist_path.read_bytes()
    payload, archive = _payload(raw)
    message = parse_message(payload)
    root_field = message.first(3)
    if root_field is None or root_field.children is None:
        raise ValueError(f"{playlist_path.name} has no playlist root")
    target_field = _ensure_items_field(root_field)
    if target_field.children is None:
        target_field.children = []
    target_field.children.append(make_field_message(1, _presentation_item(song_path, song_name)))
    target_field.data = serialize_message(Message(target_field.children))
    updated = serialize_message(message)
    if archive:
        _write_zip(playlist_path, updated)
    else:
        temporary = playlist_path.with_name(playlist_path.name + ".tmp")
        temporary.write_bytes(updated)
        temporary.replace(playlist_path)


def _payload(raw: bytes) -> tuple[bytes, bool]:
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(__import__("io").BytesIO(raw)) as archive:
            for name in ("data", "Data"):
                if name in archive.namelist():
                    return archive.read(name), True
            names = archive.namelist()
            if names:
                return archive.read(names[0]), True
        raise ValueError("Playlist archive has no data entry")
    return raw, False


def _write_zip(path: Path, payload: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data", payload)
    temporary.replace(path)


def _collect_entries(node: Message) -> list[PlaylistEntry]:
    entries: list[PlaylistEntry] = []
    items = node.message(13)
    if items is not None:
        for item_message in items.messages(1):
            entries.append(_entry_from_item(item_message))
    playlists = node.message(12)
    children = playlists.messages(1) if playlists is not None else node.messages(9)
    for child in children:
        child_name = child.string(2)
        nested = _collect_entries(child)
        if nested:
            entries.extend(nested)
        elif child_name:
            entries.append(PlaylistEntry(child_name, "", "playlist"))
    return entries


def _entry_from_item(item: Message) -> PlaylistEntry:
    name = item.string(2) or "Untitled"
    presentation = item.message(4)
    if presentation is not None:
        return PlaylistEntry(name, _url_path(presentation.message(1)), "presentation")
    if item.message(3) is not None:
        return PlaylistEntry(name, "", "header")
    return PlaylistEntry(name, "", "item")


def _url_path(url: Message | None) -> str:
    if url is None:
        return ""
    absolute = url.string(1)
    if absolute:
        return absolute
    relative = url.string(2)
    if relative:
        return relative
    local = url.message(4)
    if local is not None:
        return local.string(2)
    external = url.message(5)
    if external is not None:
        return external.string(3)
    return ""


def _items_node(node: Message) -> Message | None:
    if node.message(13) is not None:
        return node.message(13)
    playlists = node.message(12)
    children = playlists.messages(1) if playlists is not None else node.messages(9)
    for child in children:
        found = _items_node(child)
        if found is not None:
            return found
    return None


def _ensure_items_field(node_field):
    if node_field.children is None:
        node_field.children = []
    found = _items_field(node_field)
    if found is not None:
        if found.children is None:
            found.children = []
        return found
    items = make_field_message(13, Message([]))
    node_field.children.append(items)
    return items


def _items_field(node_field):
    node = Message(node_field.children or [])
    direct = node.first(13)
    if direct is not None:
        return direct
    playlists_field = node.first(12)
    child_fields = []
    if playlists_field is not None and playlists_field.children is not None:
        child_fields = [item for item in playlists_field.children if item.number == 1]
    else:
        child_fields = [item for item in node.fields if item.number == 9]
    for child in child_fields:
        if child.children is None:
            continue
        found = _items_field(child)
        if found is not None:
            # Keep parent children attached so serialization walks the edited field.
            return found
    return None


def _presentation_item(song_path: Path, song_name: str) -> Message:
    url = Message(
        [
            make_field_string(1, song_path.resolve().as_uri()),
            make_field_varint(3, 2),
        ]
    )
    presentation = Message([make_field_message(1, url)])
    item_uuid = Message([make_field_string(1, new_uuid())])
    return Message(
        [
            make_field_message(1, item_uuid),
            make_field_string(2, song_name),
            make_field_message(4, presentation),
        ]
    )
