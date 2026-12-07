"""历史截断（详细设计 §3.4）：只在一轮开始时判断，超预算时把起点一次前移一大段。"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .model import TurnId

CHARS_TO_TOKENS = 0.75
"""估算 token 数：``ceil(字符数 × 0.75)``（思考内容也计入）。"""


def estimate_tokens(chars: int) -> int:
    """按字符数估算 token 数。"""
    return math.ceil(chars * CHARS_TO_TOKENS)


@dataclass(frozen=True)
class TurnSize:
    """一个已完成轮次的消息总字符数。"""

    turn_id: TurnId
    chars: int


def plan_truncation(
    *,
    last_input_tokens: int,
    budget_tokens: int,
    turns: Sequence[TurnSize],
    new_turn_id: TurnId,
) -> TurnId | None:
    """判断要不要截断；要截断时返回新的起点轮次 ID，否则返回 None。

    Args:
        last_input_tokens: 上一个完成的轮次最后一次请求的实际输入 token 数。
        budget_tokens: 预算（``CICADA_AGENT_HISTORY_BUDGET_TOKENS``）。
        turns: 当前起点之后、已完成的轮次（按 ID 从旧到新）。
        new_turn_id: 刚开始的这一轮；一轮都留不下时起点就是它（不带任何历史）。

    Returns:
        保留部分估算量不超过预算一半的最早一轮；None 表示不截断。
    """
    if last_input_tokens <= budget_tokens:
        return None
    keep = budget_tokens // 2
    start = new_turn_id
    total = 0
    for size in reversed(turns):
        total += estimate_tokens(size.chars)
        if total > keep:
            break
        start = size.turn_id
    return start
