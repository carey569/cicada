"""SSRF 防护：地址检查、URL 检查、固定解析结果的 httpx 传输层。

攻击面是「让服务器替别人访问内网」：数据库、云厂商元数据服务、Docker 内部的其它容器。
所有出站抓取用户给出的地址时，都要经过这里的检查（一般直接用 ``fetch.SafeFetcher``）。

``GuardedTransport`` 对**每一个**经过它的请求（包括重定向的每一跳）：

1. 检查 URL：只允许 http/https，不允许 ``user:pass@``，端口只允许 80、443（可配置），
   ``localhost``、``*.localhost``、``*.local``、``*.internal`` 直接拒绝。
2. 解析出全部 A / AAAA 地址，**每一个**都必须是公网地址（防「一个公网 + 一个内网」）。
3. 把请求的目标改成刚检查过的那个 IP（``Host`` 头和 TLS 的 SNI / 证书校验仍用原域名），
   连接的就是检查过的地址，DNS 重绑定（检查时是公网、连接时变内网）无从下手。
4. 连上之后再读一次对端地址复核（拿得到时），不通过立即断开。
5. 去掉 ``Cookie``、``Authorization``、``Proxy-Authorization`` 请求头。
"""

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str, int], Awaitable[Sequence[str]]]
"""``async (host, port) -> [ip, ...]``：解析域名的全部地址（测试里换成假的）。"""

DEFAULT_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443})
_DEFAULT_PORTS = {"http": 80, "https": 443}
BLOCKED_HOSTNAMES = frozenset({"localhost"})
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")

EXTRA_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("100.64.0.0/10"),  # 运营商级 NAT；阿里云元数据 100.100.100.200 在其中
    ipaddress.ip_network("168.63.129.16/32"),  # Azure 平台地址（属于公网段，必须单独列出）
    ipaddress.ip_network("::/96"),  # IPv4 兼容地址（已废弃），可能内嵌内网 IPv4
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64，可能内嵌内网 IPv4
    ipaddress.ip_network("64:ff9b:1::/48"),  # 本地 NAT64
    ipaddress.ip_network("2002::/16"),  # 6to4，可能内嵌内网 IPv4
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IPv6 元数据
)
"""``is_global`` 判断不到、但实际是内部服务的地址段。发现新的云厂商元数据地址时往这里加。"""

_STRIPPED_REQUEST_HEADERS = frozenset({b"cookie", b"authorization", b"proxy-authorization"})


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------


class FetchError(Exception):
    """出站抓取失败的基类。``str(err)`` 是给用户看的原因，不含内网地址等探测细节。

    Attributes:
        transient: 是否值得稍后重试（超时、连接失败为 True；被拦截、太大为 False）。
        detail: 写日志用的细节（可能含地址），不要展示给用户。
    """

    transient: bool = False
    default_message = "抓取失败"

    def __init__(self, message: str | None = None, *, detail: str = "") -> None:
        super().__init__(message or self.default_message)
        self.detail = detail


class BlockedUrlError(FetchError):
    """URL 或它解析出的地址不允许访问（SSRF 规则拦截）。"""

    default_message = "这个地址不允许访问"


class TooManyRedirectsError(FetchError):
    """重定向次数超过上限。"""

    default_message = "网页跳转次数过多"


class ResponseTooLargeError(FetchError):
    """响应（解压后）超过大小上限。"""

    default_message = "网页太大"


class FetchTimeoutError(FetchError):
    """连接或整体超时。"""

    transient = True
    default_message = "访问超时"


class FetchConnectionError(FetchError):
    """解析失败、连接失败、连接中断。"""

    transient = True
    default_message = "无法连接到这个网站"


class UnsupportedContentTypeError(FetchError):
    """响应的内容类型不在调用方允许的范围内。"""

    default_message = "不支持的网页内容类型"

    def __init__(self, content_type: str) -> None:
        super().__init__(detail=content_type)
        self.content_type = content_type


class ContentDecodingError(FetchError):
    """响应的压缩编码不支持或解不开。"""

    default_message = "网页内容无法解码"


# ---------------------------------------------------------------------------
# 地址与 URL 检查
# ---------------------------------------------------------------------------


def parse_ip(raw: str) -> IPAddress | None:
    """把字符串解析成 IP（去掉 IPv6 的 ``%zone``）；不是 IP 字面量时返回 None。"""
    try:
        return ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return None


def is_public_address(raw: str | IPAddress) -> bool:
    """是否是允许访问的公网地址。

    拒绝 ``is_global`` 为假的全部地址（私网、回环、链路本地含 169.254.169.254、保留、
    未指定等），以及组播和 ``EXTRA_BLOCKED_NETWORKS``。``::ffff:x.x.x.x`` 按内嵌的 IPv4 判断。
    不是合法 IP 时返回 False。
    """
    ip = parse_ip(raw) if isinstance(raw, str) else raw
    if ip is None:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return not any(ip in net for net in EXTRA_BLOCKED_NETWORKS if net.version == ip.version)


async def system_resolver(host: str, port: int) -> list[str]:
    """用 ``loop.getaddrinfo`` 解析全部 TCP 地址（去重，保持顺序）。"""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def url_host(url: httpx.URL) -> str:
    """URL 的主机名：IDNA 编码后的 ASCII、小写、去掉末尾的点；IPv6 不带方括号。"""
    return url.raw_host.decode("ascii").lower().rstrip(".")


def url_port(url: httpx.URL) -> int:
    """URL 的端口（没写时取协议默认端口）。"""
    return url.port or _DEFAULT_PORTS.get(url.scheme, 0)


@dataclass(frozen=True)
class SsrfPolicy:
    """出站请求的 URL 和地址规则。

    Attributes:
        allowed_ports: 允许的端口，默认 80、443（``CICADA_SSRF_ALLOW_PORTS``，由使用方读取后传入）。
    """

    allowed_ports: frozenset[int] = field(default=DEFAULT_ALLOWED_PORTS)

    def check_url(self, url: str | httpx.URL) -> httpx.URL:
        """检查 URL 本身（不解析域名），返回解析后的 ``httpx.URL``（去掉 fragment）。

        Raises:
            BlockedUrlError: 格式不对、协议不对、带账号密码、端口不允许、主机名是内部名字。
        """
        try:
            parsed = url if isinstance(url, httpx.URL) else httpx.URL(url)
        except (httpx.InvalidURL, TypeError, ValueError) as err:
            raise BlockedUrlError("链接格式不正确", detail=str(err)) from err
        if parsed.scheme not in _DEFAULT_PORTS:
            raise BlockedUrlError(detail=f"协议 {parsed.scheme!r}")
        if parsed.userinfo:
            raise BlockedUrlError(detail="URL 带账号密码")
        host = url_host(parsed)
        if not host:
            raise BlockedUrlError("链接格式不正确", detail="没有主机名")
        if url_port(parsed) not in self.allowed_ports:
            raise BlockedUrlError(detail=f"端口 {url_port(parsed)}")
        if host in BLOCKED_HOSTNAMES or host.endswith(BLOCKED_HOST_SUFFIXES):
            raise BlockedUrlError(detail=f"主机名 {host}")
        ip = parse_ip(host)
        if ip is not None and not is_public_address(ip):
            raise BlockedUrlError(detail=f"地址 {ip}")
        return parsed.copy_with(fragment=None)

    async def resolve_public(self, host: str, port: int, resolver: Resolver) -> list[str]:
        """解析主机名，要求**每一个**地址都是公网地址；IP 字面量直接检查。

        Raises:
            BlockedUrlError: 有任何一个地址不是公网地址。
            FetchConnectionError: 解析失败或没有地址。
        """
        literal = parse_ip(host)
        if literal is not None:
            if not is_public_address(literal):
                raise BlockedUrlError(detail=f"地址 {literal}")
            return [str(literal)]
        try:
            addresses = list(await resolver(host, port))
        except (OSError, UnicodeError) as err:
            raise FetchConnectionError("无法解析这个网站的域名", detail=f"{host}: {err}") from err
        if not addresses:
            raise FetchConnectionError("无法解析这个网站的域名", detail=host)
        blocked = [addr for addr in addresses if not is_public_address(addr)]
        if blocked:
            raise BlockedUrlError(detail=f"{host} 解析到 {', '.join(blocked)}")
        return [str(parse_ip(addr)) for addr in addresses]


def _peer_address(response: httpx.Response) -> str | None:
    stream = response.extensions.get("network_stream")
    get_extra_info = getattr(stream, "get_extra_info", None)
    if get_extra_info is None:
        return None
    addr = get_extra_info("server_addr")
    if isinstance(addr, tuple) and addr:
        return str(addr[0])
    if isinstance(addr, str):
        return addr
    return None


# ---------------------------------------------------------------------------
# 传输层
# ---------------------------------------------------------------------------


class GuardedTransport(httpx.AsyncBaseTransport):
    """做 SSRF 检查、并把连接固定到检查过的 IP 的 httpx 传输层。

    用法：``httpx.AsyncClient(transport=GuardedTransport(), trust_env=False)``。
    重定向时每一跳都会再经过这里（不论是否由 httpx 自动跟随）；被拦截时抛 ``BlockedUrlError``
    （它不是 httpx 的异常，调用方要单独捕获）。
    """

    def __init__(
        self,
        *,
        policy: SsrfPolicy | None = None,
        resolver: Resolver = system_resolver,
        inner: httpx.AsyncBaseTransport | None = None,
        resolve_timeout: float = 5.0,
    ) -> None:
        """创建传输层。

        Args:
            policy: URL 与端口规则。
            resolver: 域名解析函数（测试里换成假的）。
            inner: 真正发请求的传输层；None 时用不读环境变量代理、不重试的 ``AsyncHTTPTransport``。
            resolve_timeout: 域名解析的超时（秒）。
        """
        self.policy = policy or SsrfPolicy()
        self._resolver = resolver
        self._inner = inner or httpx.AsyncHTTPTransport(trust_env=False, retries=0)
        self._resolve_timeout = resolve_timeout

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """检查并发送一个请求。

        Raises:
            BlockedUrlError: 被 SSRF 规则拦截。
            FetchConnectionError: 域名解析失败。
            FetchTimeoutError: 域名解析超时。
        """
        url = self.policy.check_url(request.url)
        host = url_host(url)
        try:
            async with asyncio.timeout(self._resolve_timeout):
                addresses = await self.policy.resolve_public(host, url_port(url), self._resolver)
        except TimeoutError as err:
            raise FetchTimeoutError("解析域名超时", detail=host) from err
        pinned = addresses[0]
        extensions = dict(request.extensions)
        if url.scheme == "https" and parse_ip(host) is None:
            extensions["sni_hostname"] = host  # TLS 握手和证书校验仍用原域名
        headers = [
            (name, value)
            for name, value in request.headers.raw
            if name.lower() not in _STRIPPED_REQUEST_HEADERS
        ]
        pinned_request = httpx.Request(
            request.method,
            url.copy_with(host=pinned),
            headers=headers,  # 含原来的 Host 头
            stream=request.stream,
            extensions=extensions,
        )
        response = await self._inner.handle_async_request(pinned_request)
        peer = _peer_address(response)
        if peer is not None and not is_public_address(peer):
            await response.aclose()
            raise BlockedUrlError(detail=f"{host} 实际连接到 {peer}")
        return response

    async def aclose(self) -> None:
        """关闭内部传输层的连接池。"""
        await self._inner.aclose()


def parse_allowed_ports(raw: str | Collection[int] | None) -> frozenset[int]:
    """解析 ``CICADA_SSRF_ALLOW_PORTS``（如 ``"80,443"``）；为空时用默认值。

    Raises:
        ValueError: 不是 1–65535 的整数。
    """
    if raw is None or raw == "":
        return DEFAULT_ALLOWED_PORTS
    items = [part.strip() for part in raw.split(",")] if isinstance(raw, str) else list(raw)
    ports: set[int] = set()
    for item in items:
        if item == "":
            continue
        port = int(item)
        if not 1 <= port <= 65535:
            raise ValueError(f"端口不合法: {item}")
        ports.add(port)
    return frozenset(ports) or DEFAULT_ALLOWED_PORTS
