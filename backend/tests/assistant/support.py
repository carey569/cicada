"""assistant 的数据库 / 接口测试共用：按 records 导出契约写的假 records 模块、装配好的应用、SSE 解析。

假 records 模块按 ``records-exports`` 契约导出 ``agent.search``、``agent.read``、``agent.capture_text``、
``data_export.dump``，结果是与 ``cicada.records.app.agent_views`` 同形的 frozen dataclass；
不依赖 records 的实现。
"""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from cicada.assistant.app.ports import ModelEvent, ModelRequest
from cicada.assistant.module import AssistantParts, AssistantSettings
from cicada.assistant.module import make_builder as assistant_builder
from cicada.notifications.module import NotificationsSettings
from cicada.notifications.module import make_builder as notifications_builder
from cicada.platform.config import Settings
from cicada.platform.llm.fake import FakeChatProvider
from cicada.platform.llm.testing import fake_chat
from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder
from cicada.reminders.module import make_builder as reminders_builder
from tests.assistant.fakes import FakeTitles
from tests.conftest import ClientFactory
from tests.fakes import FakeClock
from tests.notifications.fakes import FakePushSender, FakeSleep, public_resolver

NOW = datetime(2026, 12, 7, 13, 5, tzinfo=UTC)
"""北京时间 2026-12-07 21:05（星期一）。"""
BASE = "/api/v1/conversations"


# ---------------------------------------------------------------------------
# 假 records 模块（按导出契约）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordReminderView:
    reminder_id: int
    title: str
    status: str | None
    fire_at: datetime
    next_fire_at: datetime | None
    rrule: str | None
    auto: bool


@dataclass(frozen=True)
class RecordHitView:
    record_id: int
    kind: str
    title: str | None
    snippet: str
    created_at: datetime
    score: float
    reminders: tuple[RecordReminderView, ...] = ()


@dataclass(frozen=True)
class RecordContentView:
    record_id: int
    kind: str
    title: str | None
    text: str
    offset: int
    next_offset: int | None
    total_chars: int
    created_at: datetime
    source_url: str | None
    reminders: tuple[RecordReminderView, ...] = ()


@dataclass(frozen=True)
class RecordRefView:
    record_id: int
    kind: str
    title: str | None


class RecordNotFoundError(LookupError):
    """与 ``cicada.records.domain.errors.RecordNotFoundError`` 同名。"""


@dataclass
class FakeRecordStore:
    """假 records 模块的数据。"""

    records: dict[int, RecordContentView] = field(default_factory=dict)
    captured: list[tuple[str, list[str] | None, str]] = field(default_factory=list)
    updated: list[tuple[int, str | None, str | None, list[str] | None]] = field(
        default_factory=list
    )

    def add(
        self,
        record_id: int,
        title: str | None,
        text: str,
        kind: str = "text",
        *,
        reminders: Sequence[RecordReminderView] = (),
    ) -> None:
        self.records[record_id] = RecordContentView(
            record_id, kind, title, text, 0, None, len(text), NOW, None, tuple(reminders)
        )

    async def search(
        self,
        query: str,
        *,
        kinds: Sequence[str] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 8,
    ) -> list[RecordHitView]:
        hits = [
            RecordHitView(
                r.record_id, r.kind, r.title, r.text[:300], r.created_at, 0.9, r.reminders
            )
            for r in self.records.values()
            if any(word in r.text or word in (r.title or "") for word in query.split())
            and (not kinds or r.kind in kinds)
        ]
        return hits[:limit]

    async def read(
        self, record_id: int, *, offset: int = 0, max_chars: int = 4000
    ) -> RecordContentView:
        record = self.records.get(record_id)
        if record is None:
            raise RecordNotFoundError(record_id)
        text = record.text[offset : offset + max_chars]
        end = offset + len(text)
        return RecordContentView(
            record.record_id,
            record.kind,
            record.title,
            text,
            offset,
            end if end < record.total_chars else None,
            record.total_chars,
            record.created_at,
            record.source_url,
            record.reminders,
        )

    async def capture_text(
        self, text: str, *, tags: Sequence[str] | None = None, origin: str = "chat"
    ) -> RecordRefView:
        record_id = 500 + len(self.captured)
        self.captured.append((text, list(tags) if tags else None, origin))
        self.add(record_id, None, text)
        return RecordRefView(record_id, "text", None)

    async def update_record(
        self,
        record_id: int,
        *,
        append_note: str | None = None,
        title: str | None = None,
        tags: Sequence[str] | None = None,
    ) -> RecordRefView:
        record = self.records.get(record_id)
        if record is None:
            raise RecordNotFoundError(record_id)
        text = record.text
        if append_note:
            text = f"{text}\n\n{append_note}" if text else append_note
        updated = replace(
            record,
            text=text,
            title=title if title is not None else record.title,
            total_chars=len(text),
        )
        self.records[record_id] = updated
        self.updated.append(
            (record_id, append_note, title, list(tags) if tags is not None else None)
        )
        return RecordRefView(record_id, updated.kind, updated.title)

    async def dump(self) -> list[tuple[str, bytes]]:
        return [("records/records.json", b"[]")]

    def builder(self) -> ModuleBuilder:
        def build(ctx: BuildContext) -> DomainModule:
            return DomainModule(
                name="records",
                exports={
                    "agent.search": self.search,
                    "agent.read": self.read,
                    "agent.capture_text": self.capture_text,
                    "agent.update_record": self.update_record,
                    "data_export.dump": self.dump,
                },
            )

        return build


# ---------------------------------------------------------------------------
# 应用
# ---------------------------------------------------------------------------


class GatedChatModel:
    """包一层真正的 ``ChatModel``：每次请求先等 ``gate``（测「停止」时让轮次停在进行中）。"""

    def __init__(self) -> None:
        self.inner: Any = None
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelEvent]:
        self.entered.set()
        await self.gate.wait()
        async for event in self.inner.stream(request):
            yield event


@dataclass
class Env:
    """装好 notifications + reminders + 假 records + assistant 的应用。"""

    client: httpx.AsyncClient
    parts: AssistantParts
    clock: FakeClock
    records: FakeRecordStore
    titles: FakeTitles

    @property
    def fake(self) -> FakeChatProvider:
        """``agent`` 和 ``fast`` 角色背后共用的 fake provider（可以注入脚本）。"""
        return fake_chat(self.parts.router)

    async def create_conversation(self) -> str:
        response = await self.client.post(BASE, json={})
        assert response.status_code == 201, response.text
        return str(response.json()["data"]["id"])

    async def send(
        self, conversation_id: str, text: str, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        return await self.client.post(
            f"{BASE}/{conversation_id}/messages", json={"text": text}, headers=headers or {}
        )

    async def ask(self, conversation_id: str, text: str) -> list[tuple[str, dict[str, Any]]]:
        response = await self.send(conversation_id, text)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(response.text)
        await self.parts.supervisor.drain()
        return events


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    """``event: x\\ndata: {...}\\n\\n`` → [(事件名, data)]（忽略注释行）。"""
    events: list[tuple[str, dict[str, Any]]] = []
    for block in body.split("\n\n"):
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        if name is not None and data is not None:
            events.append((name, data))
    return events


def app_builders(
    clock: FakeClock,
    records: FakeRecordStore,
    captured: list[AssistantParts],
    *,
    titles: FakeTitles | None = None,
    chat_model: Any = None,
    settings: AssistantSettings | None = None,
    web_search: Any = None,
    privacy_judge: Any = None,
) -> list[ModuleBuilder]:
    """notifications → reminders → 假 records → assistant。"""
    return [
        notifications_builder(
            settings=NotificationsSettings(_env_file=None, vapid_subject="mailto:me@example.com"),  # type: ignore[call-arg]
            sender=FakePushSender(),
            resolver=public_resolver(),
            sleep=FakeSleep(),
        ),
        reminders_builder(clock=clock),
        records.builder(),
        assistant_builder(
            clock=clock,
            titles=titles,
            chat_model=chat_model,
            settings=settings or AssistantSettings(_env_file=None),  # type: ignore[call-arg]
            web_search=web_search,
            privacy_judge=privacy_judge,
            on_build=captured.append,
        ),
    ]


@asynccontextmanager
async def make_env(
    client_factory: ClientFactory,
    *,
    titles: FakeTitles | None = None,
    chat_model: Any = None,
    settings: AssistantSettings | None = None,
    settings_override: Settings | None = None,
    real_titles: bool = False,
    extra_builders: Sequence[ModuleBuilder] = (),
    web_search: Any = None,
    privacy_judge: Any = None,
) -> AsyncIterator[Env]:
    """创建应用，返回 ``Env``（``real_titles`` 时用 ``fast`` 角色真的生成标题）。"""
    clock = FakeClock(NOW)
    records = FakeRecordStore()
    captured: list[AssistantParts] = []
    titles = titles or FakeTitles()
    builders = [
        *extra_builders,
        *app_builders(
            clock,
            records,
            captured,
            titles=None if real_titles else titles,
            chat_model=chat_model,
            settings=settings,
            web_search=web_search,
            privacy_judge=privacy_judge,
        ),
    ]
    async with client_factory(builders, settings_override=settings_override) as client:
        parts = captured[-1]
        if isinstance(chat_model, GatedChatModel):
            from cicada.assistant.adapters.llm.chat_model import RouterChatModel

            chat_model.inner = RouterChatModel(parts.router)
        yield Env(client=client, parts=parts, clock=clock, records=records, titles=titles)
