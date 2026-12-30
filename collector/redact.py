"""Removes the key from any text before it is logged or stored."""
import logging
import time


def redact(text, key):
    return text.replace(key, "[hidden]") if key else text


class RedactingFormatter(logging.Formatter):
    """Cleans the finished log line, so error tracebacks are covered too."""

    def __init__(self, key):
        super().__init__("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
        self.converter = time.gmtime
        self.key = key

    def format(self, record):
        return redact(super().format(record), self.key)
