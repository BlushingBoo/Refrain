"""Talk to the ProPresenter network API while the app is open."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pplib.document import read_selected_arrangement


@dataclass
class ApiPlaylist:
    uuid: str
    name: str


class ProPresenterApi:
    def __init__(self, host: str = "127.0.0.1", port: int = 50001, timeout: float = 8.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._song_paths: dict[str, Path] = {}

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def available(self) -> bool:
        try:
            self._get("/v1/playlists")
            return True
        except OSError:
            return False

    def playlists(self) -> list[ApiPlaylist]:
        payload = self._get("/v1/playlists")
        found: list[ApiPlaylist] = []
        self._walk_playlists(payload, found)
        return found

    def playlist_item_names(self, playlist_id: str) -> list[str]:
        payload = self._get(_playlist_path(playlist_id))
        names: list[str] = []
        for item in _playlist_items(payload):
            ident = item.get("id") if isinstance(item.get("id"), dict) else {}
            name = str(ident.get("name") or "").strip()
            if name:
                names.append(name)
        return names

    def add_song(
        self,
        playlist_id: str,
        song_uuid: str,
        song_name: str,
        song_path: Path | None = None,
        song_paths: dict[str, Path] | None = None,
    ) -> None:
        self._song_paths = {key.casefold(): path for key, path in (song_paths or {}).items()}
        library_uuid = self.find_song_uuid(song_name, song_uuid)
        if not library_uuid:
            raise RuntimeError(
                f"ProPresenter did not find {song_name} in a loaded library, so the playlist was left unchanged."
            )
        arrangement_uuid, arrangement_name = self._arrangement_for(library_uuid, song_path)
        if not arrangement_uuid:
            raise RuntimeError(
                f"ProPresenter did not report an arrangement for {song_name}, so the playlist was left unchanged."
            )
        playlist_path = _playlist_path(playlist_id)
        current = self._get(playlist_path)
        items = _playlist_items(current)
        if _playlist_has_presentation(items, library_uuid):
            raise RuntimeError(
                f"{song_name} is already on that playlist. ProPresenter refuses a second copy, so the playlist was left unchanged."
            )
        before = [_item_key(item) for item in items]
        items.append(
            {
                "id": {"uuid": library_uuid, "name": song_name, "index": len(items)},
                "type": "presentation",
                "is_hidden": False,
                "is_pco": False,
                "target_uuid": library_uuid,
                "destination": "presentation",
                "presentation_info": {
                    "presentation_uuid": library_uuid,
                    "arrangement_name": arrangement_name,
                    "arrangement_uuid": arrangement_uuid,
                },
            }
        )
        presentations: dict[str, Any] = {}
        for index, item in enumerate(items):
            if isinstance(item.get("id"), dict):
                item["id"]["index"] = index
            item.setdefault("is_hidden", False)
            item.setdefault("is_pco", False)
            if item.get("type") == "presentation":
                item_path = song_path if index == len(items) - 1 else self._path_for_item(item)
                self._prepare_presentation_item(item, presentations, item_path)
            else:
                item.setdefault("target_uuid", item.get("target_uuid") or "")
        payload = [_playlist_put_item(item, index) for index, item in enumerate(items)]
        try:
            self._put(playlist_path, payload)
        except RuntimeError as exc:
            if "(404)" not in str(exc):
                raise
            if _playlist_has_presentation(_playlist_items(self._get(playlist_path)), library_uuid):
                raise RuntimeError(
                    f"{song_name} is already on that playlist. ProPresenter refuses a second copy, so the playlist was left unchanged."
                ) from exc
            playlist_name = next((playlist.name for playlist in self.playlists() if playlist.uuid == playlist_id), "")
            if playlist_name and playlist_name != playlist_id:
                try:
                    self._put(_playlist_path(playlist_name), payload)
                except RuntimeError:
                    raise RuntimeError(
                        f"ProPresenter refused to add {song_name} to that playlist (404). The playlist was left unchanged."
                    ) from exc
            else:
                raise RuntimeError(
                    f"ProPresenter refused to add {song_name} to that playlist (404). The playlist was left unchanged."
                ) from exc
        updated = _playlist_items(self._get(playlist_path))
        after = [_item_key(item) for item in updated]
        if after[: len(before)] != before or len(after) != len(before) + 1:
            raise RuntimeError(
                "ProPresenter did not keep the existing playlist items, so check the playlist before continuing."
            )

    def find_song_uuid(self, song_name: str, song_uuid: str = "") -> str:
        libraries = self._get("/v1/libraries")
        wanted_uuid = song_uuid.strip().casefold()
        wanted_name = song_name.strip().casefold()
        name_match = ""
        for library in _library_nodes(libraries):
            library_id = _uuid_of(library)
            if not library_id:
                continue
            listing = self._get(f"/v1/library/{urllib.parse.quote(library_id, safe='')}")
            for item in _library_nodes(listing):
                item_uuid = _uuid_of(item)
                name = ""
                if isinstance(item, dict):
                    name = str(item.get("name") or (item.get("id") or {}).get("name") or "")
                if wanted_uuid and item_uuid.casefold() == wanted_uuid:
                    return item_uuid
                if not name_match and name.casefold() == wanted_name and item_uuid:
                    name_match = item_uuid
        return name_match

    def _arrangement_for(
        self,
        presentation_uuid: str,
        song_path: Path | None,
        wanted_name: str = "",
        presentations: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        payload = None
        if presentations is not None and presentation_uuid in presentations:
            payload = presentations[presentation_uuid]
        else:
            try:
                payload = self._get(f"/v1/presentation/{urllib.parse.quote(presentation_uuid, safe='')}")
            except OSError:
                payload = None
            if presentations is not None:
                presentations[presentation_uuid] = payload
        arrangement_uuid, arrangement_name = _arrangement_from_presentation(payload, wanted_name)
        if arrangement_uuid:
            return arrangement_uuid, arrangement_name or wanted_name
        path = song_path or self._song_paths.get(presentation_uuid.casefold())
        if path is not None:
            file_uuid, file_name = read_selected_arrangement(path)
            if file_uuid:
                return file_uuid, file_name or wanted_name
        return "", wanted_name

    def _path_for_item(self, item: dict[str, Any]) -> Path | None:
        info = item.get("presentation_info")
        presentation_uuid = ""
        if isinstance(info, dict):
            presentation_uuid = str(info.get("presentation_uuid") or "")
        presentation_uuid = presentation_uuid or str(item.get("target_uuid") or "")
        if presentation_uuid:
            found = self._song_paths.get(presentation_uuid.casefold())
            if found is not None:
                return found
        return None

    def _prepare_presentation_item(
        self,
        item: dict[str, Any],
        presentations: dict[str, Any],
        song_path: Path | None,
    ) -> None:
        info = item.get("presentation_info")
        if not isinstance(info, dict):
            info = {}
            item["presentation_info"] = info
        presentation_uuid = str(info.get("presentation_uuid") or item.get("target_uuid") or "")
        info["presentation_uuid"] = presentation_uuid
        item["target_uuid"] = item.get("target_uuid") or presentation_uuid
        arrangement_uuid = str(info.get("arrangement_uuid") or "")
        arrangement_name = str(info.get("arrangement_name") or "")
        if not arrangement_uuid and presentation_uuid:
            arrangement_uuid, resolved_name = self._arrangement_for(
                presentation_uuid,
                song_path,
                arrangement_name,
                presentations,
            )
            arrangement_name = arrangement_name or resolved_name
        if not arrangement_uuid:
            name = ""
            if isinstance(item.get("id"), dict):
                name = str(item["id"].get("name") or "")
            raise RuntimeError(
                f"ProPresenter did not report an arrangement for {name or 'a playlist song'}, "
                "so the playlist was left unchanged."
            )
        info["arrangement_uuid"] = arrangement_uuid
        info["arrangement_name"] = arrangement_name

    def _walk_playlists(self, payload: Any, found: list[ApiPlaylist]) -> None:
        for item in _playlist_nodes(payload):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or (item.get("id") or {}).get("name") or "")
            uuid = _uuid_of(item)
            kind = str(item.get("type") or "")
            if kind == "group" or isinstance(item.get("playlists"), list):
                self._walk_playlists(item.get("playlists") or [], found)
                continue
            if uuid and name and kind in {"", "playlist"}:
                found.append(ApiPlaylist(uuid, name))

    def _get(self, path: str) -> Any:
        request = urllib.request.Request(self.base + path, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.URLError as exc:
            raise OSError(str(exc)) from exc
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _put(self, path: str, payload: Any) -> Any:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=body,
            method="PUT",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"ProPresenter refused the playlist update ({exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise OSError(str(exc)) from exc
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))


def _playlist_path(playlist_id: str) -> str:
    return "/v1/playlist/" + urllib.parse.quote(playlist_id, safe="")


def _looks_like_uuid(value: str) -> bool:
    parts = value.split("-")
    return len(parts) == 5 and all(parts) and all(ch in "0123456789abcdefABCDEF-" for ch in value)


def _playlist_has_presentation(items: list[dict[str, Any]], presentation_uuid: str) -> bool:
    wanted = presentation_uuid.casefold()
    for item in items:
        info = item.get("presentation_info") if isinstance(item.get("presentation_info"), dict) else {}
        found = {
            str(info.get("presentation_uuid") or "").casefold(),
            str(item.get("target_uuid") or "").casefold(),
        }
        if wanted and wanted in found:
            return True
    return False


def _presentation_uuid(item: dict[str, Any]) -> str:
    info = item.get("presentation_info") if isinstance(item.get("presentation_info"), dict) else {}
    return str(info.get("presentation_uuid") or item.get("target_uuid") or "")


def _playlist_put_item(item: dict[str, Any], index: int) -> dict[str, Any]:
    ident = item.get("id") if isinstance(item.get("id"), dict) else {}
    item_uuid = str(ident.get("uuid") or "")
    if item.get("type") == "presentation":
        # A playlist read gives the playlist entry's own id here, but an update looks the
        # presentation up by this id and answers 404 when it is not a library presentation.
        item_uuid = _presentation_uuid(item) or item_uuid
    cleaned = {
        "id": {
            "uuid": item_uuid,
            "name": str(ident.get("name") or ""),
            "index": index,
        },
        "type": str(item.get("type") or "presentation"),
        "is_hidden": bool(item.get("is_hidden")),
        "is_pco": bool(item.get("is_pco")),
        "target_uuid": str(item.get("target_uuid") or ""),
    }
    if item.get("destination"):
        cleaned["destination"] = item.get("destination")
    if isinstance(item.get("header_color"), dict):
        cleaned["header_color"] = item["header_color"]
    info = item.get("presentation_info")
    if isinstance(info, dict):
        cleaned["presentation_info"] = {
            "presentation_uuid": str(info.get("presentation_uuid") or ""),
            "arrangement_name": str(info.get("arrangement_name") or ""),
            "arrangement_uuid": str(info.get("arrangement_uuid") or ""),
        }
    return cleaned


def _arrangement_from_presentation(payload: Any, wanted_name: str = "") -> tuple[str, str]:
    if not isinstance(payload, dict):
        return "", ""
    presentation = payload.get("presentation") if isinstance(payload.get("presentation"), dict) else payload
    arrangements: list[tuple[str, str]] = []
    for item in presentation.get("arrangements") or []:
        if not isinstance(item, dict):
            continue
        ident = item.get("id") if isinstance(item.get("id"), dict) else item
        arrangement_uuid = str(ident.get("uuid") or item.get("uuid") or "")
        name = str(ident.get("name") or item.get("name") or "")
        if arrangement_uuid:
            arrangements.append((arrangement_uuid, name))
    if wanted_name:
        for arrangement_uuid, name in arrangements:
            if name.casefold() == wanted_name.casefold():
                return arrangement_uuid, name
    current = presentation.get("current_arrangement") or presentation.get("selected_arrangement") or ""
    if isinstance(current, dict):
        current = current.get("uuid") or ""
    current = str(current or "")
    if current:
        for arrangement_uuid, name in arrangements:
            if arrangement_uuid.casefold() == current.casefold():
                return arrangement_uuid, name
        if _looks_like_uuid(current):
            return current, wanted_name
    if arrangements and not wanted_name:
        return arrangements[0]
    return "", wanted_name


def _playlist_items(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise RuntimeError("ProPresenter returned an unexpected playlist, so nothing was changed.")
    items = []
    for item in payload["items"]:
        if not isinstance(item, dict):
            raise RuntimeError("ProPresenter returned an unexpected playlist item, so nothing was changed.")
        items.append(dict(item))
    return items


def _item_key(item: dict[str, Any]) -> tuple[str, str, str]:
    ident = item.get("id") if isinstance(item.get("id"), dict) else {}
    # ProPresenter may give entries new ids after an update, so compare what each entry points to.
    target = _presentation_uuid(item).casefold() if item.get("type") == "presentation" else ""
    return (str(item.get("type") or ""), target, str(ident.get("name") or ""))


def _playlist_nodes(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("playlists"), list):
            return payload["playlists"]
        return [payload]
    return []


def _library_nodes(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "libraries", "playlists"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return [payload]
    return []


def _uuid_of(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    if isinstance(item.get("uuid"), str) and item.get("uuid"):
        return item["uuid"]
    ident = item.get("id")
    if isinstance(ident, dict) and isinstance(ident.get("uuid"), str):
        return ident["uuid"]
    if isinstance(ident, str):
        return ident
    return ""
