"""给 assistant 用的结果类型（records 与 assistant 共同遵守的导出契约）。

只用标准库类型。assistant 的适配器可以 import 这个模块；assistant 的 app 层只依赖自己的端口。
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RecordHitView:
    """检索命中的一条记录。"""

    record_id: int
    kind: str
    """``text``、``link``、``audio``、``image``、``file``。"""
    title: str | None
    snippet: str
    """命中片段，纯文本，不超过 300 字。"""
    created_at: datetime
    """记下的时间（aware UTC）。"""
    score: float


@dataclass(frozen=True)
class RecordContentView:
    """一条记录的一段正文。"""

    record_id: int
    kind: str
    title: str | None
    text: str
    """从 ``offset`` 开始的正文片段。"""
    offset: int
    """按字符（码点）计。"""
    next_offset: int | None
    """还有下一段时给出。"""
    total_chars: int
    created_at: datetime
    source_url: str | None


@dataclass(frozen=True)
class RecordRefView:
    """新建记录的引用。"""

    record_id: int
    kind: str
    title: str | None
