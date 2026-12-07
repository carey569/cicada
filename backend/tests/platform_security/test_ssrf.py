"""SSRF：地址段、URL 规则、DNS 解析结果、固定 IP 的传输层、连接后复核。"""

import asyncio
from collections.abc import Mapping, Sequence

import httpx
import pytest

from cicada.platform.security.fetch import SafeFetcher
from cicada.platform.security.ssrf import (
    BlockedUrlError,
    FetchConnectionError,
    GuardedTransport,
    SsrfPolicy,
    is_public_address,
    parse_allowed_ports,
)


def fake_resolver(table: Mapping[str, Sequence[str]]):  # type: ignore[no-untyped-def]
    calls: list[str] = []

    async def resolve(host: str, port: int) -> list[str]:
        calls.append(host)
        if host not in table:
            raise OSError(f"NXDOMAIN {host}")
        return list(table[host])

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.255.255.254",
        "10.0.0.1",
        "172.16.5.4",
        "192.168.1.1",
        "169.254.169.254",  # AWS / GCP / Azure 元数据
        "169.254.0.23",  # 腾讯云元数据
        "100.100.100.200",  # 阿里云元数据
        "100.64.0.1",
        "168.63.129.16",
        "0.0.0.0",  # noqa: S104  被检查的地址，不是监听地址
        "224.0.0.1",
        "239.255.255.250",
        "255.255.255.255",
        "192.0.2.10",  # 文档保留段
        "::1",
        "::",
        "fe80::1",
        "fe80::1%eth0",
        "fc00::1",
        "fd12:3456::1",
        "fd00:ec2::254",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "::7f00:1",
        "64:ff9b::a00:1",
        "2002:7f00:1::1",
        "ff02::1",
        "2001:db8::1",
        "not-an-ip",
        "",
    ],
)
def test_blocked_addresses(address: str) -> None:
    assert not is_public_address(address)


@pytest.mark.parametrize(
    "address", ["93.184.216.34", "8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.8.8"]
)
def test_public_addresses(address: str) -> None:
    assert is_public_address(address)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://example.com/_x",
        "ftp://example.com/",
        "javascript:alert(1)",
        "http://user:pass@example.com/",
        "http://user@example.com/",
        "http://example.com:8080/",
        "https://example.com:22/",
        "http://localhost/",
        "http://LOCALHOST./",
        "http://foo.localhost/",
        "http://printer.local/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://10.0.0.1/",
        "http:///nohost",
        "not a url",
    ],
)
def test_check_url_rejects(url: str) -> None:
    with pytest.raises(BlockedUrlError) as info:
        SsrfPolicy().check_url(url)
    assert "127.0.0.1" not in str(info.value)  # 给用户的原因不带探测细节


def test_check_url_accepts_public() -> None:
    policy = SsrfPolicy()
    url = policy.check_url("https://Example.COM/path?q=1#frag")
    assert str(url) == "https://example.com/path?q=1"
    assert policy.check_url("http://example.com:80/").port is None
    assert SsrfPolicy(frozenset({8080})).check_url("http://example.com:8080/")


async def test_resolution_must_be_all_public() -> None:
    policy = SsrfPolicy()
    resolver = fake_resolver(
        {
            "good.test": ["93.184.216.34", "2606:4700:4700::1111"],
            "mixed.test": ["93.184.216.34", "10.0.0.5"],
            "rebind.test": ["127.0.0.1"],
            "empty.test": [],
            "2130706433": ["127.0.0.1"],  # 十进制写法的 127.0.0.1
        }
    )
    assert await policy.resolve_public("good.test", 443, resolver) == [
        "93.184.216.34",
        "2606:4700:4700::1111",
    ]
    for host in ("mixed.test", "rebind.test", "2130706433"):
        with pytest.raises(BlockedUrlError):
            await policy.resolve_public(host, 80, resolver)
    with pytest.raises(FetchConnectionError) as info:
        await policy.resolve_public("empty.test", 80, resolver)
    assert info.value.transient
    with pytest.raises(FetchConnectionError):
        await policy.resolve_public("missing.test", 80, resolver)
    # IP 字面量不走解析
    assert await policy.resolve_public("8.8.8.8", 80, resolver) == ["8.8.8.8"]


async def test_transport_pins_resolved_ip_and_strips_credentials() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    transport = GuardedTransport(
        resolver=fake_resolver({"example.com": ["93.184.216.34"]}),
        inner=httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        response = await client.get(
            "https://example.com/a?b=1",
            headers={"Cookie": "sid=1", "Authorization": "Bearer x"},
        )
    assert response.status_code == 200
    assert str(response.url) == "https://example.com/a?b=1"
    sent = seen[0]
    assert str(sent.url) == "https://93.184.216.34/a?b=1"
    assert sent.headers["host"] == "example.com"
    assert sent.extensions["sni_hostname"] == "example.com"
    assert "cookie" not in sent.headers
    assert "authorization" not in sent.headers


async def test_transport_blocks_dns_pointing_inside() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("不应该发出请求")

    transport = GuardedTransport(
        resolver=fake_resolver({"evil.test": ["192.168.0.10"]}),
        inner=httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(BlockedUrlError):
            await client.get("http://evil.test/")


class _FakeStream:
    def __init__(self, peer: tuple[str, int]) -> None:
        self.peer = peer

    def get_extra_info(self, info: str) -> object:
        return self.peer if info == "server_addr" else None


async def test_transport_rechecks_peer_after_connect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="secret", extensions={"network_stream": _FakeStream(("10.0.0.7", 80))}
        )

    transport = GuardedTransport(
        resolver=fake_resolver({"example.com": ["93.184.216.34"]}),
        inner=httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(BlockedUrlError):
            await client.get("http://example.com/")


async def test_real_socket_never_contacted() -> None:
    """真实的本机服务：域名解析到 127.0.0.1、直接写 127.0.0.1，都在连接前被拦下。"""
    connections = 0

    async def on_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections
        connections += 1
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(on_connect, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        fetcher = SafeFetcher(
            policy=SsrfPolicy(frozenset({80, 443, port})),
            resolver=fake_resolver({"public.test": ["127.0.0.1"]}),
        )
        async with fetcher:
            for url in (f"http://public.test:{port}/", f"http://127.0.0.1:{port}/"):
                with pytest.raises(BlockedUrlError):
                    await fetcher.fetch(url)
    finally:
        server.close()
        await server.wait_closed()
    assert connections == 0


def test_parse_allowed_ports() -> None:
    assert parse_allowed_ports(None) == frozenset({80, 443})
    assert parse_allowed_ports("") == frozenset({80, 443})
    assert parse_allowed_ports("80, 443,8443") == frozenset({80, 443, 8443})
    with pytest.raises(ValueError, match="端口"):
        parse_allowed_ports("0")
    with pytest.raises(ValueError, match="invalid literal"):
        parse_allowed_ports("http")
