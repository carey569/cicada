"""日志格式、上下文绑定、配置校验。"""

import json
import logging
import sys

import pytest
from pydantic import ValidationError

from cicada.platform.config import Settings, to_asyncpg_dsn
from cicada.platform.logging import (
    ConsoleFormatter,
    JsonFormatter,
    bind_log_context,
    configure_logging,
    current_request_id,
    get_log_context,
)


def _record(msg: str = "抓取完成 %s", *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("cicada.test", logging.INFO, __file__, 1, msg, args, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_bind_log_context_nests_and_restores() -> None:
    assert current_request_id() is None
    with bind_log_context(request_id="r1"):
        with bind_log_context(job_id="9"):
            assert get_log_context() == {"request_id": "r1", "job_id": "9"}
        assert get_log_context() == {"request_id": "r1"}
    assert get_log_context() == {}


def test_json_formatter_includes_context_and_extra() -> None:
    with bind_log_context(request_id="r1", job_type="records.process"):
        line = JsonFormatter().format(_record("抓取完成 %s", "x", record_id="123", duration_ms=8))
    entry = json.loads(line)
    assert entry["msg"] == "抓取完成 x"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "cicada.test"
    assert entry["ts"].endswith("Z")
    assert entry["request_id"] == "r1"
    assert entry["job_type"] == "records.process"
    assert entry["record_id"] == "123"
    assert entry["duration_ms"] == 8


def test_json_formatter_renders_exceptions() -> None:
    try:
        raise ValueError("坏了")
    except ValueError:
        record = logging.LogRecord(
            "cicada.test", logging.ERROR, __file__, 1, "出错", None, sys.exc_info()
        )
    entry = json.loads(JsonFormatter().format(record))
    assert entry["exc_type"] == "ValueError"
    assert entry["exc_message"] == "坏了"
    assert "Traceback" in entry["stack"]


def test_console_formatter() -> None:
    with bind_log_context(request_id="r1"):
        line = ConsoleFormatter().format(_record("你好", status=200))
    assert "INFO" in line
    assert "你好" in line
    assert "request_id=r1" in line
    assert "status=200" in line


def test_configure_logging_keeps_foreign_handlers() -> None:
    root = logging.getLogger()
    foreign = logging.NullHandler()
    root.addHandler(foreign)
    try:
        configure_logging("INFO", "json")
        configure_logging("DEBUG", "console")
        ours = [h for h in root.handlers if getattr(h, "_cicada_handler", False)]
        assert len(ours) == 1
        assert isinstance(ours[0].formatter, ConsoleFormatter)
        assert foreign in root.handlers
    finally:
        root.removeHandler(foreign)
        root.setLevel(logging.WARNING)


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@db:5432/cicada",
        "public_origin": "https://brain.example.com",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _default_models_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """本文件检查默认值：去掉 conftest 为测试设置的模型配置路径。"""
    monkeypatch.delenv("CICADA_MODELS_CONFIG", raising=False)


def test_settings_defaults_and_paths() -> None:
    settings = _settings()
    assert settings.env == "prod"
    assert settings.effective_log_format == "json"
    assert str(settings.models_config) == "config/models.yaml"
    assert settings.files_dir.as_posix() == "/data/files"
    assert settings.tmp_dir.as_posix() == "/data/tmp"
    assert settings.asyncpg_dsn == "postgresql://u:p@db:5432/cicada"
    assert _settings(env="dev", public_origin="http://localhost:5173").effective_log_format == (
        "console"
    )


@pytest.mark.parametrize(
    ("origin", "env", "expected"),
    [
        ("https://brain.example.com/", "prod", "https://brain.example.com"),
        ("https://brain.example.com:8443", "prod", "https://brain.example.com:8443"),
        ("http://localhost:5173", "dev", "http://localhost:5173"),
    ],
)
def test_public_origin_normalized(origin: str, env: str, expected: str) -> None:
    assert _settings(public_origin=origin, env=env).public_origin == expected


@pytest.mark.parametrize(
    ("origin", "env"),
    [
        ("http://brain.example.com", "prod"),
        ("http://localhost:5173", "prod"),
        ("https://brain.example.com/app", "prod"),
        ("brain.example.com", "prod"),
    ],
)
def test_public_origin_rejected(origin: str, env: str) -> None:
    with pytest.raises(ValidationError):
        _settings(public_origin=origin, env=env)


def test_database_url_requires_asyncpg() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        _settings(database_url="postgresql://u:p@db/cicada")


def test_to_asyncpg_dsn_keeps_password() -> None:
    assert to_asyncpg_dsn("postgresql+asyncpg://a:b%40c@h:1/d") == "postgresql://a:b%40c@h:1/d"
