"""CSRF 检查（只对 GET / HEAD / OPTIONS 以外的请求，登录也要查）。

三项全部满足才放行：

1. 请求头 ``X-Cicada-Csrf: 1``。跨站页面要带自定义头必须先过 CORS 预检，而我们不开 CORS。
2. 有 ``Sec-Fetch-Site`` 时，值必须是 ``same-origin`` 或 ``none``。
3. 有 ``Origin`` 时，必须等于 ``CICADA_PUBLIC_ORIGIN``（``Origin: null`` 也拒绝）。

第 2、3 项是「有就查」：老浏览器和 curl 不带这些头时，靠第 1 项和 ``SameSite=Lax`` 兜底。
"""

from collections.abc import Mapping
from urllib.parse import urlsplit

CSRF_HEADER = "x-cicada-csrf"
CSRF_HEADER_VALUE = "1"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_origin(value: str) -> str | None:
    """把 origin 规范成 ``scheme://host[:port]``（小写、去掉默认端口）；不合法时返回 None。"""
    parts = urlsplit(value.strip())
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    if parts.username is not None or parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    suffix = f":{port}" if port is not None and port != _DEFAULT_PORTS[scheme] else ""
    return f"{scheme}://{host}{suffix}"


class CsrfPolicy:
    """按 ``CICADA_PUBLIC_ORIGIN`` 检查写请求的来源。"""

    def __init__(self, public_origin: str) -> None:
        origin = normalize_origin(public_origin)
        if origin is None:
            raise ValueError(f"CICADA_PUBLIC_ORIGIN 不是合法的 origin: {public_origin!r}")
        self.origin = origin

    def check(self, method: str, headers: Mapping[str, str]) -> str | None:
        """检查一个请求；通过时返回 None，否则返回失败原因（只写日志，不返回给客户端）。

        Args:
            method: 请求方法（大写）。
            headers: 请求头（键为小写）。
        """
        if method in SAFE_METHODS:
            return None
        if headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE:
            return "缺少 X-Cicada-Csrf 请求头"
        fetch_site = headers.get("sec-fetch-site")
        if fetch_site is not None and fetch_site.strip().lower() not in _ALLOWED_FETCH_SITES:
            return f"Sec-Fetch-Site 为 {fetch_site}"
        origin = headers.get("origin")
        if origin is not None and normalize_origin(origin) != self.origin:
            return f"Origin 不符: {origin}"
        return None
