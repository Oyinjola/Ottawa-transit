"""Builds the three small files the website reads: live, arrivals and stops."""
CANCELED, SKIPPED = 3, 1
HORIZON = 2 * 3600   # show arrivals up to two hours ahead
JUST_LEFT = 30       # seconds
VERSION = 1


def _in_ottawa(lat, lon):
    return 44.8 < lat < 45.8 and -76.8 < lon < -74.9


def live(feed_time, entities, schedule, days, now):
    routes, buses = {}, []
    for entity in entities:
        vehicle = entity.get("vehicle")
        position = (vehicle or {}).get("position") or {}
        lat, lon = position.get("lat", 0.0), position.get("lon", 0.0)
        if not _in_ottawa(lat, lon):  # also drops vehicles that report 0, 0
            continue
        route, destination = schedule.describe(vehicle.get("trip") or {})
        if route:
            routes[route["name"]] = route
        identity = vehicle.get("vehicle") or {}
        bearing = position.get("bearing")
        buses.append([
            identity.get("label") or identity.get("id") or entity.get("id", ""),
            round(lat, 5), round(lon, 5),
            None if bearing is None else round(bearing) % 360,
            route["name"] if route else None, destination,
            vehicle.get("time") or feed_time,
        ])
    return {"v": VERSION, "feed_time": feed_time, "published": int(now), "routes": routes,
            "buses": buses, "days": sorted(days)[:1] + [len(days)] if days else [None, 0]}


def arrivals(feed_time, entities, schedule, now):
    """Predicted times by stop id. Only times stated in the feed are used; none are guessed."""
    routes, places, stops = {}, {}, {}
    for entity in entities:
        update = entity.get("trip_update") or {}
        trip = update.get("trip") or {}
        if trip.get("relationship") == CANCELED:
            continue
        route, destination = schedule.describe(trip)
        if not route:
            continue
        for stop in update.get("stops", []):
            when = ((stop.get("arrival") or {}).get("time")
                    or (stop.get("departure") or {}).get("time"))
            if (not when or not stop.get("stop_id") or stop.get("relationship") == SKIPPED
                    or not now - JUST_LEFT <= when <= now + HORIZON):
                continue
            routes[route["name"]] = route
            place = places.setdefault(destination or "", len(places))
            stops.setdefault(stop["stop_id"], []).append([when, route["name"], place])
    for times in stops.values():
        times.sort()
    return {"v": VERSION, "feed_time": feed_time, "published": int(now), "routes": routes,
            "places": list(places), "stops": stops}


def stops(schedule):
    return {"v": VERSION, "stops": schedule.stops}
