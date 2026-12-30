"""One HTTP request. Never puts the key anywhere except the request header."""
import http.client
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

KEY_HEADER = "Ocp-Apim-Subscription-Key"
USER_AGENT = "ottawa-transit-collector/1.0"
CHUNK = 64 * 1024


class NetworkError(Exception):
    """No complete response arrived."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following a redirect would resend the key, possibly to another site."""

    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class Response:
    status: int
    headers: object
    size: int
    body: bytes = b""


def get(url, timeout, key=None, out=None, max_bytes=100_000_000, total_timeout=None):
    """GET a URL and return a Response for any HTTP status.

    A successful body goes to the open file `out` if given, otherwise to memory.
    `timeout` limits each network wait; `total_timeout` limits the whole download.
    """
    deadline = time.monotonic() + (total_timeout or timeout * 2)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if key:
        request.add_unredirected_header(KEY_HEADER, key)
    opener = urllib.request.build_opener(*([_NoRedirect] if key else []))
    try:
        try:
            reply = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            reply = exc  # a 4xx/5xx answer is still an answer
        with reply:
            to_file = out is not None and reply.status == 200
            chunks, size = [], 0
            while chunk := reply.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise NetworkError(f"response is larger than {max_bytes} bytes")
                if time.monotonic() > deadline:
                    raise NetworkError("download took too long")
                out.write(chunk) if to_file else chunks.append(chunk)
            expected = reply.headers.get("Content-Length", "")
            if expected.isdigit() and int(expected) != size:
                raise NetworkError(f"connection cut off after {size} of {expected} bytes")
            return Response(reply.status, reply.headers, size, b"".join(chunks))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError,
            ConnectionError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise NetworkError(f"{type(reason).__name__}: {reason}") from None


def retry_after_seconds(headers, now):
    """Read Retry-After, which is either a number of seconds or a date."""
    value = (headers.get("Retry-After") or "").strip()
    if value.isdigit():
        return int(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - now)
    except (TypeError, ValueError, IndexError):
        return None
