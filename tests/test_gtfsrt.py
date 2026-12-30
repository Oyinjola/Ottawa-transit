import pytest
from conftest import make_feed
from google.transit import gtfs_realtime_pb2

from collector.gtfsrt import InvalidFeed, feed_timestamp


@pytest.mark.parametrize("stamp", [1, 1798656290, 2**40])
def test_matches_official_library(stamp):
    body = make_feed(stamp, vehicles=50)
    official = gtfs_realtime_pb2.FeedMessage.FromString(body)
    assert feed_timestamp(body) == official.header.timestamp == stamp


def test_missing_timestamp_is_none():
    assert feed_timestamp(make_feed(None)) is None


@pytest.mark.parametrize("body", [
    b"", b'{"statusCode": 200}', b"<html>Sorry</html>", make_feed()[:-5], b"\xff" * 30,
])
def test_rejects_things_that_are_not_feeds(body):
    with pytest.raises(InvalidFeed):
        feed_timestamp(body)
