"""``TokenIssuer`` 的 JWT 实现（PyJWT，HS256）。

claims：``iss="cicada"``、``sub="owner"``、``jti``、``iat``、``exp``、``ep``（会话纪元）、``ver=1``。
解码时算法写死 HS256（拒绝 ``none`` 和其它算法），必须有 ``exp``、``iat``、``sub``、``iss``、``jti``、``ep``。

时间相关的判断用注入的时钟，不用 PyJWT 内置的系统时间检查：签发和校验都在本服务内，
过期由 ``Session.is_valid`` 判断，这里只拒绝「签发时间在未来」（容差 30 秒）的令牌。
"""

from datetime import UTC, datetime, timedelta

import jwt

from cicada.identity.app.ports import Clock
from cicada.identity.domain.errors import SessionInvalidError
from cicada.identity.domain.model import Session

ALGORITHM = "HS256"
ISSUER = "cicada"
SUBJECT = "owner"
TOKEN_VERSION = 1
LEEWAY = timedelta(seconds=30)
MIN_SECRET_LENGTH = 32
_REQUIRED_CLAIMS = ["exp", "iat", "sub", "iss", "jti", "ep"]


class JwtSecretNotLoadedError(RuntimeError):
    """还没有加载 JWT 密钥（API 进程在启动钩子里加载）。"""


def _int_claim(claims: dict[str, object], name: str) -> int:
    value = claims.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise SessionInvalidError(f"令牌字段 {name} 不正确")
    return value


class JwtTokenIssuer:
    """签发和解码会话令牌。密钥在启动时通过 ``set_secret`` 设置。"""

    def __init__(self, clock: Clock, secret: str | None = None) -> None:
        self._clock = clock
        self._secret = secret

    def set_secret(self, secret: str) -> None:
        """设置签名密钥（至少 32 个字符）。"""
        if len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(f"JWT 密钥至少需要 {MIN_SECRET_LENGTH} 个字符")
        self._secret = secret

    @property
    def has_secret(self) -> bool:
        """是否已经设置了密钥。"""
        return self._secret is not None

    def _require_secret(self) -> str:
        if self._secret is None:
            raise JwtSecretNotLoadedError("JWT 密钥还没有加载")
        return self._secret

    def issue(self, session: Session) -> str:
        """签发令牌。"""
        payload = {
            "iss": ISSUER,
            "sub": SUBJECT,
            "ver": TOKEN_VERSION,
            "jti": session.session_id,
            "ep": session.epoch,
            "iat": int(session.issued_at.timestamp()),
            "exp": int(session.expires_at.timestamp()),
        }
        return jwt.encode(payload, self._require_secret(), algorithm=ALGORITHM)

    def decode(self, token: str) -> Session:
        """解码并校验签名和字段。

        Raises:
            SessionInvalidError: 签名错、算法不对、格式错、缺少字段、签发时间在未来。
        """
        secret = self._require_secret()
        try:
            claims: dict[str, object] = jwt.decode(
                token,
                secret,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                options={
                    "require": _REQUIRED_CLAIMS,
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError as err:
            raise SessionInvalidError from err
        if claims.get("sub") != SUBJECT or claims.get("ver") != TOKEN_VERSION:
            raise SessionInvalidError
        jti = claims.get("jti")
        if not isinstance(jti, str) or not jti:
            raise SessionInvalidError
        epoch = _int_claim(claims, "ep")
        issued_at = datetime.fromtimestamp(_int_claim(claims, "iat"), UTC)
        expires_at = datetime.fromtimestamp(_int_claim(claims, "exp"), UTC)
        if issued_at > self._clock.now() + LEEWAY or expires_at <= issued_at:
            raise SessionInvalidError
        return Session(session_id=jti, epoch=epoch, issued_at=issued_at, expires_at=expires_at)
