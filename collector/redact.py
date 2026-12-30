"""Removes keys from any text before it is logged or stored."""
import logging
import time


def redact(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[hidden]")
    return text


class RedactingFormatter(logging.Formatter):
    """Cleans the finished log line, so error tracebacks are covered too."""

    def __init__(self, secrets):
        super().__init__("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
        self.converter = time.gmtime
        self.secrets = secrets

    def format(self, record):
        return redact(super().format(record), self.secrets)
