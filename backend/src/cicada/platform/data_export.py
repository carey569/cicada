"""数据导出：汇总各模块导出的 ``data_export.dump``，打包成 zip 下载。

``POST /api/v1/exports``，请求体 ``{"password": "..."}``：先请 identity 模块重新校验密码
（导出包含全部个人数据），再依次调用各模块的 ``data_export.dump``，把返回的文件写进 zip。
平台不知道各模块导出了什么，只负责汇总、打包和下载。
"""

import asyncio
import json
import logging
import tempfile
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from cicada.platform.api import ApiModel
from cicada.platform.clock import Clock
from cicada.platform.modules import BuildContext, DomainModule, ExportRegistry
from cicada.platform.security.downloads import stream_download_response

logger = logging.getLogger(__name__)

MODULE_NAME = "data_export"
EXPORT_DUMP = "data_export.dump"
"""各模块导出的打包函数名：``async () -> list[tuple[str, bytes]]``。"""
EXPORT_REAUTH = "auth.reauthenticate"
"""identity 导出的重新校验密码函数名：``async (*, password, client_ip, user_agent) -> None``。"""

CHUNK_SIZE = 256 * 1024


@runtime_checkable
class Dumper(Protocol):
    """一个模块的导出函数：返回 (zip 内相对路径, 内容) 列表。"""

    def __call__(self) -> Awaitable[list[tuple[str, bytes]]]: ...


@runtime_checkable
class Reauthenticator(Protocol):
    """重新校验密码；失败时抛出 identity 的领域异常（已登记错误码）。"""

    def __call__(
        self, *, password: str, client_ip: str, user_agent: str | None
    ) -> Awaitable[None]: ...


class ExportRequest(ApiModel):
    """导出请求。"""

    password: str = Field(min_length=1, max_length=256, description="登录密码，用于再次确认身份")


class ExportUnavailableError(Exception):
    """没有接入 identity 模块，无法校验密码。"""


def _safe_member(module: str, path: str) -> str:
    """zip 内路径：放在模块名目录下，去掉绝对路径和 ``..``。"""
    parts = [
        p for p in PurePosixPath(path.replace("\\", "/")).parts if p not in ("", "/", ".", "..")
    ]
    if not parts:
        raise ValueError(f"模块 {module} 导出了空路径")
    return "/".join(parts)


def _write_zip(target: Path, files: list[tuple[str, bytes]]) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(name, content)


async def collect_files(exports: ExportRegistry, clock: Clock) -> list[tuple[str, bytes]]:
    """调用各模块的导出函数，返回 zip 内的全部文件（含 ``manifest.json``）。"""
    files: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    counts: dict[str, int] = {}
    for module, dumper in exports.find(EXPORT_DUMP):
        if not isinstance(dumper, Dumper):
            raise TypeError(f"模块 {module} 的 {EXPORT_DUMP} 签名不对")
        produced = await dumper()
        counts[module] = len(produced)
        for path, content in produced:
            name = _safe_member(module, path)
            if name in seen:
                logger.warning("导出文件重名，跳过：%s（模块 %s）", name, module)
                continue
            seen.add(name)
            files.append((name, content))
    manifest = {
        "exportedAt": clock.now().isoformat(),
        "format": "cicada-export/1",
        "modules": counts,
    }
    files.insert(0, ("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode()))
    return files


async def _stream_and_delete(path: Path) -> AsyncIterator[bytes]:
    try:
        with path.open("rb") as handle:
            while chunk := await asyncio.to_thread(handle.read, CHUNK_SIZE):
                yield chunk
    finally:
        path.unlink(missing_ok=True)


def build_router(exports: ExportRegistry, clock: Clock, tmp_dir: Callable[[], Path]) -> APIRouter:
    """``POST /exports``（组合根挂在 ``/api/v1`` 下）。"""
    router = APIRouter(tags=["exports"])  # 组合根统一加 /api/v1 前缀

    @router.post(
        "/exports",
        summary="导出全部数据",
        description="再次校验密码后，返回包含全部记录、提醒、会话和原文件的 zip。",
        response_class=StreamingResponse,
    )
    async def create_export(body: ExportRequest, request: Request) -> StreamingResponse:
        found = exports.find(EXPORT_REAUTH)
        if not found or not isinstance(found[0][1], Reauthenticator):
            raise ExportUnavailableError("没有接入登录模块，无法校验密码")
        reauth = found[0][1]
        await reauth(
            password=body.password,
            client_ip=request.client.host if request.client else "unknown",
            user_agent=request.headers.get("user-agent"),
        )
        files = await collect_files(exports, clock)
        directory = tmp_dir()
        directory.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(  # noqa: SIM115  # 由下载流负责删除
            dir=directory, prefix="export-", suffix=".zip", delete=False
        )
        handle.close()
        target = Path(handle.name)
        try:
            await asyncio.to_thread(_write_zip, target, files)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        filename = f"cicada-export-{clock.now().strftime('%Y%m%d-%H%M%S')}.zip"
        logger.info("数据导出：%d 个文件", len(files))
        return stream_download_response(
            _stream_and_delete(target), mime="application/zip", filename=filename, inline=False
        )

    return router


def build(ctx: BuildContext) -> DomainModule:
    """数据导出模块；放在 ``MODULE_BUILDERS`` 最后，导出接口在请求时汇总全部模块。"""
    return DomainModule(
        name=MODULE_NAME,
        routers=[build_router(ctx.exports, ctx.clock, lambda: ctx.settings.data_dir / "tmp")],
        error_codes={ExportUnavailableError: (503, "UNAVAILABLE")},
    )
