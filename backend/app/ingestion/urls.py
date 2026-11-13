"""URL validation, IP classification, and canonicalization (FETCH_POLICY.md §1, §2, §9)."""

import ipaddress
from typing import Literal
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.errors import ApiError

MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
_DEFAULT_PORT = {"http": 80, "https": 443}
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "ref_src"})
_LOCAL_NAMES = ("localhost", ".localhost", ".local", ".internal", ".home.arpa")

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")

RejectReason = Literal["length", "scheme", "credentials", "port", "host"]


class UrlNotAllowed(ApiError):
    status_code = 422
    code = "url_not_allowed"

    def __init__(self, reason: RejectReason, message: str) -> None:
        super().__init__(message, details={"reason": reason})
        self.reason = reason


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """IPv4 addresses hidden inside IPv6 forms that route to them."""
    if ip.ipv4_mapped is not None:  # ::ffff:a.b.c.d
        return ip.ipv4_mapped
    if ip.sixtofour is not None:  # 2002:abcd:...
        return ip.sixtofour
    if ip in _NAT64:  # 64:ff9b::a.b.c.d
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _IPV4_COMPATIBLE and int(ip) > 1:  # deprecated ::a.b.c.d
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public_ip(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for globally routable unicast addresses.

    Python's `is_global` alone is not enough: it treats multicast, NAT64 prefixes, and
    the IPv4-compatible `::a.b.c.d` form as global, so embedded IPv4 is checked too.
    """
    ip = ipaddress.ip_address(address) if isinstance(address, str) else address
    if ip.is_multicast or not ip.is_global:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = _embedded_ipv4(ip)
        if inner is not None:
            return is_public_ip(inner)
    return True


def _host_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def validate_url(raw: str) -> SplitResult:
    """Fast checks at submission time. Address checks happen again at connect time."""
    url = raw.strip()
    if len(url) > MAX_URL_LENGTH:
        raise UrlNotAllowed(
            "length", f"URLs longer than {MAX_URL_LENGTH} characters are not accepted."
        )
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UrlNotAllowed("host", "The URL could not be parsed.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UrlNotAllowed("scheme", "Only http and https URLs are accepted.")
    if parts.username is not None or parts.password is not None:
        raise UrlNotAllowed("credentials", "URLs with a user name or password are not accepted.")
    if port is not None and port not in ALLOWED_PORTS:
        raise UrlNotAllowed("port", "Only ports 80 and 443 are allowed.")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UrlNotAllowed("host", "The URL has no host name.")
    ip = _host_ip(host)
    if ip is not None:
        if not is_public_ip(ip):
            raise UrlNotAllowed("host", "Private, local, and reserved addresses are not allowed.")
    else:
        try:
            ascii_host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise UrlNotAllowed("host", "The host name is not valid.") from exc
        if ascii_host == "localhost" or ascii_host.endswith(_LOCAL_NAMES):
            raise UrlNotAllowed("host", "Local host names are not allowed.")
        if "." not in ascii_host:
            raise UrlNotAllowed("host", "The host name must be a public domain name.")
    return parts._replace(scheme=scheme)


def host_of(url: str) -> str:
    """Lowercase ASCII host for logging and politeness keys (no path, no query)."""
    host = (urlsplit(url).hostname or "").rstrip(".")
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return host.lower()


def canonicalize(url: str) -> str:
    """De-duplication key (FETCH_POLICY.md §9). `url` must already pass validate_url."""
    parts = validate_url(url)
    host = host_of(url)
    ip = _host_ip(host)
    if isinstance(ip, ipaddress.IPv6Address):
        host = f"[{ip.compressed}]"
    port = parts.port
    netloc = host if port in (None, _DEFAULT_PORT[parts.scheme]) else f"{host}:{port}"
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    return urlunsplit((parts.scheme, netloc, parts.path or "/", urlencode(query), ""))
