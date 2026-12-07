"""命令行扩展：``cicada reindex [--batch-size N] [--tokens]``（导出名 ``cli.reindex``）。"""

from cicada.platform.modules import CommandReport
from cicada.records.app.reindex import StartReindex
from cicada.records.domain.errors import InvalidRecordError


class RecordsReindexer:
    """实现 ``cicada.platform.modules.Reindexer``：入队第一批 ``records.reindex``，由 worker 分批执行。"""

    def __init__(self, start: StartReindex) -> None:
        self._start = start

    async def __call__(self, *, batch_size: int, tokens_only: bool) -> CommandReport:
        """入队重建索引任务。"""
        try:
            batch = await self._start(tokens_only=tokens_only, batch_size=batch_size)
        except InvalidRecordError as err:
            return CommandReport(ok=False, lines=[str(err)])
        what = (
            "分词索引（search_tsv）"
            if batch.mode == "tokens"
            else "向量（换嵌入模型或补算失败的向量）"
        )
        return CommandReport(
            ok=True,
            lines=[
                f"已入队 records.reindex：重建{what}，每批 {batch.batch_size} 块。",
                "worker 会分批处理，进度见 worker 日志。",
            ],
        )
