"""用例：改标题、标签，或追加补充内容（``PATCH /records/{id}``；架构规范里叫 ``UpdateRecordTags``）。

只能改派生字段和补充内容；原文、类型、URL、文件的修改在接口层就被拒绝
（``RECORD_CONTENT_IMMUTABLE``）。补充内容存进 ``meta.supplement``，原文不变；改完重算第 0 块的
标题标签分词；追加了补充内容时把记录放回队列，只重新建立检索索引（不重新抓网页、不重新识别提醒）。
"""

from collections.abc import Sequence
from dataclasses import dataclass

from ..domain.errors import InvalidRecordError
from ..domain.model import RecordId
from .config import RecordsConfig
from .ports import (
    PROCESS_JOB,
    SUBJECT_TYPE,
    Clock,
    ReminderLookup,
    Tokenizer,
    UnitOfWorkFactory,
    process_dedupe_key,
)
from .views import RecordView, to_record_views


@dataclass(frozen=True)
class UpdateRecordCommand:
    """要改的字段；为 None 的不改。"""

    record_id: RecordId
    title: str | None = None
    tags: Sequence[str] | None = None
    append_note: str | None = None
    """追加到附言的补充内容（原文不变）。"""


class UpdateRecordTags:
    """改标题、标签、补充内容，写事件 ``records.record.updated``（标签前后对比是以后调优的信号）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        tokenizer: Tokenizer,
        reminders: ReminderLookup,
        clock: Clock,
        config: RecordsConfig,
    ) -> None:
        self._uow = uow
        self._tokenizer = tokenizer
        self._reminders = reminders
        self._clock = clock
        self._config = config

    async def __call__(self, cmd: UpdateRecordCommand) -> RecordView:
        """执行。

        Raises:
            RecordNotFoundError: 不存在或已删除。
            InvalidRecordError: 没有要改的字段、标题为空或超长、标签太多。
        """
        if cmd.title is None and cmd.tags is None and cmd.append_note is None:
            raise InvalidRecordError("没有要修改的字段")
        async with self._uow() as uow:
            record = await uow.records.get(cmd.record_id, for_update=True)
            tags_before = list(record.tags)
            changed = record.edit(title=cmd.title, tags=cmd.tags)
            if cmd.append_note is not None:
                record.append_supplement(cmd.append_note)
                changed.append("note")
                record.request_reindex()
            labels = record.search_labels()
            if record.tags:
                await self._tokenizer.add_words(record.tags)
            label_tokens = await self._tokenizer.for_index(labels) if labels else []
            await uow.records.save(record)
            await uow.records.update_head_chunk_labels(cmd.record_id, label_tokens)
            if cmd.append_note is not None:
                await uow.jobs.enqueue(
                    PROCESS_JOB,
                    {"record_id": str(cmd.record_id)},
                    dedupe_key=process_dedupe_key(cmd.record_id),
                    max_attempts=self._config.process_max_attempts,
                )
            await uow.events.append(
                "records.record.updated",
                SUBJECT_TYPE,
                str(cmd.record_id),
                {"fields": changed, "tagsBefore": tags_before, "tagsAfter": list(record.tags)},
            )
            await uow.commit()
        [view] = await to_record_views(self._reminders, [record])
        return view
