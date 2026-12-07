"""用例：设置（或修改）登录密码。只由命令行 ``cicada set-password`` 调用。"""

from dataclasses import dataclass

from cicada.identity.app.login import EVENT_SUBJECT
from cicada.identity.app.ports import PasswordHasher, UnitOfWorkFactory
from cicada.identity.domain.model import PasswordPolicy


@dataclass(frozen=True)
class SetPasswordCommand:
    """新密码。"""

    password: str


class SetPassword:
    """检查密码规则 → 哈希 → 换哈希并让旧会话全部失效 → 写事件 ``identity.password.changed``。"""

    def __init__(self, uow: UnitOfWorkFactory, hasher: PasswordHasher) -> None:
        self._uow = uow
        self._hasher = hasher

    async def __call__(self, cmd: SetPasswordCommand) -> None:
        """设置密码。

        Raises:
            WeakPasswordError: 密码不符合规则。
        """
        PasswordPolicy.check(cmd.password)
        new_hash = await self._hasher.hash(cmd.password)
        async with self._uow() as uow:
            credential = await uow.credentials.load()
            await uow.credentials.save(credential.rotated(new_hash))
            await uow.events.append("identity.password.changed", *EVENT_SUBJECT, {})
            await uow.commit()
