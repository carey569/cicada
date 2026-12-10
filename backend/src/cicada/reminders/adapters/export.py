"""数据导出：把全部提醒导出成 JSON 和便于阅读的 Markdown（``data_export.dump``）。"""

import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.reminders.adapters.db.models import ReminderRow

STATUS_LABELS = {
    "active": "进行中",
    "fired": "已提醒",
    "done": "已完成",
    "cancelled": "已取消",
    "missed": "已错过",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class RemindersDump:
    """``data_export.dump``：返回 ``reminders/reminders.json`` 和 ``reminders/reminders.md``。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __call__(self) -> list[tuple[str, bytes]]:
        """读出全部提醒（含已完成、已取消）。"""
        async with self._session_factory() as session:
            rows = (await session.scalars(select(ReminderRow).order_by(ReminderRow.id))).all()
        items = [
            {
                "id": str(row.id),
                "title": row.title,
                "note": row.note,
                "status": row.status,
                "timezone": row.timezone,
                "rrule": row.rrule,
                "advanceMinutes": list(row.advance_minutes or ()),
                "anchorAt": _iso(row.anchor_at),
                "nextFireAt": _iso(row.next_fire_at),
                "source": row.source,
                "sourceRecordId": str(row.source_record_id) if row.source_record_id else None,
                "fireCount": row.fire_count,
                "completedAt": _iso(row.completed_at),
                "cancelledAt": _iso(row.cancelled_at),
                "createdAt": _iso(row.created_at),
            }
            for row in rows
        ]
        lines = ["# 提醒", ""]
        for item in items:
            status = STATUS_LABELS.get(str(item["status"]), str(item["status"]))
            when = item["nextFireAt"] or item["anchorAt"]
            repeat = f"，重复：{item['rrule']}" if item["rrule"] else ""
            lines.append(f"- [{status}] {item['title']}（{when}{repeat}）")
            if item["note"]:
                lines.append(f"  - 备注：{item['note']}")
        return [
            (
                "reminders/reminders.json",
                json.dumps(items, ensure_ascii=False, indent=2).encode(),
            ),
            ("reminders/reminders.md", ("\n".join(lines) + "\n").encode()),
        ]
