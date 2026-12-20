"""Validate operator-configured local service URLs. Network egress policy remains external."""
from ipaddress import ip_address, ip_network
import os
import re

import httpx


_LOCAL_NETWORKS = tuple(map(ip_network, (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
)))
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?")


def _local_host(host):
    try:
        ip = ip_address(host)
    except ValueError:
        # Accept Docker service names and local DNS zones, not alternate integer IP spellings.
        if not all(_LABEL.fullmatch(label) for label in host.split(".")):
            return False
        if "." not in host:
            return not re.fullmatch(r"[0-9]+|0x[0-9a-f]+", host)
        # Permit an enterprise DNS name only by exact, operator-approved name.
        approved = {v.strip().lower() for v in os.getenv("INTERNAL_SERVICE_HOSTS", "").split(",")}
        return host.endswith((".internal", ".local", ".lan")) or (
            host in approved and host.rsplit(".", 1)[1].isalpha()
        )
    return any(ip in network for network in _LOCAL_NETWORKS)


def internal_base_url(value: str) -> str:
    """Normalize an internal HTTP(S) base including any API prefix. Never echo input on failure."""
    error = "请配置本机或内网服务地址，不含凭据、查询参数和片段"
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f\\?#]", value):
        raise ValueError(error)
    try:
        url = httpx.URL(value)
        if (url.scheme in ("http", "https") and not url.userinfo and _local_host(url.host)
                and (url.port is None or 1 <= url.port <= 65535)):
            return str(url).rstrip("/")
    except (ValueError, httpx.InvalidURL):
        pass
    raise ValueError(error)
