"""``VapidKeyStore`` 的实现：密钥存在 ``settings`` 表的 ``notifications.vapid``。

值为 ``{publicKey, privateKey, subject}``；``subject`` 记录生成时的配置，实际发送用当前配置
（``CICADA_VAPID_SUBJECT`` 优先，没有就用 ``CICADA_PUBLIC_ORIGIN``；只接受 ``mailto:`` 和 ``https:``）。
"""

import base64
from collections.abc import Sequence

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from cicada.notifications.domain.errors import PushNotConfiguredError
from cicada.notifications.domain.model import VapidKeys
from cicada.platform.jsonvalue import JsonValue
from cicada.platform.settings_store import SettingsStore

VAPID_SETTINGS_KEY = "notifications.vapid"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_vapid_keypair() -> tuple[str, str]:
    """生成 P-256 密钥对，返回 ``(公钥, 私钥)``，都是无填充的 base64url。

    公钥是 65 字节的未压缩点（浏览器 ``applicationServerKey`` 的格式），私钥是 32 字节原始值
    （pywebpush / py-vapid 的 ``Vapid.from_raw`` 接受的格式）。
    """
    private = ec.generate_private_key(ec.SECP256R1())
    raw_private = private.private_numbers().private_value.to_bytes(32, "big")
    raw_public = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return _b64url(raw_public), _b64url(raw_private)


def resolve_subject(candidates: Sequence[str | None]) -> str | None:
    """从候选里取第一个可用的 VAPID subject（``mailto:`` 或 ``https://``）。"""
    for candidate in candidates:
        value = (candidate or "").strip()
        if value.startswith("mailto:") and len(value) > len("mailto:"):
            return value
        if value.startswith("https://") and len(value) > len("https://"):
            return value
    return None


def _parse(value: JsonValue, subject: str) -> VapidKeys:
    if not isinstance(value, dict):
        raise TypeError(f"settings 里的 {VAPID_SETTINGS_KEY} 格式不对")
    public, private = value.get("publicKey"), value.get("privateKey")
    if not isinstance(public, str) or not isinstance(private, str):
        raise TypeError(f"settings 里的 {VAPID_SETTINGS_KEY} 缺少密钥")
    return VapidKeys(public_key=public, private_key=private, subject=subject)


class SettingsVapidKeyStore:
    """第一次需要时生成密钥并保存；之后从内存缓存读取。"""

    def __init__(self, store: SettingsStore, subject_candidates: Sequence[str | None]) -> None:
        self._store = store
        self._subject = resolve_subject(subject_candidates)
        self._cached: VapidKeys | None = None

    def _require_subject(self) -> str:
        if self._subject is None:
            raise PushNotConfiguredError()
        return self._subject

    def _new_value(self, subject: str) -> JsonValue:
        public, private = generate_vapid_keypair()
        return {"publicKey": public, "privateKey": private, "subject": subject}

    async def get_or_create(self) -> VapidKeys:
        """取密钥；不存在时生成（并发时 ``INSERT ... ON CONFLICT DO NOTHING`` 后以库里的为准）。"""
        subject = self._require_subject()
        if self._cached is not None:
            return self._cached
        value = await self._store.get_or_create(
            VAPID_SETTINGS_KEY, lambda: self._new_value(subject)
        )
        self._cached = _parse(value, subject)
        return self._cached

    async def regenerate(self) -> VapidKeys:
        """生成新密钥覆盖旧的。"""
        subject = self._require_subject()
        value = self._new_value(subject)
        await self._store.set(VAPID_SETTINGS_KEY, value)
        self._cached = _parse(value, subject)
        return self._cached
