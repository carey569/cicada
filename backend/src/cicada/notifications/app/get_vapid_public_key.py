"""用例：取 VAPID 公钥（前端订阅时用作 ``applicationServerKey``）。"""

from .ports import VapidKeyStore


class GetVapidPublicKey:
    """取公钥；第一次调用时生成密钥对。"""

    def __init__(self, vapid: VapidKeyStore) -> None:
        self._vapid = vapid

    async def __call__(self) -> str:
        """返回 base64url 编码的未压缩 P-256 公钥。

        Raises:
            PushNotConfiguredError: 没有可用的 VAPID subject。
        """
        return (await self._vapid.get_or_create()).public_key
