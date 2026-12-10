"""发出去的内容（目前是联网搜索词）里的个人信息：号码类用规则识别。

规则只认格式明确的号码：手机号、身份证号（校验码）、银行卡号（Luhn）、邮箱、车牌号。人名加病情、
家庭住址这类没有固定格式的，由 ``PrivacyJudge``（快速模型）判断。
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class SensitiveItem:
    """一处个人信息。

    Attributes:
        text: 原文里的片段（原样出现）。
        kind: 类别，给人看的，如「手机号」「姓名+病情」。
    """

    text: str
    kind: str


_ID_CARD = re.compile(
    r"(?<![0-9Xx])[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]"
    r"(?![0-9Xx])"
)
_BANK_CARD = re.compile(r"(?<![\d-])\d{4}(?:[ -]?\d{4}){2,3}(?:[ -]?\d{1,3})?(?![\d-])")
_PHONE = re.compile(r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PLATE = re.compile(
    r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼][A-HJ-NP-Z]"
    r"[·\s]?[A-HJ-NP-Z0-9]{5,6}(?![A-Za-z0-9])"
)
_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = "10X98765432"
_CARD_DIGITS = range(16, 20)


def _id_card_valid(value: str) -> bool:
    total = sum(int(d) * w for d, w in zip(value[:17], _ID_WEIGHTS, strict=True))
    return _ID_CHECK[total % 11] == value[17].upper()


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _digits(text: str) -> str:
    return "".join(c for c in text if c.isdigit())


def find_personal_numbers(text: str) -> list[SensitiveItem]:
    """找出号码类的个人信息（按出现顺序，同一片段只算一次，互相重叠的取先认出的）。"""
    taken: list[range] = []
    found: list[tuple[int, SensitiveItem]] = []

    def add(match: re.Match[str], kind: str) -> None:
        span = range(match.start(), match.end())
        if any(span.start < t.stop and t.start < span.stop for t in taken):
            return
        taken.append(span)
        found.append((match.start(), SensitiveItem(match.group(0), kind)))

    for match in _ID_CARD.finditer(text):
        if _id_card_valid(match.group(0)):
            add(match, "身份证号")
    for match in _BANK_CARD.finditer(text):
        digits = _digits(match.group(0))
        if len(digits) in _CARD_DIGITS and _luhn_valid(digits):
            add(match, "银行卡号")
    for match in _PHONE.finditer(text):
        add(match, "手机号")
    for match in _EMAIL.finditer(text):
        add(match, "邮箱")
    for match in _PLATE.finditer(text):
        add(match, "车牌号")
    return _unique(item for _, item in sorted(found, key=lambda pair: pair[0]))


def _unique(items: Iterable[SensitiveItem]) -> list[SensitiveItem]:
    seen: set[str] = set()
    result: list[SensitiveItem] = []
    for item in items:
        if item.text not in seen:
            seen.add(item.text)
            result.append(item)
    return result


def merge_items(*groups: Iterable[SensitiveItem]) -> list[SensitiveItem]:
    """合并几组识别结果，同一片段只留第一次出现的。"""
    return _unique(item for group in groups for item in group)
