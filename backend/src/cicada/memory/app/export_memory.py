"""数据导出：把全部记忆和画像历史版本导出为 Markdown + JSON（供 ``POST /api/v1/exports``）。"""

import json

from .ports import UnitOfWorkFactory


class ExportMemory:
    """实现 ``data_export.dump`` 导出契约。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> list[tuple[str, bytes]]:
        """导出 ``memory/memories.json``、``memory/profile.md`` 和 ``memory/profile_versions.json``。"""
        async with self._uow() as uow:
            memories = await uow.memories.list_all()
            versions = await uow.profiles.list_all()

        mem_payload = [
            {
                "id": str(m.id),
                "kind": m.kind.value,
                "section": m.section,
                "subject": m.subject,
                "content": m.content,
                "confidence": m.confidence,
                "importance": m.importance,
                "status": m.status.value,
                "pinned": m.pinned,
                "sensitive": m.sensitive,
                "sourceRefs": [
                    {"type": r.type, "id": r.id, "quote": r.quote} for r in m.source_refs
                ],
                "validFrom": m.valid_from.isoformat() if m.valid_from else None,
                "validTo": m.valid_to.isoformat() if m.valid_to else None,
                "supersededBy": str(m.superseded_by) if m.superseded_by is not None else None,
                "accessCount": m.access_count,
                "createdBy": m.created_by.value,
                "createdAt": m.created_at.isoformat() if m.created_at else None,
            }
            for m in memories
        ]
        ver_payload = [
            {
                "id": str(v.id),
                "version": v.version,
                "createdBy": v.created_by.value,
                "reason": v.reason,
                "basedOnVersion": v.based_on_version,
                "createdAt": v.created_at.isoformat(),
                "contentMd": v.content_md,
                "diffMd": v.diff_md,
                "sections": [
                    {
                        "key": s.key,
                        "title": s.title,
                        "body": s.body,
                        "locked": s.locked,
                        "memoryIds": [str(mid) for mid in s.memory_ids],
                    }
                    for s in v.sections
                ],
            }
            for v in versions
        ]
        latest_md = versions[-1].content_md if versions else "（暂无画像）"
        files: list[tuple[str, bytes]] = [
            (
                "memory/memories.json",
                json.dumps(mem_payload, ensure_ascii=False, indent=2).encode(),
            ),
            ("memory/profile.md", f"# 用户画像\n\n{latest_md}\n".encode()),
            (
                "memory/profile_versions.json",
                json.dumps(ver_payload, ensure_ascii=False, indent=2).encode(),
            ),
        ]
        return files
