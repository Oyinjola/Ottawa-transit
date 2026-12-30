"""Uploads one file to the website. The token is never logged."""
import http.client
import urllib.error
import urllib.request


class SendError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # following one would resend the token


def send(url, token, name, packed, timeout=20):
    request = urllib.request.Request(
        f"{url}/api/{name}", data=packed, method="PUT",
        headers={"Content-Type": "application/gzip",
                 "User-Agent": "ottawa-transit-publisher/1.0"})
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as reply:
            reply.read()
    except urllib.error.HTTPError as exc:
        hint = {401: ", the upload token does not match", 429: ", daily free limit reached"}
        raise SendError(f"HTTP {exc.code}{hint.get(exc.code, '')}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise SendError(type(getattr(exc, "reason", None) or exc).__name__) from None
