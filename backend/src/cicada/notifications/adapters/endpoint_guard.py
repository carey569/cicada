"""``EndpointGuard`` 的实现：订阅 endpoint 的 SSRF 检查。

服务端会向 endpoint 发 POST，不检查就成了 SSRF 入口。规则复用平台的 ``SsrfPolicy``
（鉴权与安全文档第 7 节）：不允许账号密码、``localhost`` 和 ``.local`` / ``.internal`` /
``.localhost`` 结尾的名字，IP 字面量和解析出的**全部**地址都必须是公网地址。推送服务只用 https，
所以这里额外要求 https 且端口为 443。
"""

from urllib.parse import urlsplit

from cicada.notifications.domain.errors import InvalidPushEndpointError
from cicada.platform.security.ssrf import (
    FetchError,
    Resolver,
    SsrfPolicy,
    system_resolver,
    url_host,
)

MAX_ENDPOINT_LENGTH = 2048
_POLICY = SsrfPolicy(allowed_ports=frozenset({443}))


class PublicEndpointGuard:
    """检查 endpoint 只指向公网的 https 服务。"""

    def __init__(self, resolver: Resolver = system_resolver) -> None:
        self._resolve = resolver

    async def check(self, endpoint: str) -> None:
        """不允许时抛 ``InvalidPushEndpointError``。"""
        if len(endpoint) > MAX_ENDPOINT_LENGTH:
            raise InvalidPushEndpointError("推送地址太长")
        if urlsplit(endpoint).scheme.lower() != "https":
            raise InvalidPushEndpointError("推送地址必须是 https")
        try:
            url = _POLICY.check_url(endpoint)
            await _POLICY.resolve_public(url_host(url), 443, self._resolve)
        except FetchError as err:
            raise InvalidPushEndpointError(f"推送地址不允许：{err}") from err
