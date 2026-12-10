"""提醒接口：统一响应体、状态码、错误码；通知按钮按 fireId 幂等（真实数据库 + 假时钟）。"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from cicada.notifications.module import NotificationsSettings
from cicada.notifications.module import make_builder as notifications_builder
from cicada.platform.db import Database
from cicada.platform.modules import ModuleBuilder
from cicada.reminders.adapters.db.uow import RemindersUnitOfWork
from cicada.reminders.adapters.rrule import DateutilRecurrenceCalculator
from cicada.reminders.app.fire_due_reminders import FireDueReminders
from cicada.reminders.module import make_builder as reminders_builder
from tests.conftest import ClientFactory
from tests.fakes import FakeClock
from tests.notifications.fakes import FakePushSender, FakeSleep, public_resolver
from tests.reminders.fakes import NOW, FakeNotifier

BASE = "/api/v1/reminders"


def iso(minutes: float) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def assert_envelope(response: httpx.Response, status: int, code: str) -> Any:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"code", "message", "data", "requestId"}
    assert body["code"] == code
    assert body["requestId"]
    return body["data"]


class Api:
    def __init__(self, client: httpx.AsyncClient, database: Database, clock: FakeClock) -> None:
        self.client = client
        self.database = database
        self.clock = clock
        self.notifier = FakeNotifier()

    async def create(self, **body: Any) -> dict[str, Any]:
        payload = {"title": "给妈妈打电话", "fireAt": iso(30), **body}
        return assert_envelope(await self.client.post(BASE, json=payload), 201, "OK")  # type: ignore[no-any-return]

    async def fire(self, minutes: float) -> None:
        """把时钟拨到 NOW + minutes，跑一轮到点推送（相当于 worker）。"""
        self.clock.set(NOW + timedelta(minutes=minutes))
        fire_due = FireDueReminders(
            lambda: RemindersUnitOfWork(self.database.session_factory),
            DateutilRecurrenceCalculator(),
            self.notifier,
        )
        await fire_due(self.clock.now())

    async def event_count(self, type_: str) -> int:
        async with self.database.session_factory() as session:
            value = await session.scalar(
                text("SELECT count(*) FROM events WHERE type = :t"), {"t": type_}
            )
        return int(value or 0)


def builders(clock: FakeClock) -> list[ModuleBuilder]:
    return [
        notifications_builder(
            settings=NotificationsSettings(_env_file=None, vapid_subject="mailto:me@example.com"),  # type: ignore[call-arg]
            sender=FakePushSender(),
            resolver=public_resolver(),
            sleep=FakeSleep(),
        ),
        reminders_builder(clock=clock),
    ]


@pytest.fixture
async def api(client_factory: ClientFactory, database: Database) -> Any:
    clock = FakeClock(NOW)
    async with client_factory(builders(clock)) as client:
        yield Api(client, database, clock)


async def test_create_and_get(api: Api) -> None:
    created = await api.create(rrule="FREQ=WEEKLY;BYDAY=MO", fireAt="2026-12-14T09:30:00+08:00")
    assert created["fireAt"] == "2026-12-14T01:30:00Z"
    assert created["nextFireAt"] == "2026-12-14T01:30:00Z"
    assert created["recurrenceLabel"] == "每周一 09:30"
    assert created["timezone"] == "Asia/Shanghai"
    assert created["status"] == "active"
    assert created["source"] == "manual"
    assert created["sourceRecordId"] is None
    assert isinstance(created["id"], str)
    detail = assert_envelope(await api.client.get(f"{BASE}/{created['id']}"), 200, "OK")
    assert detail["fires"] == []
    assert detail["title"] == "给妈妈打电话"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"fireAt": "2026-12-07T09:58:00+08:00"}, 400, "REMINDER_IN_PAST"),
        ({"fireAt": "2026-12-08T09:00:00"}, 400, "INVALID_ARGUMENT"),
        ({"rrule": "FREQ=SECONDLY"}, 400, "REMINDER_INVALID_RRULE"),
        ({"rrule": "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30"}, 400, "REMINDER_INVALID_RRULE"),
        ({"timezone": "Mars/Base"}, 400, "INVALID_ARGUMENT"),
        ({"title": ""}, 400, "INVALID_ARGUMENT"),
        ({"title": "长" * 201}, 400, "INVALID_ARGUMENT"),
    ],
)
async def test_create_errors(api: Api, body: dict[str, Any], status: int, code: str) -> None:
    payload = {"title": "x", "fireAt": iso(30), **body}
    data = assert_envelope(await api.client.post(BASE, json=payload), status, code)
    if code == "REMINDER_INVALID_RRULE":
        assert data is None


async def test_list_groups_and_filters(api: Api) -> None:
    upcoming = await api.create(fireAt=iso(120))
    recurring = await api.create(fireAt=iso(60), rrule="FREQ=DAILY")
    attention = await api.create(fireAt=iso(10))
    await api.fire(11)

    async def ids(query: str) -> list[str]:
        data = assert_envelope(await api.client.get(f"{BASE}?{query}"), 200, "OK")
        return [item["id"] for item in data["items"]]

    assert await ids("group=upcoming") == [upcoming["id"]]
    assert await ids("group=recurring") == [recurring["id"]]
    assert await ids("group=attention") == [attention["id"]]
    assert await ids("status=active,fired&pageSize=2") == [attention["id"], recurring["id"]]
    assert await ids(f"dueFrom={iso(90)}&dueTo={iso(180)}") == [upcoming["id"]]
    page = assert_envelope(await api.client.get(f"{BASE}?page=2&pageSize=2"), 200, "OK")
    assert (page["total"], page["page"], page["pageSize"], len(page["items"])) == (3, 2, 2, 1)
    assert_envelope(await api.client.get(f"{BASE}?status=bogus"), 400, "INVALID_ARGUMENT")
    assert_envelope(await api.client.get(f"{BASE}?group=bogus"), 400, "INVALID_ARGUMENT")
    assert_envelope(
        await api.client.get(f"{BASE}?dueFrom=2026-12-07T10:00:00"), 400, "INVALID_ARGUMENT"
    )


async def test_patch(api: Api) -> None:
    created = await api.create()
    rid = created["id"]
    renamed = assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"title": "打电话", "note": "问好"}), 200, "OK"
    )
    assert (renamed["title"], renamed["note"]) == ("打电话", "问好")
    cleared = assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"note": None}), 200, "OK"
    )
    assert cleared["note"] is None
    assert cleared["title"] == "打电话"
    moved = assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"fireAt": iso(90)}), 200, "OK"
    )
    assert moved["nextFireAt"] == iso(90)
    assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"title": None}), 400, "INVALID_ARGUMENT"
    )
    assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"fireAt": iso(-5)}), 400, "REMINDER_IN_PAST"
    )
    assert_envelope(
        await api.client.patch(f"{BASE}/999", json={"title": "x"}), 404, "REMINDER_NOT_FOUND"
    )
    assert_envelope(await api.client.delete(f"{BASE}/{rid}"), 200, "OK")
    assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"title": "x"}), 409, "REMINDER_NOT_ACTIVE"
    )


async def test_delete_is_cancel_and_idempotent(api: Api) -> None:
    rid = (await api.create())["id"]
    assert assert_envelope(await api.client.delete(f"{BASE}/{rid}?reason=undo"), 200, "OK") is None
    assert_envelope(await api.client.delete(f"{BASE}/{rid}"), 200, "OK")
    detail = assert_envelope(await api.client.get(f"{BASE}/{rid}"), 200, "OK")
    assert detail["status"] == "cancelled"
    assert detail["cancelledAt"] is not None
    assert await api.event_count("reminders.reminder.cancelled") == 1
    assert_envelope(await api.client.delete(f"{BASE}/999"), 404, "REMINDER_NOT_FOUND")
    assert_envelope(await api.client.get(f"{BASE}/abc"), 400, "INVALID_ARGUMENT")


async def test_notification_buttons_are_idempotent_by_fire_id(api: Api) -> None:
    rid = (await api.create(fireAt=iso(30)))["id"]
    await api.fire(31)
    [push] = api.notifier.reminder_pushes()
    fire_id = push.fire_id
    assert push.reminder_id == rid
    assert fire_id is not None

    # 「10 分钟后」按钮点了两次（第二次 fireId 是数字也接受）
    first = assert_envelope(
        await api.client.post(f"{BASE}/{rid}/snooze", json={"option": "10m", "fireId": fire_id}),
        200,
        "OK",
    )
    api.clock.set(NOW + timedelta(minutes=32))
    second = assert_envelope(
        await api.client.post(
            f"{BASE}/{rid}/snooze", json={"option": "10m", "fireId": int(fire_id)}
        ),
        200,
        "OK",
    )
    assert first["snoozeUntil"] == second["snoozeUntil"] == iso(41)
    assert second["snoozeCount"] == 1
    assert second["status"] == "active"
    assert await api.event_count("reminders.reminder.snoozed") == 1

    # 推迟到点后再推送一次，「完成」按钮点了两次
    await api.fire(41)
    pushes = api.notifier.reminder_pushes()
    assert len(pushes) == 2
    second_fire = pushes[1].fire_id
    done = assert_envelope(
        await api.client.post(f"{BASE}/{rid}/complete", json={"fireId": second_fire}), 200, "OK"
    )
    again = assert_envelope(
        await api.client.post(f"{BASE}/{rid}/complete", json={"fireId": second_fire}), 200, "OK"
    )
    assert done["status"] == again["status"] == "done"
    assert await api.event_count("reminders.reminder.completed") == 1
    detail = assert_envelope(await api.client.get(f"{BASE}/{rid}"), 200, "OK")
    assert [(f["kind"], f["ackAction"]) for f in detail["fires"]] == [
        ("snoozed", "complete"),
        ("scheduled", "snooze"),
    ]
    assert detail["fires"][0]["deliveryStatus"] == "sent"


async def test_complete_without_body_and_errors(api: Api) -> None:
    rid = (await api.create())["id"]
    assert_envelope(
        await api.client.post(f"{BASE}/{rid}/snooze", json={"option": "10m"}),
        409,
        "REMINDER_NOT_ACTIVE",
    )
    done = assert_envelope(await api.client.post(f"{BASE}/{rid}/complete"), 200, "OK")
    assert done["status"] == "done"
    assert_envelope(
        await api.client.post(f"{BASE}/{rid}/snooze", json={"option": "10m"}),
        409,
        "REMINDER_NOT_ACTIVE",
    )
    assert_envelope(await api.client.post(f"{BASE}/999/complete"), 404, "REMINDER_NOT_FOUND")

    other = (await api.create(fireAt=iso(5)))["id"]
    await api.fire(6)
    assert_envelope(
        await api.client.post(f"{BASE}/{other}/snooze", json={"option": "10m", "fireId": "99999"}),
        404,
        "REMINDER_NOT_FOUND",
    )
    assert_envelope(
        await api.client.post(f"{BASE}/{other}/snooze", json={"option": "custom"}),
        400,
        "INVALID_ARGUMENT",
    )
    assert_envelope(
        await api.client.post(f"{BASE}/{other}/snooze", json={"option": "forever"}),
        400,
        "INVALID_ARGUMENT",
    )
    custom = assert_envelope(
        await api.client.post(
            f"{BASE}/{other}/snooze", json={"option": "custom", "until": iso(120)}
        ),
        200,
        "OK",
    )
    assert custom["nextFireAt"] == iso(120)
    morning = assert_envelope(
        await api.client.post(f"{BASE}/{other}/snooze", json={"option": "tomorrow-morning"}),
        200,
        "OK",
    )
    assert morning["nextFireAt"] == "2026-12-08T01:00:00Z"


async def test_advance_create_patch_and_errors(api: Api) -> None:
    created = await api.create(fireAt=iso(3 * 24 * 60), advance=["P1D", "PT2H"])
    assert created["advance"] == ["P1D", "PT2H"]
    assert created["advanceLabel"] == "提前 1 天、2 小时"
    assert created["nextNoticeAt"] == iso(2 * 24 * 60)
    assert created["nextFireAt"] == iso(3 * 24 * 60)
    rid = created["id"]
    patched = assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"advance": ["P1W"]}), 200, "OK"
    )
    assert (patched["advance"], patched["advanceLabel"]) == (["P7D"], "提前 1 周")
    cleared = assert_envelope(
        await api.client.patch(f"{BASE}/{rid}", json={"advance": None}), 200, "OK"
    )
    assert (cleared["advance"], cleared["nextNoticeAt"]) == ([], None)
    for bad in (["P1M"], ["P400D"], ["P1D"] * 6):
        payload = {"title": "x", "fireAt": iso(60), "advance": bad}
        assert_envelope(await api.client.post(BASE, json=payload), 400, "INVALID_ARGUMENT")
