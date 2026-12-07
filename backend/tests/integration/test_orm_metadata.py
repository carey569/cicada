"""ORM 元数据在全新进程里也完整（不依赖迁移或测试顺序先导入了某些模块）。

回归：线上 api / worker 进程不跑迁移，曾经因为没有导入平台的表定义，
``records.file_id`` 的外键找不到 ``files`` 表，所有写记录的操作都报 500。
"""

import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]

SCRIPT = """
import cicada.main, cicada.worker
from sqlalchemy.orm import configure_mappers
from cicada.platform.db import Base
configure_mappers()
for table in Base.metadata.tables.values():
    for fk in table.foreign_keys:
        fk.column  # 引用的表不在元数据里时抛 NoReferencedTableError
print("ok", len(Base.metadata.tables))
"""


def test_foreign_keys_resolve_in_fresh_process() -> None:
    result = subprocess.run(  # noqa: S603  # 固定参数，运行当前解释器
        [sys.executable, "-I", "-c", SCRIPT],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("ok")
