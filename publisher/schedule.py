"""Names and colours from the newest static schedule."""
import csv
import io
import re
import sys
import zipfile

KEEP_UPPER = {"OC", "VIA", "NRC", "RCMP", "CHEO", "DND", "II", "III", "IV", "N.", "S.", "E.", "W.",
              "A", "B", "C", "D"}


def tidy(name):
    """'DE NIVERVILLE / MCGILL' -> 'De Niverville / McGill'. Mixed-case names are left alone."""
    if name != name.upper():
        return name

    def fix(match):
        word = match.group()
        if word in KEEP_UPPER:
            return word
        if word.startswith("MC") and len(word) > 3:
            return "Mc" + word[2:].capitalize()
        return word.capitalize()
    return re.sub(r"[^\W\d_]+(?:['’](?:S\b|T\b))?\.?", fix, name)


def _shared_name(first, second):
    """'Hurdman A' and 'Hurdman B' -> 'Hurdman', for platforms that share one stop number."""
    same = []
    for one, other in zip(first.split(), second.split()):
        if one != other:
            break
        same.append(one)
    return " ".join(same).rstrip(" /-") or first


def _rows(archive, name):
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig", newline=""))


def _color(value, fallback):
    return value.upper() if re.fullmatch(r"[0-9A-Fa-f]{6}", value or "") else fallback


class Schedule:
    def __init__(self, path=None):
        self.routes = {}   # route_id -> details
        self.by_name = {}  # "7" -> details, for feeds that use the public number
        self.trips = {}    # trip_id -> (route_id, destination)
        self.stops = []    # [number, name, lat, lon, [stop ids]]
        if path:
            with zipfile.ZipFile(path) as archive:
                self._load(archive)

    def _load(self, archive):
        for row in _rows(archive, "routes.txt"):
            route = {
                "name": row["route_short_name"] or row["route_id"],
                "long": row.get("route_long_name", "").replace("<>", "–").replace("~", "/").strip(),
                "color": _color(row.get("route_color"), "FFFFFF"),
                "text": _color(row.get("route_text_color"), "000000"),
                "train": row.get("route_type") != "3",
            }
            self.routes[row["route_id"]] = route
            self.by_name.setdefault(route["name"], route)
        for row in _rows(archive, "trips.txt"):
            self.trips[row["trip_id"]] = (sys.intern(row["route_id"]),
                                          sys.intern(row.get("trip_headsign", "").replace("~", "/").strip()))
        grouped = {}
        for row in _rows(archive, "stops.txt"):
            if row.get("location_type") == "1":
                continue  # a station as a whole; its platforms are listed separately
            try:
                lat, lon = round(float(row["stop_lat"]), 5), round(float(row["stop_lon"]), 5)
            except ValueError:
                continue
            number = row.get("stop_code") or row["stop_id"]
            # Platforms that share the number on the sign are one stop to a rider.
            name = tidy(row["stop_name"].strip())
            stop = grouped.setdefault(number, [number, name, lat, lon, []])
            stop[1] = _shared_name(stop[1], name)
            stop[4].append(row["stop_id"])
        self.stops = sorted(grouped.values())

    def describe(self, trip):
        """(route details or None, destination or None) for a trip in the live feed."""
        route_id, destination = self.trips.get(trip.get("trip_id"), (trip.get("route_id"), None))
        route = self.routes.get(route_id) or self.by_name.get(route_id)
        if not route and route_id:  # new since the schedule was published
            route = {"name": route_id.split("-")[0], "long": "", "color": "FFFFFF",
                     "text": "000000", "train": False}
        return route, destination or None
