"""用例：用户改标题和 / 或标签（``PATCH /records/{id}``；架构规范里叫 ``UpdateRecordTags``）。

只能改派生字段；原文、类型、URL、文件的修改在接口层就被拒绝（``RECORD_CONTENT_IMMUTABLE``）。
改完重算第 0 块的标题标签分词，不重算向量。
"""

from collections.abc import Sequence
from dataclasses import dataclass

from ..domain.errors import InvalidRecordError
from ..domain.model import RecordId
from .ports import SUBJECT_TYPE, Clock, ReminderLookup, Tokenizer, UnitOfWorkFactory
from .views import RecordView, to_record_views


@dataclass(frozen=True)
class UpdateRecordCommand:
    """要改的字段；为 None 的不改。"""

    record_id: RecordId
    title: str | None = None
    tags: Sequence[str] | None = None


class UpdateRecordTags:
    """改标题、标签，写事件 ``records.record.updated``（标签前后对比是以后调优的信号）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        tokenizer: Tokenizer,
        reminders: ReminderLookup,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._tokenizer = tokenizer
        self._reminders = reminders
        self._clock = clock

    async def __call__(self, cmd: UpdateRecordCommand) -> RecordView:
        """执行。

        Raises:
            RecordNotFoundError: 不存在或已删除。
            InvalidRecordError: 没有要改的字段、标题为空或超长、标签太多。
        """
        if cmd.title is None and cmd.tags is None:
            raise InvalidRecordError("没有要修改的字段")
        async with self._uow() as uow:
            record = await uow.records.get(cmd.record_id, for_update=True)
            tags_before = list(record.tags)
            changed = record.edit(title=cmd.title, tags=cmd.tags)
            labels = " ".join(p for p in (record.title, *record.tags, record.summary) if p)
            if record.tags:
                await self._tokenizer.add_words(record.tags)
            label_tokens = await self._tokenizer.for_index(labels) if labels else []
            await uow.records.save(record)
            await uow.records.update_head_chunk_labels(cmd.record_id, label_tokens)
            await uow.events.append(
                "records.record.updated",
                SUBJECT_TYPE,
                str(cmd.record_id),
                {"fields": changed, "tagsBefore": tags_before, "tagsAfter": list(record.tags)},
            )
            await uow.commit()
        [view] = await to_record_views(self._reminders, [record])
        return view
