"""会话 Cookie 的名字和属性。

生产环境：``__Host-cicada_session=<JWT>; Max-Age=2592000; Path=/; HttpOnly; Secure; SameSite=Lax``。
``__Host-`` 前缀要求 Secure、``Path=/``、不带 ``Domain``，浏览器强制执行，防止子域名覆盖。
本地 http 开发（``CICADA_COOKIE_SECURE=false``）时名字去掉前缀、不带 ``Secure``。
"""

from collections.abc import Mapping
from dataclasses import dataclass

SECURE_COOKIE_NAME = "__Host-cicada_session"
DEV_COOKIE_NAME = "cicada_session"


@dataclass(frozen=True)
class SessionCookie:
    """生成和读取会话 Cookie。"""

    secure: bool = True

    @property
    def name(self) -> str:
        """Cookie 名。"""
        return SECURE_COOKIE_NAME if self.secure else DEV_COOKIE_NAME

    def _attributes(self, max_age: int) -> str:
        secure = "; Secure" if self.secure else ""
        return f"Max-Age={max_age}; Path=/; HttpOnly{secure}; SameSite=Lax"

    def set_header(self, token: str, max_age: int) -> str:
        """下发会话的 ``Set-Cookie`` 值。"""
        return f"{self.name}={token}; {self._attributes(max(0, max_age))}"

    def clear_header(self) -> str:
        """清除会话的 ``Set-Cookie`` 值（``Max-Age=0``）。"""
        return f"{self.name}=; {self._attributes(0)}"

    def read(self, cookies: Mapping[str, str]) -> str | None:
        """从请求的 Cookie 里取令牌；没有或为空时返回 None。"""
        return cookies.get(self.name) or None

    def is_set_by(self, set_cookie_value: str) -> bool:
        """某个 ``Set-Cookie`` 值是否在设置（或清除）会话 Cookie。"""
        return set_cookie_value.startswith(f"{self.name}=")
