"""settings 表读写与时区唤醒触发器。"""

import asyncio
import secrets

import asyncpg

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.settings_store import SettingsStore, get_setting, set_setting


async def test_get_set_delete(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    assert await store.get("user.locale") is None
    await store.set("user.locale", "zh-CN")
    await store.set("notifications.vapid", {"publicKey": "pk", "subject": None})
    assert await store.get("user.locale") == "zh-CN"
    assert await store.get("notifications.vapid") == {"publicKey": "pk", "subject": None}
    await store.set("user.locale", "en-US")
    assert await store.get("user.locale") == "en-US"
    assert await store.delete("user.locale")
    assert not await store.delete("user.locale")
    assert await store.get("user.locale") is None


async def test_get_or_create_is_race_safe(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    values = await asyncio.gather(
        *(
            store.get_or_create("identity.jwt_secret", lambda: secrets.token_hex(16))
            for _ in range(8)
        )
    )
    assert len(set(map(str, values))) == 1
    assert await store.get("identity.jwt_secret") == values[0]


async def test_timezone_default(database: Database) -> None:
    store = SettingsStore(database.session_factory)
    assert await store.timezone_name() == "Asia/Shanghai"
    await store.set("user.timezone", "Europe/Berlin")
    assert await store.timezone_name() == "Europe/Berlin"


async def test_in_transaction_helpers(database: Database) -> None:
    async with database.transaction() as session:
        await set_setting(session, "records.threshold", 0.8)
        assert await get_setting(session, "records.threshold") == 0.8
    store = SettingsStore(database.session_factory)
    assert await store.get("records.threshold") == 0.8


async def test_only_timezone_changes_wake_worker(settings: Settings, database: Database) -> None:
    conn = await asyncpg.connect(settings.asyncpg_dsn)
    received: list[str] = []
    await conn.add_listener("cicada_wakeup", lambda *args: received.append(args[3]))
    try:
        store = SettingsStore(database.session_factory)
        await store.set("user.locale", "zh-CN")
        await asyncio.sleep(0.2)
        assert received == []
        await store.set("user.timezone", "Asia/Tokyo")
        for _ in range(50):
            if received:
                break
            await asyncio.sleep(0.01)
        assert received == ["settings"]
    finally:
        await conn.close()
