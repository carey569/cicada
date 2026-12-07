"""``PasswordHasher`` 的 argon2id 实现（argon2-cffi）。哈希和校验很吃 CPU，放到线程里执行。"""

import asyncio
import logging

from argon2 import PasswordHasher as Argon2
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

logger = logging.getLogger(__name__)


class Argon2PasswordHasher:
    """argon2id 哈希。参数用 argon2-cffi 的当前默认值；参数升级后 ``needs_rehash`` 为真。"""

    def __init__(self, hasher: Argon2 | None = None) -> None:
        """创建哈希器。

        Args:
            hasher: 自定义参数的 argon2 哈希器（测试里用低成本参数）；None 时用库的默认参数。
        """
        self._hasher = hasher or Argon2()

    async def hash(self, password: str) -> str:
        """计算哈希。"""
        return await asyncio.to_thread(self._hasher.hash, password)

    async def verify(self, password_hash: str, password: str) -> bool:
        """校验密码；不匹配或哈希损坏时返回 False。"""
        try:
            return await asyncio.to_thread(self._hasher.verify, password_hash, password)
        except VerifyMismatchError:
            return False
        except InvalidHashError:
            logger.error("存储的密码哈希格式不对，请重新执行 cicada set-password")
            return False
        except VerificationError:
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """哈希参数是否与当前参数不同。"""
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True
