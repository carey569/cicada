"""数据导出：把反馈、准则、进化日志和回顾导出为 JSON + Markdown（供 ``POST /api/v1/exports``）。"""

import json

from .ports import UnitOfWorkFactory


class ExportEvolution:
    """实现 ``data_export.dump`` 导出契约。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> list[tuple[str, bytes]]:
        """导出 ``evolution/*.json`` 和 ``evolution/reflections.md``。"""
        async with self._uow() as uow:
            feedback = await uow.feedback.list_all()
            guidelines = await uow.guidelines.list_by_status(None)
            evolutions = await uow.evolutions.list_all()
            reflections = await uow.reflections.list_all()

        fb_data = [
            {
                "id": str(f.id or ""),
                "targetType": f.target_type.value,
                "targetId": f.target_id,
                "kind": f.kind.value,
                "value": f.value,
                "comment": f.comment,
                "signal": f.signal.value,
                "detectedBy": f.detected_by.value,
                "createdAt": f.created_at.isoformat() if f.created_at else None,
            }
            for f in feedback
        ]
        g_data = [
            {
                "id": str(g.id or ""),
                "scope": g.scope.value,
                "content": g.content,
                "source": g.source.value,
                "status": g.status.value,
                "createdAt": g.created_at.isoformat() if g.created_at else None,
                "activatedAt": g.activated_at.isoformat() if g.activated_at else None,
            }
            for g in guidelines
        ]
        ev_data = [
            {
                "id": str(e.id or ""),
                "mechanism": e.mechanism.value,
                "action": e.action,
                "targetType": e.target_type,
                "targetId": e.target_id,
                "status": e.status.value,
                "importance": e.importance.value,
                "reason": e.reason,
                "before": e.before,
                "after": e.after,
                "createdAt": e.created_at.isoformat() if e.created_at else None,
            }
            for e in evolutions
        ]
        ref_md = "\n\n---\n\n".join(
            f"## {r.period_start.isoformat()}（{r.period.value}）\n\n{r.content_md}"
            for r in reflections
        )
        return [
            (
                "evolution/feedback.json",
                json.dumps(fb_data, ensure_ascii=False, indent=2).encode(),
            ),
            (
                "evolution/guidelines.json",
                json.dumps(g_data, ensure_ascii=False, indent=2).encode(),
            ),
            (
                "evolution/evolutions.json",
                json.dumps(ev_data, ensure_ascii=False, indent=2).encode(),
            ),
            (
                "evolution/reflections.md",
                (f"# 回顾\n\n{ref_md}\n" if ref_md else "# 回顾\n\n（暂无）\n").encode(),
            ),
        ]
