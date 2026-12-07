"""日志：每行一个 JSON 对象写到 stdout，自动带上 contextvars 里的上下文字段。

- 固定字段：``ts``（UTC，毫秒）、``level``、``logger``、``msg``。
- 上下文字段：``bind_log_context()`` 绑定的 ``request_id``、``job_id``、``job_type`` 等。
- 调用方字段：``logger.info("抓取完成", extra={"record_id": ..., "duration_ms": ...})``。
- 异常：渲染成 ``exc_type``、``exc_message``、``stack``。

不要把记录原文、对话内容、提示词、模型输出、密码、token 写进日志。
"""

import json
import logging
import sys
import traceback
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Literal

_EMPTY_CONTEXT: Mapping[str, str] = MappingProxyType({})
_log_context: ContextVar[Mapping[str, str]] = ContextVar("log_context", default=_EMPTY_CONTEXT)

_HANDLER_MARK = "_cicada_handler"
_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", logging.INFO, "", 0, "", None, None).__dict__.keys()
) | {"message", "asctime", "color_message"}  # color_message 是 uvicorn 带颜色的重复消息


@contextmanager
def bind_log_context(**fields: str) -> Iterator[None]:
    """在 with 块内给日志和事件绑定上下文字段（嵌套时合并，退出时恢复）。"""
    token = _log_context.set(MappingProxyType({**_log_context.get(), **fields}))
    try:
        yield
    finally:
        _log_context.reset(token)


def get_log_context() -> Mapping[str, str]:
    """当前绑定的全部上下文字段。"""
    return _log_context.get()


def current_request_id() -> str | None:
    """当前上下文的 request id；不在请求或任务里时为 None。"""
    return _log_context.get().get("request_id")


def _format_ts(created: float) -> str:
    return (
        datetime.fromtimestamp(created, UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _extra_fields(record: logging.LogRecord) -> dict[str, object]:
    return {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS}


class JsonFormatter(logging.Formatter):
    """每条日志输出为一行 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        """把日志记录渲染成 JSON 字符串。"""
        entry: dict[str, object] = {
            "ts": _format_ts(record.created),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        entry.update(get_log_context())
        entry.update(_extra_fields(record))
        if record.exc_info and record.exc_info[0] is not None:
            exc_type, exc_value, exc_tb = record.exc_info
            entry["exc_type"] = exc_type.__name__
            entry["exc_message"] = str(exc_value)
            entry["stack"] = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        elif record.stack_info:
            entry["stack"] = record.stack_info
        return json.dumps(entry, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    """开发用的单行可读格式：时间 级别 logger 消息 key=value …"""

    def format(self, record: logging.LogRecord) -> str:
        """把日志记录渲染成可读的一行（异常时附带堆栈）。"""
        fields = {**get_log_context(), **_extra_fields(record)}
        suffix = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"{_format_ts(record.created)} {record.levelname:<7} {record.name}: {record.getMessage()}"
        if suffix:
            line = f"{line} [{suffix}]"
        if record.exc_info and record.exc_info[0] is not None:
            line = f"{line}\n{self.formatException(record.exc_info)}"
        return line


def configure_logging(level: str = "INFO", fmt: Literal["json", "console"] = "json") -> None:
    """配置根 logger：在程序入口调用。重复调用只替换本函数装上的处理器，不动其它处理器。"""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else ConsoleFormatter())
    setattr(handler, _HANDLER_MARK, True)
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARK, False):
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level.upper())
    # uvicorn 自己的 logger 交给根 logger 输出，格式统一；访问日志由 RequestId 中间件写。
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
