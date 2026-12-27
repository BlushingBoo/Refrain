import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from pplib.api import ProPresenterApi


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
            "presentation_info": {"presentation_uuid": "old-song", "arrangement_name": ""},
        },
    ]
    put_bodies: list[object] = []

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
        else:
            self.send_error(404)

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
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
            "presentation_info": {"presentation_uuid": "old-song", "arrangement_name": ""},
        },
    ]
    Handler.put_bodies = []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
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
    assert Handler.put_bodies[0][-1]["presentation_info"]["arrangement_uuid"] == ""
    assert Handler.put_bodies[0][1]["presentation_info"]["arrangement_uuid"] == ""
