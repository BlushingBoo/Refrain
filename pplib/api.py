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
        if not song_uuid:
            song_uuid = self.find_song_uuid(song_name)
        if not song_uuid:
            raise RuntimeError(f"ProPresenter did not report a library id for {song_name}")
        current = self._get(f"/v1/playlist/{playlist_id}")
        items = _items_from_playlist_payload(current)
        items.append(
            {
                "id": {"uuid": song_uuid, "name": song_name, "index": len(items)},
                "type": "presentation",
                "is_hidden": False,
                "is_pco": False,
                "target_uuid": song_uuid,
                "destination": "presentation",
                "presentation_info": {
                    "presentation_uuid": song_uuid,
                    "arrangement_name": "",
                },
            }
        )
        for index, item in enumerate(items):
            if isinstance(item.get("id"), dict):
                item["id"]["index"] = index
            item.setdefault("target_uuid", item.get("target_uuid") or "")
            item.setdefault("is_hidden", False)
            item.setdefault("is_pco", False)
        self._put(f"/v1/playlist/{playlist_id}", items)

    def find_song_uuid(self, song_name: str) -> str:
        libraries = self._get("/v1/libraries")
        for library in _as_list(libraries):
            library_id = _uuid_of(library)
            if not library_id:
                continue
            listing = self._get(f"/v1/library/{library_id}")
            for item in _as_list(listing.get("items") if isinstance(listing, dict) else listing):
                name = ""
                if isinstance(item, dict):
                    name = str(item.get("name") or (item.get("id") or {}).get("name") or "")
                if name.casefold() == song_name.casefold():
                    return _uuid_of(item)
        return ""

    def _walk_playlists(self, payload: Any, found: list[ApiPlaylist]) -> None:
        for item in _as_list(payload):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or (item.get("id") or {}).get("name") or "")
            uuid = _uuid_of(item)
            children = item.get("children") or item.get("playlists") or item.get("items")
            field_type = str(item.get("field_type") or item.get("type") or "")
            if uuid and name and field_type not in {"group", "folder"}:
                found.append(ApiPlaylist(uuid, name))
            if children:
                self._walk_playlists(children, found)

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


def _as_list(payload: Any) -> list[Any]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("playlists", "items", "children", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return [payload]
    return []


def _uuid_of(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    if isinstance(item.get("uuid"), str):
        return item["uuid"]
    ident = item.get("id")
    if isinstance(ident, dict) and isinstance(ident.get("uuid"), str):
        return ident["uuid"]
    if isinstance(ident, str):
        return ident
    return ""


def _items_from_playlist_payload(payload: Any) -> list[dict[str, Any]]:
    items = []
    for item in _as_list(payload.get("items") if isinstance(payload, dict) else payload):
        if isinstance(item, dict):
            items.append(dict(item))
    return items
