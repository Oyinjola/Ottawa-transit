"""Pings an alert service while collection is healthy.

The service emails you when the pings stop. That way you also hear about it when the
whole server is down, which a warning sent from the server itself could not do.
"""
import logging
import time

from . import http

log = logging.getLogger("collector")


def ping(url, timeout=20):
    """Returns True if the alert service accepted the ping."""
    for attempt in range(3):
        try:
            if http.get(url, timeout).status == 200:
                return True
        except http.NetworkError:
            pass
        if attempt < 2:
            time.sleep(2)
    log.warning("could not reach the alert service")
    return False


def stalled_feeds(settings, storage, now):
    limit = max(300, 2 * settings.interval + 60)
    last = {feed: storage.last(feed, outcome="ok") for feed in settings.live_urls}
    return [feed for feed, row in last.items() if not row or now - row["fetched_epoch"] > limit]


def beat(settings, storage):
    if not settings.collection_ping_url:
        log.error("COLLECTION_PING_URL is not set")
        return 2
    stalled = stalled_feeds(settings, storage, time.time())
    if stalled:
        log.warning("no ping sent, no recent data from: %s", ", ".join(stalled))
        return 1
    return 0 if ping(settings.collection_ping_url) else 1
