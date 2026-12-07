"""链接识别：文字里恰好一个 URL 时作为链接记录（详细设计 §6.2）。"""

import re
from dataclasses import dataclass

URL_RE = re.compile(r"https?://[^\s<>\"'，。！？；、）)】」]+", re.IGNORECASE)
TRAILING = ".,;:!?)]}>'\""


def find_urls(text: str) -> list[str]:
    """找出文字里的全部 http(s) URL（去掉末尾的英文标点）。"""
    return [m.group(0).rstrip(TRAILING) for m in URL_RE.finditer(text)]


@dataclass(frozen=True)
class LinkMatch:
    """一段文字里唯一的链接，以及去掉链接后的附言。"""

    url: str
    note: str


def single_link(text: str) -> LinkMatch | None:
    """恰好一个 URL 时返回它和附言；没有或有多个时返回 None（按文字处理）。"""
    urls = find_urls(text)
    if len(urls) != 1:
        return None
    return LinkMatch(url=urls[0], note=strip_url(text, urls[0]))


def strip_url(text: str, url: str) -> str:
    """去掉文字里的 URL，合并多余的空白，得到附言。"""
    remainder = text.replace(url, " ", 1)
    lines = [" ".join(line.split()) for line in remainder.splitlines()]
    return "\n".join(line for line in lines if line).strip()
