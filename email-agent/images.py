"""Fetch a remote email image for the user, only after they click "Load images".

Emails can point images at arbitrary servers. This fetcher only allows public
internet addresses (no localhost / private networks), follows no redirects,
sends no cookies, limits size and time, and only returns real raster images.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import app

MAX_BYTES = 5_000_000
TIMEOUT_SECONDS = 8
MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - urllib hook
        return None


def _check_public(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
        raise app.AgentError("Unsupported image address.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443)}
    except OSError as error:
        raise app.AgentError("Image host not found.") from error
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise app.AgentError("Image host is not a public address.")


def fetch_remote_image(url: str) -> tuple[bytes, str]:
    _check_public(url)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*"})
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            data = response.read(MAX_BYTES + 1)
    except (URLError, OSError, ValueError) as error:
        raise app.AgentError(f"Could not load the image: {error}") from error
    if len(data) > MAX_BYTES:
        raise app.AgentError("Image is too large.")
    for magic, mime in MAGIC:
        if data.startswith(magic):
            return data, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "image/webp"
    raise app.AgentError("Not a supported image.")
