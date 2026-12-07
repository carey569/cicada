"""订阅 endpoint 的 SSRF 检查。"""

import pytest

from cicada.notifications.adapters.endpoint_guard import PublicEndpointGuard
from cicada.notifications.domain.errors import InvalidPushEndpointError
from tests.notifications.fakes import public_resolver


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://push.example.com/abc",
        "https://127.0.0.1/push",
        "https://10.0.0.5/push",
        "https://[::1]/push",
        "https://[::ffff:127.0.0.1]/push",
        "https://169.254.169.254/latest",
        "https://100.100.100.200/x",
        "https://localhost/push",
        "https://push.internal/x",
        "https://user:pass@push.example.com/x",
        "https://push.example.com:8443/x",
        "ftp://push.example.com/x",
        "https://push.example.com/" + "a" * 2100,
    ],
)
async def test_rejects_unsafe_endpoints(endpoint: str) -> None:
    guard = PublicEndpointGuard(public_resolver())
    with pytest.raises(InvalidPushEndpointError):
        await guard.check(endpoint)


async def test_rejects_names_resolving_to_private_addresses() -> None:
    async def mixed(host: str, port: int) -> list[str]:
        return ["142.250.72.10", "192.168.1.5"]

    with pytest.raises(InvalidPushEndpointError):
        await PublicEndpointGuard(mixed).check("https://push.example.com/abc")


async def test_rejects_unresolvable_names() -> None:
    async def failing(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(InvalidPushEndpointError):
        await PublicEndpointGuard(failing).check("https://push.example.com/abc")


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://fcm.googleapis.com/fcm/send/abc:def",
        "https://web.push.apple.com/QGx",
        "https://push.example.com:443/abc",
        "https://8.8.8.8/abc",
    ],
)
async def test_accepts_public_https_endpoints(endpoint: str) -> None:
    await PublicEndpointGuard(public_resolver()).check(endpoint)
