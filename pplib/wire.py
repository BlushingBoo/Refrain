"""Schema-free Protocol Buffer reader and writer.

ProPresenter 7 through 21 stores presentations and playlists as protobuf.
Walking the wire format lets the editor change slide text while leaving every
unknown field exactly as ProPresenter wrote it.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class WireError(ValueError):
    """Raised when bytes are not a protobuf message."""


@dataclass
class Field:
    number: int
    wire_type: int
    # varint / fixed values live in `value`; length-delimited payloads live in `data`.
    value: int = 0
    data: bytes = b""
    children: list[Field] | None = None


@dataclass
class Message:
    fields: list[Field] = field(default_factory=list)

    def all(self, number: int) -> list[Field]:
        return [item for item in self.fields if item.number == number]

    def first(self, number: int) -> Field | None:
        for item in self.fields:
            if item.number == number:
                return item
        return None

    def string(self, number: int) -> str:
        item = self.first(number)
        if item is None or item.wire_type != 2:
            return ""
        return decode_text(item.data)

    def message(self, number: int) -> Message | None:
        item = self.first(number)
        if item is None or item.children is None:
            return None
        return Message(item.children)

    def messages(self, number: int) -> list[Message]:
        found: list[Message] = []
        for item in self.all(number):
            if item.children is not None:
                found.append(Message(item.children))
        return found

    def varint(self, number: int, default: int = 0) -> int:
        item = self.first(number)
        if item is None or item.wire_type != 0:
            return default
        return item.value


def decode_text(data: bytes) -> str:
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise WireError("truncated varint")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, pos
        shift += 7
        if shift > 70:
            raise WireError("varint too long")


def encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value & 0x7F)
    return bytes(out)


def parse_message(buf: bytes, depth: int = 0, verify: bool = True) -> Message:
    if depth > 40:
        raise WireError("message nested too deeply")
    fields: list[Field] = []
    pos = 0
    length = len(buf)
    while pos < length:
        key, pos = read_varint(buf, pos)
        number = key >> 3
        wire_type = key & 7
        if number <= 0:
            raise WireError("invalid field number")
        if wire_type == 0:
            value, pos = read_varint(buf, pos)
            fields.append(Field(number, wire_type, value=value))
        elif wire_type == 1:
            if pos + 8 > length:
                raise WireError("truncated fixed64")
            fields.append(Field(number, wire_type, data=buf[pos : pos + 8]))
            pos += 8
        elif wire_type == 5:
            if pos + 4 > length:
                raise WireError("truncated fixed32")
            fields.append(Field(number, wire_type, data=buf[pos : pos + 4]))
            pos += 4
        elif wire_type == 2:
            size, pos = read_varint(buf, pos)
            if size < 0 or pos + size > length:
                raise WireError("truncated length-delimited field")
            payload = buf[pos : pos + size]
            pos += size
            children = _maybe_children(payload, depth, verify)
            fields.append(Field(number, wire_type, data=payload, children=children))
        else:
            raise WireError(f"unsupported wire type {wire_type}")
    return Message(fields)


def _maybe_children(payload: bytes, depth: int, verify: bool) -> list[Field] | None:
    if not payload or payload.startswith(b"{\\rtf") or payload.startswith(b"<?xml"):
        return None
    # Plain titles and paths start with a normal character. Nested messages
    # almost always start with a protobuf tag byte.
    if not verify and _looks_like_plain_text(payload):
        return None
    try:
        parsed = parse_message(payload, depth + 1, verify)
    except WireError:
        return None
    if not parsed.fields:
        return None
    # Saving rewrites from the parsed tree, so only keep a nested message when
    # writing it back reproduces the original bytes.
    if verify and serialize_message(parsed) != payload:
        return None
    return parsed.fields


def _looks_like_plain_text(payload: bytes) -> bool:
    if payload[0] < 0x20:
        return False
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return all(char.isprintable() or char in "\r\n\t" for char in text)


def serialize_message(message: Message) -> bytes:
    out = bytearray()
    for item in message.fields:
        out += encode_varint((item.number << 3) | item.wire_type)
        if item.wire_type == 0:
            out += encode_varint(item.value)
        elif item.wire_type in (1, 5):
            out += item.data
        elif item.wire_type == 2:
            payload = serialize_message(Message(item.children)) if item.children is not None else item.data
            item.data = payload
            out += encode_varint(len(payload))
            out += payload
        else:
            raise WireError(f"unsupported wire type {item.wire_type}")
    return bytes(out)


def set_bytes(item: Field, payload: bytes) -> None:
    item.wire_type = 2
    item.data = payload
    item.children = None


def uuid_string(message: Message | None) -> str:
    if message is None:
        return ""
    return message.string(1)


def make_field_varint(number: int, value: int) -> Field:
    return Field(number, 0, value=value)


def make_field_bytes(number: int, payload: bytes) -> Field:
    return Field(number, 2, data=payload)


def make_field_string(number: int, text: str) -> Field:
    return make_field_bytes(number, text.encode("utf-8"))


def make_field_message(number: int, message: Message) -> Field:
    payload = serialize_message(message)
    return Field(number, 2, data=payload, children=list(message.fields))


def try_parse(buf: bytes, verify: bool = True) -> Message | None:
    if not buf:
        return None
    try:
        return parse_message(buf, verify=verify)
    except WireError:
        return None
