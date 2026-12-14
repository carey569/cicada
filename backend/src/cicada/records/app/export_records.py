"""用例：数据导出（导出名 ``data_export.dump``）。

返回 ``(zip 内相对路径, 内容)`` 列表，由集成者实现的 ``POST /exports`` 汇总打包：

- ``records/records.json``：全部未删除记录的结构化数据（含正文）；
- ``records/<YYYY-MM>/<id>.md``：每条记录一份 Markdown（按用户时区的记下月份分目录）；
- ``files/<sha256>.<ext>``：原文件（同一文件只导出一份）。
"""

import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from ..domain.errors import RecordFileMissingError
from ..domain.model import Record, RecordKind
from .get_record import record_content
from .ports import FileStore, UnitOfWorkFactory, UserContext

logger = logging.getLogger(__name__)

EXTENSIONS: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/apng": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": "heic",
    "video/webm": "webm",
    "video/mp4": "mp4",
    "audio/mp4": "m4a",
    "audio/ogg": "ogg",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
    "text/markdown": "md",
}
KIND_LABELS: dict[RecordKind, str] = {
    RecordKind.TEXT: "文字",
    RecordKind.LINK: "链接",
    RecordKind.AUDIO: "语音",
    RecordKind.IMAGE: "图片",
    RecordKind.FILE: "文件",
}


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _file_refs(record: Record) -> list[tuple[int, str]]:
    """记录引用的文件：(文件 ID, 真实类型)。"""
    refs: list[tuple[int, str]] = []
    if record.file_id is not None:
        refs.append(
            (record.file_id, record.file.mime if record.file else "application/octet-stream")
        )
    web = record.meta.get("web")
    if isinstance(web, dict) and isinstance(web.get("fileId"), int):
        info = web.get("file")
        mime = info.get("mime") if isinstance(info, dict) else None
        refs.append((int(web["fileId"]), str(mime or "application/pdf")))
    return refs


class ExportRecords:
    """读出全部未删除的记录和原文件。"""

    def __init__(self, uow: UnitOfWorkFactory, files: FileStore, user: UserContext) -> None:
        self._uow = uow
        self._files = files
        self._user = user

    async def __call__(self) -> list[tuple[str, bytes]]:
        """执行。文件丢失的跳过并记日志，不让整个导出失败。"""
        async with self._uow() as uow:
            records = await uow.records.all_for_export()
        zone = await self._user.timezone()
        entries: list[tuple[str, bytes]] = []
        exported_files: dict[int, str] = {}
        for record in records:
            for file_id, mime in _file_refs(record):
                if file_id in exported_files:
                    continue
                try:
                    sha = await self._files.sha256(file_id)
                    data = await self._files.read(file_id)
                except RecordFileMissingError:
                    logger.warning("导出时记录 %s 的文件 %s 不存在，跳过", record.id, file_id)
                    continue
                path = f"files/{sha}.{EXTENSIONS.get(mime, 'bin')}"
                exported_files[file_id] = path
                entries.append((path, data))
        summary: list[dict[str, object]] = []
        for record in records:
            files = [exported_files[f] for f, _ in _file_refs(record) if f in exported_files]
            summary.append(self._json(record, files))
            local = record.captured_at.astimezone(zone)
            entries.append(
                (
                    f"records/{local:%Y-%m}/{record.id}.md",
                    self._markdown(record, files, zone).encode(),
                )
            )
        entries.append(
            (
                "records/records.json",
                json.dumps(summary, ensure_ascii=False, indent=2).encode(),
            )
        )
        return entries

    @staticmethod
    def _json(record: Record, files: list[str]) -> dict[str, object]:
        return {
            "id": str(record.id),
            "kind": record.kind.value,
            "origin": record.origin.value,
            "rawText": record.raw_text,
            "sourceUrl": record.source_url,
            "title": record.title,
            "summary": record.summary,
            "tags": record.tags,
            "status": record.status.value,
            "warnings": record.warnings,
            "content": record_content(record),
            "contentSource": record.content_source.value if record.content_source else None,
            "file": None
            if record.file is None
            else {"name": record.file.name, "mime": record.file.mime, "size": record.file.size},
            "files": files,
            "reminders": [
                {
                    "reminderId": str(r.reminder_id),
                    "title": r.title,
                    "fireAt": r.fire_at.isoformat(),
                }
                for r in record.reminders_created
            ],
            "capturedAt": _iso(record.captured_at),
            "createdAt": _iso(record.created_at),
            "processedAt": _iso(record.processed_at),
        }

    @staticmethod
    def _markdown(record: Record, files: list[str], zone: ZoneInfo) -> str:
        title = record.title or record.fallback_title()
        lines = [
            f"# {title}",
            "",
            f"- 编号：{record.id}",
            f"- 类型：{KIND_LABELS[record.kind]}",
            f"- 记下时间：{record.captured_at.astimezone(zone):%Y-%m-%d %H:%M}",
        ]
        if record.tags:
            lines.append("- 标签：" + " ".join(f"#{t}" for t in record.tags))
        if record.source_url:
            lines.append(f"- 链接：<{record.source_url}>")
        lines += [f"- 原文件：[{path.rsplit('/', 1)[-1]}](../../{path})" for path in files]
        if record.summary:
            lines += ["", "## 摘要", "", record.summary]
        if record.raw_text.strip():
            lines += ["", "## 原文", "", record.raw_text.strip()]
        content = record_content(record).strip()
        if content and record.kind is not RecordKind.TEXT:
            lines += ["", "## 正文", "", content]
        return "\n".join(lines) + "\n"
