"""Talk to the ProPresenter network API while the app is open."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class ApiPlaylist:
    uuid: str
    name: str


class ProPresenterApi:
    def __init__(self, host: str = "127.0.0.1", port: int = 50001, timeout: float = 2.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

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

    def add_song(self, playlist_id: str, song_uuid: str, song_name: str) -> None:
        library_uuid = self.find_song_uuid(song_name, song_uuid)
        if not library_uuid:
            raise RuntimeError(
                f"ProPresenter did not find {song_name} in a loaded library, so the playlist was left unchanged."
            )
        current = self._get(f"/v1/playlist/{playlist_id}")
        items = _playlist_items(current)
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
                    "arrangement_name": "",
                    "arrangement_uuid": "",
                },
            }
        )
        for index, item in enumerate(items):
            if isinstance(item.get("id"), dict):
                item["id"]["index"] = index
            item.setdefault("is_hidden", False)
            item.setdefault("is_pco", False)
            if item.get("type") == "presentation":
                presentation_uuid = ""
                info = item.get("presentation_info")
                if not isinstance(info, dict):
                    info = {}
                    item["presentation_info"] = info
                presentation_uuid = str(info.get("presentation_uuid") or item.get("target_uuid") or "")
                info["presentation_uuid"] = presentation_uuid
                info.setdefault("arrangement_name", "")
                info.setdefault("arrangement_uuid", "")
                item["target_uuid"] = item.get("target_uuid") or presentation_uuid
            else:
                item.setdefault("target_uuid", item.get("target_uuid") or "")
        self._put(f"/v1/playlist/{playlist_id}", items)
        updated = _playlist_items(self._get(f"/v1/playlist/{playlist_id}"))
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
            listing = self._get(f"/v1/library/{library_id}")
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
    return (str(item.get("type") or ""), str(ident.get("uuid") or ""), str(ident.get("name") or ""))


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
