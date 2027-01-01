# -*- coding: utf-8 -*-
"""
Central security helpers for yt2mp3.

Provides:
- URL sanityzation (strip query strings, fragments, userinfo) — SEC-04
- Private / loopback / link-local / multicast IP detection — SEC-01, SEC-02
- Download URL validation (scheme + host + IP guard) — SEC-01, SEC-02
- Cookie file redaction for logs/config — SEC-05

All functions are pure and dependency-free so they can be unit-tested
and mocked without network access.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlparse, urlunparse

# --- SEC-01 / SEC-02: private / non-routable IP ranges -----------------------

_PRIVATE_IP_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),      # RFC1918
    ipaddress.ip_network("172.16.0.0/12"),   # RFC1918
    ipaddress.ip_network("192.168.0.0/16"),  # RFC1918
    ipaddress.ip_network("127.0.0.0/8"),     # loopback
    ipaddress.ip_network("169.254.0.0/16"),  # link-local
    ipaddress.ip_network("224.0.0.0/4"),     # multicast
    ipaddress.ip_network("240.0.0.0/4"),     # reserved
    ipaddress.ip_network("::1/128"),         # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),        # IPv6 unique local
    ipaddress.ip_network("fe80::/10"),       # IPv6 link-local
    ipaddress.ip_network("ff00::/8"),        # IPv6 multicast
]


def is_private_ip(host: str) -> bool:
    """Return True if *host* resolves to a private/loopback/link-local IP.

    Accepts both IP literals and hostnames. For hostnames, attempts DNS
    resolution; on failure returns False (let the caller decide).
    """
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Not a literal IP — try DNS resolution.
        import socket

        try:
            infos = socket.getaddrinfo(host, None)
        except (socket.gaierror, OSError):
            return False
        for _fam, _type, _proto, _canon, sockaddr in infos:
            try:
                ip = ipaddress.ip_address(sockaddr[0])
            except ValueError:
                continue
            if _is_private(ip):
                return True
        return False
    return _is_private(ip)


def _is_private(ip: ipaddress._BaseAddress) -> bool:  # type: ignore[name-defined]
    return any(ip in net for net in _PRIVATE_IP_NETWORKS)


# --- SEC-04: URL sanityzation ------------------------------------------------

_USERINFO_RE = re.compile(r"^[^:/?#]+:[^@]*@")


def sanitize_url(url: str, *, redact_query: bool = True) -> str:
    """Return a redacted copy of *url* safe for logging / history / CSV.

    Strips:
    - userinfo (`user:pass@`)
    - query string (when ``redact_query=True``)
    - fragment

    Keeps scheme, host, port and path so the URL remains useful for debugging
    without leaking tokens, session IDs or credentials.
    """
    if not url:
        return url
    try:
        parsed = urlparse(url)
    except ValueError:
        return "[invalid-url]"

    # Remove userinfo from netloc.
    netloc = parsed.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[-1]

    # Optionally strip query and fragment.
    if redact_query:
        query = ""
    else:
        query = parsed.query
    fragment = ""

    return urlunparse(
        (parsed.scheme, netloc, parsed.path, parsed.params, query, fragment)
    )


def redact_error_message(msg: str) -> str:
    """Redact potential secrets from an exception/error message before logging.

    Currently masks:
    - ``Authorization: ...`` headers
    - ``user:pass@`` userinfo in URLs
    - ``?token=...`` / ``?session=...`` style query params
    """
    if not msg:
        return msg
    import re as _re

    # Mask Authorization headers (entire value).
    msg = _re.sub(r"(?i)Authorization[:=].*", "Authorization: ***", msg)
    # Mask userinfo in URLs.
    msg = _re.sub(r"[^:/?#]+:[^@]*@", "***:***@", msg)
    # Mask common token/session query params.
    msg = _re.sub(r"([?&](?:token|session|key|secret|api_key|password)=)[^&]+", r"\1***", msg)
    return msg


# --- SEC-01 / SEC-02: redirect blocking ---------------------------------------

class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that raises on any redirect (no auto-follow)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            newurl, code, f"Redirect to {newurl} blocked (no redirects allowed)", headers, fp
        )


# --- SEC-01 / SEC-02: download URL validation --------------------------------

_ALLOWED_SCHEMES = ("http", "https")


def validate_download_url(
    url: str,
    *,
    allow_http: bool = False,
    block_private_ip: bool = True,
) -> str:
    """Validate *url* for safe downloading.

    Returns the sanitized URL (safe for logging). Raises ``ValueError`` with a
    clear message if the URL is disallowed.

    Checks:
    - scheme is http/https (http only if ``allow_http=True``)
    - host is present
    - host does not resolve to a private/loopback/link-local IP (when
      ``block_private_ip=True``)
    """
    if not url or not url.strip():
        raise ValueError("URL nie może być pusty.")

    try:
        parsed = urlparse(url.strip())
    except ValueError as exc:
        raise ValueError("Nieprawidłowy URL.") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"Nieobsługiwany schemat URL: {scheme or '<brak>'}. Dozwolone: {', '.join(_ALLOWED_SCHEMES)}."
        )
    if scheme == "http" and not allow_http:
        raise ValueError("Schemat http:// jest zabroniony — wymagany https://.")

    if not parsed.netloc:
        raise ValueError("URL nie zawiera hosta.")

    if block_private_ip and is_private_ip(parsed.hostname or ""):
        raise ValueError(
            f"Adres {parsed.hostname} wskazuje na prywatną / loopback sieć — pobieranie zablokowane."
        )

    return sanitize_url(url)


# --- SEC-05: cookie file redaction -------------------------------------------

def redact_cookiefile(cookiefile: Optional[str]) -> str:
    """Return a log-safe representation of a cookie file path.

    Shows only the basename (e.g. ``cookies.txt``) or ``<brak>`` when None.
    Never leaks the full path.
    """
    if not cookiefile:
        return "<brak>"
    from pathlib import Path

    return Path(cookiefile).name
