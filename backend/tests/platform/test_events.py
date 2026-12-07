"""事件日志：同事务写入、自动带 request id、只追加、大小与格式校验。"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from cicada.platform.db import Database, SqlAlchemyUnitOfWork
from cicada.platform.events import EventLogWriter, InvalidEventError
from cicada.platform.logging import bind_log_context


async def all_events(database: Database) -> list[dict[str, object]]:
    async with database.session_factory() as session:
        rows = await session.execute(text("SELECT * FROM events ORDER BY id"))
        return [dict(r._mapping) for r in rows]


async def test_append_in_unit_of_work_with_request_id(database: Database) -> None:
    with bind_log_context(request_id="req-42"):
        async with SqlAlchemyUnitOfWork(database.session_factory) as uow:
            await uow.events.append("records.record.created", "record", "7", {"kind": "text"})
            await uow.commit()
    [event] = await all_events(database)
    assert event["type"] == "records.record.created"
    assert event["subject_type"] == "record"
    assert event["subject_id"] == "7"
    assert event["data"] == {"kind": "text"}
    assert event["request_id"] == "req-42"


async def test_uncommitted_events_are_discarded(database: Database) -> None:
    async with SqlAlchemyUnitOfWork(database.session_factory) as uow:
        await uow.events.append("records.record.created", "record", "1")
    assert await all_events(database) == []


async def test_events_cannot_be_updated(database: Database) -> None:
    await EventLogWriter(database.session_factory).append("identity.login.failed", "login", "1")
    with pytest.raises(DBAPIError, match="只能追加"):
        async with database.transaction() as session:
            await session.execute(text("UPDATE events SET subject_id = '2'"))
    # 删除不受限制（保留策略要用）
    async with database.transaction() as session:
        await session.execute(text("DELETE FROM events"))
    assert await all_events(database) == []


async def test_oversized_event_rolls_back_business_transaction(database: Database) -> None:
    async def use_case() -> None:
        async with SqlAlchemyUnitOfWork(database.session_factory) as uow:
            await uow.jobs.enqueue("records.process", {"record_id": 1})
            await uow.events.append("records.record.created", "record", "1", {"x": "a" * 9000})
            await uow.commit()

    with pytest.raises(InvalidEventError, match="8 KB"):
        await use_case()
    assert await all_events(database) == []
    async with database.session_factory() as session:
        count = (await session.execute(text("SELECT count(*) FROM jobs"))).scalar_one()
    assert count == 0


@pytest.mark.parametrize(
    "event_type", ["records.created", "Records.record.created", "records.record.created.x", ""]
)
async def test_event_type_format_is_checked(database: Database, event_type: str) -> None:
    with pytest.raises(InvalidEventError, match="格式"):
        await EventLogWriter(database.session_factory).append(event_type, "record", "1")


async def test_event_data_must_be_json(database: Database) -> None:
    with pytest.raises(InvalidEventError, match="序列化"):
        await EventLogWriter(database.session_factory).append(
            "records.record.created", "record", "1", {"x": {1, 2}}
        )
