"""用例：新建文字或链接记录（``POST /records``、对话里的「记一下」）。"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.errors import IdempotencyConflictError, InvalidRecordError, TextTooLongError
from ..domain.model import Record, RecordKind, RecordOrigin, normalize_tags
from .config import RecordsConfig
from .errors import DuplicateIdempotencyKeyError
from .ports import (
    PROCESS_JOB,
    SUBJECT_TYPE,
    Clock,
    ReminderLookup,
    UnitOfWork,
    UnitOfWorkFactory,
    process_dedupe_key,
)
from .views import CaptureResult, to_record_view, to_record_views

logger = logging.getLogger(__name__)

OFFLINE_THRESHOLD = timedelta(minutes=1)


@dataclass(frozen=True)
class CaptureTextCommand:
    """新建文字记录。

    Attributes:
        text: 用户输入的文字（纯链接自动判为链接记录）。
        captured_at: 用户记下的时间（离线补传时由前端带上）；为空用当前时间。
        idempotency_key: 幂等键；同键同内容返回已有记录，同键不同内容报冲突。
        origin: 来源。
        tags: 调用方指定的标签（对话里「记一下，标签是…」），视为用户标签，加工时不覆盖。
    """

    text: str
    captured_at: datetime | None = None
    idempotency_key: str | None = None
    origin: RecordOrigin = RecordOrigin.CAPTURE
    tags: Sequence[str] | None = None


def effective_captured_at(
    captured_at: datetime | None, now: datetime, tolerance: timedelta
) -> datetime:
    """记下时间：为空用现在；比现在晚超过容差（客户端时钟错误）也用现在。

    Raises:
        InvalidRecordError: 没带时区。
    """
    if captured_at is None:
        return now
    if captured_at.utcoffset() is None:
        raise InvalidRecordError("capturedAt 必须带时区")
    return now if captured_at > now + tolerance else captured_at


async def add_record_and_enqueue(
    uow: UnitOfWork,
    record: Record,
    *,
    now: datetime,
    config: RecordsConfig,
    priority: int = 0,
    run_after: datetime | None = None,
) -> Record:
    """在调用方的事务里写记录、入队加工任务、写 ``records.record.created`` 事件（不提交）。

    Args:
        uow: 调用方的事务。
        record: 新记录。
        now: 当前时间。
        config: records 配置。
        priority: 加工任务的优先级（大的先做）；手动记录用默认的 0，相册同步来的照片更低。
        run_after: 加工任务最早的开始时间；None 表示马上。
    """
    added = await uow.records.add(record)
    assert added.id is not None  # noqa: S101  仓储插入后一定有 ID
    await uow.jobs.enqueue(
        PROCESS_JOB,
        {"record_id": str(added.id)},
        run_after=run_after,
        dedupe_key=process_dedupe_key(added.id),
        priority=priority,
        max_attempts=config.process_max_attempts,
    )
    await uow.events.append(
        "records.record.created",
        SUBJECT_TYPE,
        str(added.id),
        {
            "kind": added.kind.value,
            "origin": added.origin.value,
            "hasFile": added.file_id is not None,
            "offline": added.origin is not RecordOrigin.PHOTO_SYNC
            and now - added.captured_at > OFFLINE_THRESHOLD,
        },
    )
    return added


class CaptureText:
    """写记录、入队 ``records.process``、写事件，同一个事务。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        reminders: ReminderLookup,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._reminders = reminders
        self._config = config

    def _same_content(self, existing: Record, cmd: CaptureTextCommand) -> bool:
        return existing.kind in (RecordKind.TEXT, RecordKind.LINK) and (
            existing.raw_text == cmd.text
        )

    async def _replay(self, key: str, cmd: CaptureTextCommand) -> CaptureResult | None:
        async with self._uow() as uow:
            existing = await uow.records.find_by_idempotency_key(key)
        if existing is None:
            return None
        if not self._same_content(existing, cmd):
            raise IdempotencyConflictError
        [view] = await to_record_views(self._reminders, [existing])
        return CaptureResult(view, replayed=True)

    async def __call__(self, cmd: CaptureTextCommand) -> CaptureResult:
        """执行。

        Raises:
            InvalidRecordError: 文字为空、时间没带时区、标签太多。
            TextTooLongError: 文字超过上限。
            IdempotencyConflictError: 同一个幂等键对应了不同内容。
        """
        if not cmd.text.strip():
            raise InvalidRecordError("内容不能为空")
        if len(cmd.text) > self._config.max_text_chars:
            raise TextTooLongError(self._config.max_text_chars)
        if cmd.idempotency_key is not None:
            replay = await self._replay(cmd.idempotency_key, cmd)
            if replay is not None:
                return replay
        now = self._clock.now()
        record = Record.capture_text(
            cmd.text,
            captured_at=effective_captured_at(
                cmd.captured_at, now, self._config.future_capture_tolerance
            ),
            origin=cmd.origin,
            idempotency_key=cmd.idempotency_key,
            tags=normalize_tags(cmd.tags) if cmd.tags else None,
        )
        try:
            async with self._uow() as uow:
                added = await add_record_and_enqueue(uow, record, now=now, config=self._config)
                await uow.commit()
        except DuplicateIdempotencyKeyError:
            # 并发的同键请求先提交了：按重放处理
            assert cmd.idempotency_key is not None  # noqa: S101  只有带键时才会冲突
            replay = await self._replay(cmd.idempotency_key, cmd)
            if replay is None:  # pragma: no cover  冲突后一定能读到
                raise
            return replay
        logger.info("新建记录 %s（%s）", added.id, added.kind.value)
        return CaptureResult(to_record_view(added))
