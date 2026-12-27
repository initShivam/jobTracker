"""Security and SSRF-safe HTTP fetching utility for Company Intelligence.

Protects against:
- Server-Side Request Forgery (SSRF) targeting loopback, private, link-local,
  multicast, broadcast, reserved, and cloud metadata IP ranges (e.g. 169.254.169.254).
- DNS rebinding attacks (validating resolved IP on every connection and redirect).
- Unbounded response sizes (OOM / ZIP bomb / decompression bomb protection).
- Slowloris and connection hanging (strict socket and read timeouts).
- Redirect chains and redirect loops.
- Protocol smuggling (enforcing strictly http:// and https:// schemes).
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import logging
import socket
from typing import BinaryIO
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.poolmanager import PoolManager
from urllib3.util import parse_url

logger = logging.getLogger(__name__)


# Cloud metadata service IPs and known link-local/carrier-grade NAT endpoints
BLOCKED_EXPLICIT_IPS = {
    "169.254.169.254",   # AWS / GCP / Azure metadata
    "169.254.169.253",   # Azure wire server
    "100.100.100.200",   # Alibaba cloud metadata
    "fd00:ec2::254",     # AWS IPv6 metadata
}
# Carrier-grade NAT / shared address space (RFC 6598), commonly used by cloud/VPN internals
CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

# Maximum bytes to read from external HTTP responses (1 MB default)
DEFAULT_MAX_RESPONSE_BYTES = 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_REDIRECTS = 3


class SSRFSecurityError(ValueError):
    """Raised when an external request targets a restricted network destination."""
    pass


def is_ip_allowed(ip_str: str) -> bool:
    """Validate whether an IP address is a safe, publicly routable address."""
    if ip_str in BLOCKED_EXPLICIT_IPS:
        return False
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1) before checks
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    if str(ip_obj) in BLOCKED_EXPLICIT_IPS:
        return False

    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in CGNAT_NETWORK:
        return False

    # Block private, loopback, link-local, multicast, reserved, unspecified
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False

    return True


def validate_hostname_safe(hostname: str) -> str:
    """Resolve hostname and ensure all returned IP addresses are publicly routable.
    
    Raises SSRFSecurityError if resolution fails or targets a forbidden network.
    Returns the resolved IP string if valid.
    """
    if not hostname:
        raise SSRFSecurityError("Hostname is empty")

    cleaned_host = hostname.strip().lower()

    # Block localhost literals and common aliases
    if cleaned_host in ("localhost", "localhost.localdomain", "broadcasthost", "ip6-localhost", "ip6-loopback"):
        raise SSRFSecurityError(f"Access to localhost ({cleaned_host}) is blocked.")

    # Check if host is already a direct IP literal
    try:
        ipaddress.ip_address(cleaned_host)
        if not is_ip_allowed(cleaned_host):
            raise SSRFSecurityError(f"Direct IP {cleaned_host} is a private or reserved network.")
        return cleaned_host
    except ValueError:
        pass  # It is a domain name, proceed to DNS resolution

    try:
        # Resolve address info across IPv4 and IPv6
        addr_info = socket.getaddrinfo(cleaned_host, None)
    except socket.gaierror as exc:
        raise SSRFSecurityError(f"DNS resolution failed for {cleaned_host}: {exc}") from exc

    if not addr_info:
        raise SSRFSecurityError(f"No DNS records found for {cleaned_host}")

    resolved_ips: list[str] = []
    for family, socktype, proto, canonname, sockaddr in addr_info:
        ip = sockaddr[0]
        resolved_ips.append(ip)
        if not is_ip_allowed(ip):
            raise SSRFSecurityError(
                f"Security check failed: {cleaned_host} resolves to forbidden IP {ip}"
            )

    return resolved_ips[0]


class SSRFHTTPConnection(HTTPConnection):
    """HTTP connection that validates the actual connected socket peer IP before transmitting data."""

    def _new_conn(self):
        sock = super()._new_conn()
        try:
            peer_ip = sock.getpeername()[0]
        except Exception as exc:
            sock.close()
            raise SSRFSecurityError(f"Failed to determine peer socket IP: {exc}") from exc

        if not is_ip_allowed(peer_ip):
            sock.close()
            raise SSRFSecurityError(f"Connection blocked: peer IP {peer_ip} is a private or forbidden network.")
        return sock


class SSRFHTTPSConnection(HTTPSConnection):
    """HTTPS connection that validates the actual connected socket peer IP before transmitting data."""

    def _new_conn(self):
        sock = super()._new_conn()
        try:
            peer_ip = sock.getpeername()[0]
        except Exception as exc:
            sock.close()
            raise SSRFSecurityError(f"Failed to determine peer socket IP: {exc}") from exc

        if not is_ip_allowed(peer_ip):
            sock.close()
            raise SSRFSecurityError(f"Connection blocked: peer IP {peer_ip} is a private or forbidden network.")
        return sock


class SSRFHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = SSRFHTTPConnection


class SSRFHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = SSRFHTTPSConnection


class SSRFPoolManager(PoolManager):
    """PoolManager that forces HTTP and HTTPS connections to verify peer socket IPs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pool_classes_by_scheme = {
            "http": SSRFHTTPConnectionPool,
            "https": SSRFHTTPSConnectionPool,
        }


class SSRFAdapter(HTTPAdapter):
    """Requests adapter using SSRFPoolManager for socket-level connected IP enforcement."""

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        self.poolmanager = SSRFPoolManager(num_pools=connections, maxsize=maxsize, block=block, **pool_kwargs)


@dataclass
class SafeFetchResponse:
    status_code: int
    content: bytes
    text: str
    final_url: str
    content_type: str


def safe_fetch_url(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
) -> SafeFetchResponse:
    """Perform a secure GET request with SSRF validation, redirect inspection, and bounded reading.
    
    - Validates scheme (http, https).
    - Checks DNS resolution against private/reserved subnets.
    - Manually follows and inspects each redirect location against SSRF rules.
    - Limits stream reading up to max_bytes to prevent decompression / memory exhaustion.
    """
    if not url or not isinstance(url, str):
        raise SSRFSecurityError("Invalid URL provided")

    current_url = url.strip()
    redirects_followed = 0

    req_headers = {
        "User-Agent": "JobTracker-CompanyIntelligence/1.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if headers:
        req_headers.update(headers)

    with requests.Session() as session:
        # Disable automatic redirect following in requests so we can re-verify each target
        session.max_redirects = 0
        adapter = SSRFAdapter()
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        origin = (urlparse(current_url).scheme.lower(), (urlparse(current_url).hostname or "").lower(), urlparse(current_url).port)

        while True:
            parsed = urlparse(current_url)
            if parsed.scheme.lower() not in ("http", "https"):
                raise SSRFSecurityError(f"Unsupported protocol scheme '{parsed.scheme}'. Only HTTP and HTTPS are allowed.")

            if not parsed.hostname:
                raise SSRFSecurityError(f"Malformed URL without hostname: {current_url}")

            # Re-check hostname on initial URL and on EVERY redirect hop
            validate_hostname_safe(parsed.hostname)

            hop_origin = (parsed.scheme.lower(), parsed.hostname.lower(), parsed.port)
            hop_headers = dict(req_headers)
            if hop_origin != origin:
                for sensitive_header in list(hop_headers.keys()):
                    if sensitive_header.lower() in {"authorization", "proxy-authorization", "cookie"}:
                        hop_headers.pop(sensitive_header, None)

            try:
                resp = session.get(
                    current_url,
                    headers=hop_headers,
                    timeout=timeout,
                    stream=True,
                    allow_redirects=False,
                )
            except SSRFSecurityError:
                raise
            except requests.RequestException as exc:
                # If the underlying cause was an SSRFSecurityError, re-raise it directly
                cur = exc
                while cur:
                    if isinstance(cur, SSRFSecurityError):
                        raise cur
                    cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
                raise SSRFSecurityError(f"HTTP transport failure for {current_url}: {exc}") from exc

            # Handle redirects manually
            if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
                redirects_followed += 1
                if redirects_followed > max_redirects:
                    resp.close()
                    raise SSRFSecurityError(f"Too many redirects (exceeded limit of {max_redirects})")

                location = resp.headers.get("Location")
                if not location:
                    resp.close()
                    break  # Redirect without Location header, stop

                resp.close()
                # Handle relative redirect locations
                current_url = requests.compat.urljoin(current_url, location)
                continue

            # Terminal response reached, read bounded content
            chunks: list[bytes] = []
            total_read = 0
            try:
                for chunk in resp.iter_content(chunk_size=16384):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    total_read += len(chunk)
                    if total_read >= max_bytes:
                        break
            finally:
                resp.close()

            raw_bytes = b"".join(chunks)
            encoding = resp.encoding or "utf-8"
            try:
                decoded_text = raw_bytes.decode(encoding, errors="replace").replace("\x00", "")
            except Exception:
                decoded_text = raw_bytes.decode("utf-8", errors="replace").replace("\x00", "")

            return SafeFetchResponse(
                status_code=resp.status_code,
                content=raw_bytes,
                text=decoded_text,
                final_url=current_url,
                content_type=resp.headers.get("Content-Type", ""),
            )
