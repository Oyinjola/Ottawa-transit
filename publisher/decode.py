"""Decodes the parts of a GTFS-Realtime message that the website needs."""
import struct

from collector.gtfsrt import InvalidFeed, _fields

# field number -> (name, kind). A dict means a nested message; a list means repeated.
_TRIP = {1: ("trip_id", "text"), 4: ("relationship", "int"), 5: ("route_id", "text")}
_VEHICLE_ID = {1: ("id", "text"), 2: ("label", "text")}
_EVENT = {1: ("delay", "signed"), 2: ("time", "signed")}
_STOP_TIME = {2: ("arrival", _EVENT), 3: ("departure", _EVENT), 4: ("stop_id", "text"),
              5: ("relationship", "int")}
_TRIP_UPDATE = {1: ("trip", _TRIP), 2: ("stops", [_STOP_TIME])}
_POSITION = {1: ("lat", "float"), 2: ("lon", "float"), 3: ("bearing", "float")}
_VEHICLE = {1: ("trip", _TRIP), 2: ("position", _POSITION), 5: ("time", "int"),
            8: ("vehicle", _VEHICLE_ID)}
_ENTITY = {1: ("id", "text"), 2: ("deleted", "int"), 3: ("trip_update", _TRIP_UPDATE),
           4: ("vehicle", _VEHICLE)}
_FEED = {1: ("header", {3: ("time", "int")}), 2: ("entities", [_ENTITY])}


def _value(raw, kind):
    if isinstance(kind, dict):
        return _message(raw, kind)
    if kind == "text":
        return raw.decode("utf-8", "replace")
    if kind == "float":
        return struct.unpack("<f", raw)[0]
    if kind == "signed" and raw >= 1 << 63:
        return raw - (1 << 64)
    return raw


def _message(data, fields):
    if not isinstance(data, bytes):
        raise InvalidFeed("unexpected field type")
    result = {}
    for number, raw in _fields(data):
        if number not in fields:
            continue
        name, kind = fields[number]
        try:
            if isinstance(kind, list):
                result.setdefault(name, []).append(_value(raw, kind[0]))
            else:
                result[name] = _value(raw, kind)
        except (AttributeError, TypeError, struct.error):
            raise InvalidFeed(f"bad value for {name}") from None
    return result


def decode(body):
    """Return (feed timestamp or None, list of entities as plain dictionaries)."""
    feed = _message(body, _FEED)
    if "header" not in feed:
        raise InvalidFeed("no feed header")
    entities = [entity for entity in feed.get("entities", []) if not entity.get("deleted")]
    return feed["header"].get("time") or None, entities
