"""VAPID 密钥首次生成并存进 settings（真实数据库）；subject 的选取。"""

import asyncio
import base64

import pytest
from py_vapid import Vapid02  # type: ignore[import-untyped]

from cicada.notifications.adapters.vapid import (
    VAPID_SETTINGS_KEY,
    SettingsVapidKeyStore,
    resolve_subject,
)
from cicada.notifications.domain.errors import PushNotConfiguredError
from cicada.platform.db import Database
from cicada.platform.settings_store import SettingsStore


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


async def test_first_use_generates_and_stores_keys(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    vapid = SettingsVapidKeyStore(store, ["mailto:me@example.com"])
    keys = await vapid.get_or_create()
    assert len(_decode(keys.public_key)) == 65
    assert _decode(keys.public_key)[0] == 4
    assert len(_decode(keys.private_key)) == 32
    assert keys.subject == "mailto:me@example.com"
    stored = await store.get(VAPID_SETTINGS_KEY)
    assert stored == {
        "publicKey": keys.public_key,
        "privateKey": keys.private_key,
        "subject": "mailto:me@example.com",
    }
    # 生成的私钥能被 py-vapid 读取并签名
    signer = Vapid02.from_raw(keys.private_key.encode())
    headers = signer.sign({"sub": keys.subject, "aud": "https://push.example.com"})
    assert "vapid" in headers["Authorization"]
    # 另一个进程读到的是同一对密钥
    again = await SettingsVapidKeyStore(store, ["https://cicada.example.com"]).get_or_create()
    assert again.public_key == keys.public_key
    assert again.subject == "https://cicada.example.com"


async def test_concurrent_first_use_creates_one_keypair(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    results = await asyncio.gather(
        *(SettingsVapidKeyStore(store, ["mailto:a@b.c"]).get_or_create() for _ in range(5))
    )
    assert len({r.public_key for r in results}) == 1
    assert len({r.private_key for r in results}) == 1


async def test_regenerate_replaces_keys(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    vapid = SettingsVapidKeyStore(store, ["mailto:a@b.c"])
    old = await vapid.get_or_create()
    new = await vapid.regenerate()
    assert new.public_key != old.public_key
    assert (await vapid.get_or_create()).public_key == new.public_key


async def test_not_configured_without_usable_subject(database: Database) -> None:
    vapid = SettingsVapidKeyStore(
        SettingsStore(database.session_factory), [None, "http://localhost:5173"]
    )
    with pytest.raises(PushNotConfiguredError):
        await vapid.get_or_create()


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        (["mailto:me@example.com", "https://a.example"], "mailto:me@example.com"),
        ([None, "https://cicada.example.com"], "https://cicada.example.com"),
        (["  ", "http://localhost:5173"], None),
        (["mailto:", None], None),
    ],
)
def test_resolve_subject(candidates: list[str | None], expected: str | None) -> None:
    assert resolve_subject(candidates) == expected
