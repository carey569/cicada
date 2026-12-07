"""``Tokenizer`` 的实现：jieba 分词（详细设计 §8.2）。

- 索引：搜索引擎模式（``cut_for_search``，额外切出长词里的短词，提高召回）；查询：精确模式（``cut``）。
- 两边同样的后处理：NFKC → 英文转小写 → 丢掉纯空白和纯标点的词 → 丢掉停用词。
- 自定义词典（可选）启动时加载；标签词表全部 ``add_word``，标签能作为整词命中。
- jieba 是同步 CPU 计算：初始化和分词都在专用的线程池里执行，不阻塞事件循环。
"""

import asyncio
import logging
import threading
import unicodedata
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jieba  # type: ignore[import-untyped]  # 库没有提供类型信息

from .stopwords import STOPWORDS

logger = logging.getLogger(__name__)

TAG_WORD_FREQ = 100_000
"""标签加进词典时的词频：足够大，保证作为整词切出来。"""


def _is_meaningful(token: str) -> bool:
    return any(unicodedata.category(ch)[0] in "LN" for ch in token)


def postprocess(tokens: Sequence[str]) -> list[str]:
    """NFKC、小写、去掉空白 / 标点 / 停用词。"""
    result: list[str] = []
    for raw in tokens:
        token = unicodedata.normalize("NFKC", raw).strip().lower()
        if not token or not _is_meaningful(token) or token in STOPWORDS:
            continue
        result.append(token)
    return result


class JiebaTokenizer:
    """用 jieba 的默认分词器（进程内全局）；词典修改加锁。"""

    def __init__(self, *, user_dict: Path | None = None, workers: int = 2) -> None:
        self._user_dict = user_dict
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="jieba")
        self._lock = threading.Lock()
        self._initialized = False
        self._known: set[str] = set()

    def _initialize(self) -> None:
        with self._lock:
            if self._initialized:
                return
            jieba.setLogLevel(logging.WARNING)
            jieba.initialize()
            if self._user_dict is not None and self._user_dict.is_file():
                jieba.load_userdict(str(self._user_dict))
                logger.info("已加载 jieba 自定义词典 %s", self._user_dict)
            self._initialized = True

    def _add(self, words: Sequence[str]) -> None:
        self._initialize()
        with self._lock:
            for word in words:
                cleaned = word.strip()
                if cleaned and cleaned not in self._known:
                    jieba.add_word(cleaned, freq=TAG_WORD_FREQ)
                    self._known.add(cleaned)

    def _cut_index(self, text: str) -> list[str]:
        self._initialize()
        return postprocess(list(jieba.cut_for_search(text)))

    def _cut_query(self, text: str) -> list[str]:
        self._initialize()
        return postprocess(list(jieba.cut(text)))

    async def _run[T](self, fn: Callable[[str], T], text: str) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, fn, text)

    async def warm_up(self, words: Sequence[str] = ()) -> None:
        """启动时在线程里初始化词典（约 1 秒），并加入已有的标签。"""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._pool, self._add, list(words))

    async def for_index(self, text: str) -> list[str]:
        """索引分词。"""
        if not text.strip():
            return []
        return await self._run(self._cut_index, text)

    async def for_query(self, text: str) -> list[str]:
        """查询分词。"""
        if not text.strip():
            return []
        return await self._run(self._cut_query, text)

    async def add_words(self, words: Sequence[str]) -> None:
        """把新标签加进词典。"""
        new = [w for w in words if w.strip() and w.strip() not in self._known]
        if not new:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._pool, self._add, new)

    def close(self) -> None:
        """关闭线程池。"""
        self._pool.shutdown(wait=False, cancel_futures=True)
