"""``Embedder`` 的实现：``embedding`` 角色（文档原样发送，查询由模型层加查询说明）。"""

from collections.abc import Sequence

from cicada.platform.llm import CallContext, LLMError, ModelRouter
from cicada.records.app.errors import TransientProcessingError


class RouterEmbedder:
    """任何嵌入失败都按临时错误：加工时降级为 ``embedding_failed``，检索时降级为只走关键词。"""

    def __init__(self, router: ModelRouter) -> None:
        self._model = router.embedding()

    @property
    def model_id(self) -> str:
        """``<provider>/<model>@<维度>``，写进 ``chunks.embed_model``。"""
        return self._model.info.embed_model_id

    async def embed_documents(
        self, texts: Sequence[str], *, record_id: int | None = None
    ) -> list[list[float]]:
        """嵌入文档。"""
        context = CallContext(
            purpose="records.embed",
            subject_type="record" if record_id is not None else None,
            subject_id=str(record_id) if record_id is not None else None,
        )
        try:
            return await self._model.embed_documents(list(texts), context)
        except LLMError as err:
            raise TransientProcessingError(f"向量化失败：{err.message}") from err

    async def embed_query(self, text: str) -> list[float]:
        """嵌入查询。"""
        try:
            return await self._model.embed_query(text, CallContext(purpose="records.search"))
        except LLMError as err:
            raise TransientProcessingError(f"查询向量化失败：{err.message}") from err
