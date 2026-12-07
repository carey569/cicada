"""Alembic 的程序化入口：执行迁移、比较数据库版本与代码里的 heads。

迁移目录 ``backend/alembic/``；平台的第一份迁移 revision 为 ``0001_platform``，
各领域的迁移从它分出各自的分支，所以升级统一用 ``heads``（不是 ``head``）。
"""

import functools
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text

from cicada.platform.db import Database

logger = logging.getLogger(__name__)

PLATFORM_REVISION = "0001_platform"
_BACKEND_ROOT = Path(__file__).resolve().parents[3]


class SchemaVersionMismatchError(RuntimeError):
    """数据库迁移版本与代码里的 heads 不一致。"""


def resolve_alembic_ini(path: Path = Path("alembic.ini")) -> Path:
    """找到 alembic.ini：先按给定路径（相对当前目录），找不到再到源码树的 ``backend/`` 下找。"""
    if path.exists():
        return path
    if not path.is_absolute():
        candidate = _BACKEND_ROOT / path
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"找不到 Alembic 配置文件: {path}")


def _base_config(alembic_ini: Path) -> Config:
    ini = resolve_alembic_ini(alembic_ini)
    config = Config(str(ini))
    config.set_main_option("script_location", str(ini.parent / "alembic"))
    return config


def make_alembic_config(database_url: str, alembic_ini: Path = Path("alembic.ini")) -> Config:
    """生成 Alembic 配置；数据库地址通过 ``attributes`` 传给 ``env.py``，不改写日志配置。"""
    config = _base_config(alembic_ini)
    config.attributes["database_url"] = database_url
    config.attributes["configure_logger"] = False
    return config


def upgrade(
    database_url: str,
    revisions: Sequence[str] = ("heads",),
    *,
    alembic_ini: Path = Path("alembic.ini"),
) -> None:
    """依次升级到给定的 revision（默认 ``heads``）。

    ``env.py`` 内部用 ``asyncio.run``，所以不能在运行中的事件循环里调用；
    在异步代码里请用 ``asyncio.to_thread(upgrade, ...)``。
    """
    config = make_alembic_config(database_url, alembic_ini)
    for revision in revisions:
        command.upgrade(config, revision)


def script_heads(alembic_ini: Path = Path("alembic.ini")) -> frozenset[str]:
    """代码里全部迁移分支的 heads。"""
    return frozenset(_script_directory(alembic_ini).get_heads())


def _script_directory(alembic_ini: Path) -> ScriptDirectory:
    return _cached_script_directory(str(resolve_alembic_ini(alembic_ini).resolve()))


@functools.cache
def _cached_script_directory(alembic_ini: str) -> ScriptDirectory:
    """进程内缓存：运行期间迁移脚本不会变。"""
    return ScriptDirectory.from_config(_base_config(Path(alembic_ini)))


async def database_heads(database: Database) -> frozenset[str]:
    """数据库当前所在的 revision；还没迁移过时为空集。"""
    async with database.session_factory() as session:
        exists = (
            await session.execute(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
        ).scalar_one()
        if not exists:
            return frozenset()
        rows = await session.execute(text("SELECT version_num FROM alembic_version"))
        return frozenset(str(r.version_num) for r in rows)


def _is_known(script: ScriptDirectory, revision: str) -> bool:
    try:
        return script.get_revision(revision) is not None
    except CommandError:
        return False


@dataclass(frozen=True)
class SchemaStatus:
    """数据库迁移版本与代码的比较结果。

    Attributes:
        state: ``ok`` 一致；``ahead`` 数据库里有代码不认识的版本（回滚了代码），只告警；
            ``behind`` 有未执行的迁移，拒绝启动。
        current: 数据库里的版本。
        expected: 代码里的 heads。
        pending: 还没执行到的代码 heads。
        unknown: 数据库里有、代码不认识的版本。
    """

    state: Literal["ok", "ahead", "behind"]
    current: frozenset[str]
    expected: frozenset[str]
    pending: frozenset[str]
    unknown: frozenset[str]


def compare_schema(
    current: frozenset[str], alembic_ini: Path = Path("alembic.ini")
) -> SchemaStatus:
    """比较数据库版本和代码 heads。

    数据库里出现代码不认识的版本时，说明数据库领先于代码（例如回滚了代码），这时无法判断
    各分支是否落后，按「领先」处理：只告警、不拒绝启动。否则只要有代码 head 不在数据库已执行的
    版本（含祖先）里，就是落后。
    """
    script = _script_directory(alembic_ini)
    expected = frozenset(script.get_heads())
    known = frozenset(rev for rev in current if _is_known(script, rev))
    unknown = current - known
    applied: set[str] = set()
    for rev in known:
        applied.update(s.revision for s in script.iterate_revisions(rev, "base"))
    pending = expected - applied
    if unknown:
        state: Literal["ok", "ahead", "behind"] = "ahead"
    elif pending:
        state = "behind"
    else:
        state = "ok"
    return SchemaStatus(state, current, expected, frozenset(pending), unknown)


async def schema_status(
    database: Database, alembic_ini: Path = Path("alembic.ini")
) -> SchemaStatus:
    """读取数据库版本并与代码比较。"""
    return compare_schema(await database_heads(database), alembic_ini)


async def check_schema_version(database: Database, alembic_ini: Path = Path("alembic.ini")) -> None:
    """有未执行的迁移时抛 ``SchemaVersionMismatchError``（不自动迁移）；数据库领先于代码时只告警。"""
    status = await schema_status(database, alembic_ini)
    if status.state == "behind":
        raise SchemaVersionMismatchError(
            f"数据库还有未执行的迁移 {sorted(status.pending)}（当前 {sorted(status.current)}），"
            "请先执行 cicada migrate"
        )
    if status.state == "ahead":
        logger.warning(
            "数据库迁移版本领先于代码：%s 不在代码里（可能刚回滚了代码），继续启动",
            sorted(status.unknown),
        )
