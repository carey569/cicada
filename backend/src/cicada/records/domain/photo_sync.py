"""iPhone 相册同步的领域规则（iOS 相册同步设计 §3.2）。

- 每张照片用 ``key`` 标识：手机上 ``PHAsset.localIdentifier`` 的 sha256 前 32 个十六进制字符。
- 记录的幂等键是 ``photo-sync:{key}``：同一张照片重复上传只算一次；在 Cicada 里删掉的照片，
  记录还在（软删除），以后再传上来也只回 ``skipped``，不会重新出现。
"""

import re
from collections.abc import Iterable
from enum import StrEnum

from .errors import InvalidRecordError
from .model import Record

KEY_PATTERN = r"^[0-9a-f]{32}$"
_KEY_RE = re.compile(KEY_PATTERN)
IDEMPOTENCY_PREFIX = "photo-sync:"
MAX_LOOKUP_KEYS = 500


class SyncStatus(StrEnum):
    """一次同步的结果。"""

    CREATED = "created"
    """新建了记录。"""
    EXISTS = "exists"
    """Cicada 里已经有这张照片（同一个 key，或同样内容的文件）。"""
    SKIPPED = "skipped"
    """这张照片在 Cicada 里删过，不再同步。"""


def check_key(key: str) -> str:
    """校验 key 的格式。

    Raises:
        InvalidRecordError: 不是 32 位小写十六进制。
    """
    if not _KEY_RE.match(key):
        raise InvalidRecordError("照片 key 必须是 32 位小写十六进制")
    return key


def idempotency_key_for(key: str) -> str:
    """照片 key → 记录的幂等键。"""
    return IDEMPOTENCY_PREFIX + check_key(key)


def key_of(idempotency_key: str) -> str | None:
    """记录的幂等键 → 照片 key；不是同步来的记录返回 None。"""
    if not idempotency_key.startswith(IDEMPOTENCY_PREFIX):
        return None
    return idempotency_key[len(IDEMPOTENCY_PREFIX) :]


def check_lookup_keys(keys: Iterable[str]) -> list[str]:
    """校验一次查询的 key（去重，保持顺序）。

    Raises:
        InvalidRecordError: 超过 500 个，或格式不对。
    """
    unique = list(dict.fromkeys(keys))
    if len(unique) > MAX_LOOKUP_KEYS:
        raise InvalidRecordError(f"一次最多查询 {MAX_LOOKUP_KEYS} 个 key")
    return [check_key(k) for k in unique]


def status_of_existing(record: Record) -> SyncStatus:
    """服务器上已经有这张照片的记录时的结果：删掉了就跳过，否则就是已存在。"""
    return SyncStatus.SKIPPED if record.is_deleted else SyncStatus.EXISTS
