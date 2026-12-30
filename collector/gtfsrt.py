"""Reads just the header of a GTFS-Realtime protobuf message.

The collector only needs the feed's own timestamp, so this avoids installing a
protobuf library on the server. The tests check it against Google's official one.
"""


class InvalidFeed(Exception):
    """The response is not a complete GTFS-Realtime message."""


def _varint(data, pos):
    value = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise InvalidFeed("bad or cut-off number")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def _fields(data):
    """Yield (field number, value) and fail if the data ends mid-field."""
    pos = 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        number, kind = tag >> 3, tag & 7
        if number == 0:
            raise InvalidFeed("bad field number")
        if kind == 0:
            value, pos = _varint(data, pos)
        elif kind in (1, 2, 5):
            size = {1: 8, 5: 4}.get(kind)
            if size is None:
                size, pos = _varint(data, pos)
            if pos + size > len(data):
                raise InvalidFeed("message is cut off")
            value = data[pos:pos + size]
            pos += size
        else:
            raise InvalidFeed("not protobuf")
        yield number, value


def feed_timestamp(body):
    """Return the feed's own Unix timestamp, or None if the feed does not give one."""
    header = None
    for number, value in _fields(body):  # walks the whole message, so cut-offs are caught
        if number == 1:
            header = value
    if not isinstance(header, bytes):
        raise InvalidFeed("no feed header")
    fields = dict(_fields(header))
    if not isinstance(fields.get(1), bytes):
        raise InvalidFeed("no GTFS-Realtime version in header")
    timestamp = fields.get(3)
    return timestamp if isinstance(timestamp, int) and timestamp > 0 else None
