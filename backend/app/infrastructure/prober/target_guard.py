"""SSRF guard: refuse probe targets that resolve to non-public addresses.

Probes run from inside the deployment network (a Kubernetes cluster, a cloud
VM). Without this guard anyone allowed to add a service could make Lookout
reach internal endpoints: the cloud metadata service (169.254.169.254), the
Kubernetes API, databases, private LANs.

Every address the host resolves to must be globally routable. The check runs
when a service is created and again before every probe (DNS can change).
There is a window between this check and the connection (DNS rebinding); a
network-level egress policy is expected to close it in production.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


def host_of(target: str, kind: str) -> str | None:
    """Return the host part of an HTTP URL or a ``host:port`` TCP target."""
    if kind == "http":
        return urlsplit(target).hostname
    host, sep, _port = target.rpartition(":")
    if not sep:
        return None
    return host.strip("[]") or None


async def check_target(target: str, kind: str) -> str | None:
    """Return an error message if the target is not allowed, else ``None``."""
    host = host_of(target, kind)
    if not host:
        return f"Invalid target {target!r}: no host"
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, None, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        return f"Cannot resolve {host!r}: {exc}"
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            return f"Target {host!r} resolves to non-public address {address}"
    return None
