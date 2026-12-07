"""进程配置：pydantic-settings，环境变量前缀 ``CICADA_``。

只在组合根（``main.py``、``worker.py``、``cli.py``、各领域的 ``module.py``）里实例化，
按需把具体字段传给适配器；domain 和 app 不读取配置。
"""

from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

_ASYNCPG_PREFIX = "postgresql+asyncpg://"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class DatabaseSettings(BaseSettings):
    """只含数据库地址的配置；迁移、任务管理这类只连数据库的命令用它，不要求其它必填项。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_", env_file=".env", extra="ignore")

    database_url: str
    """SQLAlchemy 格式，驱动固定 asyncpg：``postgresql+asyncpg://user:pass@host:5432/db``。"""
    alembic_config: Path = Path("alembic.ini")
    """Alembic 配置文件，相对当前目录；找不到时退回源码树里的 ``backend/alembic.ini``。"""

    @field_validator("database_url")
    @classmethod
    def _check_driver(cls, value: str) -> str:
        if not value.startswith(_ASYNCPG_PREFIX):
            raise ValueError("CICADA_DATABASE_URL 必须以 postgresql+asyncpg:// 开头")
        return value

    @property
    def asyncpg_dsn(self) -> str:
        """去掉 ``+asyncpg`` 的 DSN，给直接使用 asyncpg 的 LISTEN 连接用。"""
        return to_asyncpg_dsn(self.database_url)


class Settings(DatabaseSettings):
    """API、worker、命令行共用的平台配置。

    各领域自己的配置（如 ``CICADA_RECORDS_*``）在各自的 ``module.py`` 里另建
    ``BaseSettings`` 子类读取，不往这里加，避免并行开发时互相冲突。
    """

    env: Literal["dev", "prod"] = "prod"
    data_dir: Path = Path("/data")
    """文件、临时文件的根目录。"""
    models_config: Path = Path("config/models.yaml")
    """模型配置文件，相对 ``backend/``；格式见模型层文档。"""
    public_origin: str
    """对外访问地址，如 ``https://cicada.example.com``；CSRF 的 Origin 校验、推送链接用。"""

    log_level: str = "INFO"
    log_format: Literal["json", "console"] | None = None
    """不设置时：dev 用 console，prod 用 json。"""

    expose_api_docs: bool = False
    """是否提供 ``/api/docs`` 和 ``/api/v1/openapi.json``（打开时由鉴权中间件要求登录）。"""

    schema_check: bool = True
    """启动和 ready 检查时，是否要求数据库迁移版本等于代码里的 heads。"""

    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 30_000

    max_upload_mb: int = 50
    worker_concurrency: int = 4
    """worker 同时执行的任务数上限。"""
    worker_shutdown_grace_seconds: int = 30
    job_max_attempts: int = 5

    events_retention_days: int = 0
    """0 表示永久保留。"""
    file_pending_ttl_hours: int = 24

    @field_validator("public_origin")
    @classmethod
    def _normalize_origin(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("CICADA_PUBLIC_ORIGIN 必须是 http(s)://主机[:端口]")
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ValueError("CICADA_PUBLIC_ORIGIN 只能包含协议、主机和端口")
        return f"{parts.scheme}://{parts.netloc}"

    @model_validator(mode="after")
    def _check_origin_scheme(self) -> Self:
        parts = urlsplit(self.public_origin)
        if parts.scheme == "http" and not (self.env == "dev" and parts.hostname in _LOOPBACK_HOSTS):
            raise ValueError(
                "CICADA_PUBLIC_ORIGIN 必须是 https（只有 dev 环境允许 http://localhost）"
            )
        return self

    @property
    def effective_log_format(self) -> Literal["json", "console"]:
        """实际使用的日志格式。"""
        if self.log_format is not None:
            return self.log_format
        return "console" if self.env == "dev" else "json"

    @property
    def files_dir(self) -> Path:
        """存放上传文件的目录。"""
        return self.data_dir / "files"

    @property
    def tmp_dir(self) -> Path:
        """临时文件目录，必须和 files 在同一个卷上。"""
        return self.data_dir / "tmp"


def to_asyncpg_dsn(database_url: str) -> str:
    """把 SQLAlchemy 的 ``postgresql+asyncpg://`` 地址转成 asyncpg 能用的 DSN。"""
    url = make_url(database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)
