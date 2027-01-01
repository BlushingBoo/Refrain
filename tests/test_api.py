import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from pplib.api import ProPresenterApi
from pplib.document import read_selected_arrangement
from pplib.sample import MASTER_ARRANGEMENT_UUID, write_pro


class Handler(BaseHTTPRequestHandler):
    playlists = [
        {
            "id": {"uuid": "folder", "name": "Services", "index": 0},
            "type": "group",
            "playlists": [
                {"id": {"uuid": "sunday", "name": "Sunday", "index": 0}, "type": "playlist"},
            ],
        }
    ]
    items = [
        {
            "id": {"uuid": "item-1", "name": "Welcome", "index": 0},
            "type": "header",
            "is_hidden": False,
            "is_pco": False,
        },
        {
            "id": {"uuid": "item-2", "name": "Old Song", "index": 1},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "presentation_info": {"presentation_uuid": "old-song", "arrangement_name": "Chorus Only"},
        },
    ]
    presentations = {
        "song-uuid": {
            "id": {"uuid": "song-uuid", "name": "Amazing Grace", "index": 0},
            "current_arrangement": "song-arrangement",
            "arrangements": [{"id": {"uuid": "song-arrangement", "name": "Master", "index": 0}}],
        },
        "old-song": {
            "id": {"uuid": "old-song", "name": "Old Song", "index": 1},
            "arrangements": [
                {"id": {"uuid": "old-master", "name": "Master", "index": 0}},
                {"id": {"uuid": "old-chorus", "name": "Chorus Only", "index": 1}},
            ],
        },
    }
    put_bodies: list[object] = []
    require_arrangement = True

    def log_message(self, _format, *_args) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/v1/playlists":
            self._send(self.playlists)
        elif self.path == "/v1/playlist/sunday":
            self._send({"id": {"uuid": "sunday", "name": "Sunday", "index": 0}, "items": self.items})
        elif self.path == "/v1/libraries":
            self._send([{"id": {"uuid": "lib", "name": "Default", "index": 0}}])
        elif self.path == "/v1/library/lib":
            self._send({"items": [{"id": {"uuid": "song-uuid", "name": "Amazing Grace", "index": 0}}]})
        elif self.path.startswith("/v1/presentation/"):
            presentation = self.presentations.get(self.path.rsplit("/", 1)[-1])
            if presentation is None:
                self.send_error(404)
            else:
                self._send(presentation)
        else:
            self.send_error(404)

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if self.path != "/v1/playlist/sunday":
            self.send_error(404)
            return
        if self.require_arrangement:
            for item in body:
                if item.get("type") != "presentation":
                    continue
                arrangement_uuid = (item.get("presentation_info") or {}).get("arrangement_uuid")
                if not arrangement_uuid:
                    self.send_error(404)
                    return
        self.put_bodies.append(body)
        Handler.items = body
        self._send({})

    def _send(self, payload) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def _serve():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_playlist_item_names_lists_the_songs_already_there():
    Handler.items = [
        {
            "id": {"uuid": "item-1", "name": "Welcome", "index": 0},
            "type": "header",
            "is_hidden": False,
            "is_pco": False,
        },
        {
            "id": {"uuid": "item-2", "name": "Old Song", "index": 1},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "presentation_info": {"presentation_uuid": "old-song", "arrangement_name": "Chorus Only"},
        },
    ]
    server = _serve()
    try:
        api = ProPresenterApi(port=server.server_address[1])
        assert api.playlist_item_names("sunday") == ["Welcome", "Old Song"]
    finally:
        server.shutdown()


def test_add_song_keeps_existing_playlist_items():
    Handler.items = [
        {
            "id": {"uuid": "item-1", "name": "Welcome", "index": 0},
            "type": "header",
            "is_hidden": False,
            "is_pco": False,
        },
        {
            "id": {"uuid": "item-2", "name": "Old Song", "index": 1},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "presentation_info": {"presentation_uuid": "old-song", "arrangement_name": "Chorus Only"},
        },
    ]
    Handler.put_bodies = []
    Handler.require_arrangement = True
    server = _serve()
    try:
        api = ProPresenterApi(port=server.server_address[1])
        assert [playlist.name for playlist in api.playlists()] == ["Sunday"]
        api.add_song("sunday", "song-uuid", "Amazing Grace")
    finally:
        server.shutdown()
    assert len(Handler.put_bodies) == 1
    names = [item["id"]["name"] for item in Handler.put_bodies[0]]
    assert names == ["Welcome", "Old Song", "Amazing Grace"]
    assert Handler.put_bodies[0][-1]["presentation_info"]["presentation_uuid"] == "song-uuid"
    assert Handler.put_bodies[0][-1]["presentation_info"]["arrangement_uuid"] == "song-arrangement"
    assert Handler.put_bodies[0][1]["presentation_info"]["arrangement_uuid"] == "old-chorus"
    assert Handler.put_bodies[0][1]["presentation_info"]["arrangement_name"] == "Chorus Only"


def test_add_song_reads_arrangement_from_the_song_file(tmp_path: Path):
    song = tmp_path / "Amazing Grace.pro"
    write_pro(song, "Amazing Grace", [("Verse 1", "Amazing grace")], "song-uuid")
    assert read_selected_arrangement(song) == (MASTER_ARRANGEMENT_UUID, "")
    Handler.items = [
        {
            "id": {"uuid": "item-2", "name": "Old Song", "index": 0},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "target_uuid": "old-song",
            "presentation_info": {
                "presentation_uuid": "old-song",
                "arrangement_name": "",
                "arrangement_uuid": "old-master",
            },
        }
    ]
    Handler.put_bodies = []
    Handler.require_arrangement = True
    saved = Handler.presentations
    Handler.presentations = {}
    server = _serve()
    try:
        api = ProPresenterApi(port=server.server_address[1])
        api.add_song("sunday", "song-uuid", "Amazing Grace", song)
    finally:
        server.shutdown()
        Handler.presentations = saved
    assert Handler.put_bodies[0][-1]["presentation_info"]["arrangement_uuid"] == MASTER_ARRANGEMENT_UUID
    assert Handler.put_bodies[0][0]["presentation_info"]["arrangement_uuid"] == "old-master"


def test_add_song_refuses_a_song_already_on_the_playlist():
    Handler.items = [
        {
            "id": {"uuid": "song-uuid", "name": "Amazing Grace", "index": 0},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "target_uuid": "song-uuid",
            "presentation_info": {
                "presentation_uuid": "song-uuid",
                "arrangement_name": "Master",
                "arrangement_uuid": "song-arrangement",
            },
        }
    ]
    Handler.put_bodies = []
    Handler.require_arrangement = True
    server = _serve()
    try:
        api = ProPresenterApi(port=server.server_address[1])
        try:
            api.add_song("sunday", "song-uuid", "Amazing Grace")
            raise AssertionError("duplicate song was added")
        except RuntimeError as exc:
            assert "already on that playlist" in str(exc)
    finally:
        server.shutdown()
    assert Handler.put_bodies == []


def test_add_song_sends_library_ids_for_songs_already_on_the_playlist():
    """ProPresenter reads back entry ids, but only accepts library presentation ids."""

    class StrictHandler(Handler):
        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            for item in body:
                if item["type"] == "presentation" and item["id"]["uuid"] not in Handler.presentations:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            Handler.put_bodies.append(body)
            Handler.items = [
                {**item, "id": {**item["id"], "uuid": f"new-entry-{index}"}} for index, item in enumerate(body)
            ]
            self._send({})

    Handler.items = [
        {
            "id": {"uuid": "header-entry", "name": "Welcome", "index": 0},
            "type": "header",
            "is_hidden": False,
            "is_pco": False,
        },
        {
            "id": {"uuid": "playlist-entry", "name": "Old Song", "index": 1},
            "type": "presentation",
            "is_hidden": False,
            "is_pco": False,
            "target_uuid": "old-song",
            "presentation_info": {
                "presentation_uuid": "old-song",
                "arrangement_name": "Chorus Only",
                "arrangement_uuid": "old-chorus",
            },
        },
    ]
    Handler.put_bodies = []
    server = HTTPServer(("127.0.0.1", 0), StrictHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ProPresenterApi(port=server.server_address[1]).add_song("sunday", "song-uuid", "Amazing Grace")
    finally:
        server.shutdown()
    sent = Handler.put_bodies[0]
    assert [item["id"]["uuid"] for item in sent] == ["header-entry", "old-song", "song-uuid"]
    assert sent[1]["presentation_info"]["arrangement_uuid"] == "old-chorus"
