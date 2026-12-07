"""命令行入口 ``cicada``（Typer）。

所有命令共用环境变量配置；在容器里执行：``docker compose exec api cicada <命令>``。
``notify``、``set-password``、``reindex``、``check-models`` 由对应模块导出实现（见 ``platform/modules.py``
的 ``CLI_*`` 常量），模块还没接入时报错退出。
"""

import asyncio
import getpass
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

import httpx
import typer
import uvicorn
from pydantic import ValidationError

from cicada.bootstrap import Runtime, build_runtime
from cicada.platform.clock import utcnow
from cicada.platform.config import DatabaseSettings, Settings
from cicada.platform.db import Database
from cicada.platform.health import READY_PATH
from cicada.platform.jobs import JobConflictError, JobStore
from cicada.platform.logging import configure_logging
from cicada.platform.migrations import upgrade
from cicada.platform.modules import (
    CLI_CHECK_MODELS,
    CLI_NOTIFY,
    CLI_REINDEX,
    CLI_SET_PASSWORD,
    CommandReport,
    ModelChecker,
    OpsNotifier,
    PasswordSetter,
    Reindexer,
)
from cicada.platform.settings_store import BACKUP_LAST_SUCCESS_KEY, SettingsStore
from cicada.platform.wakeup import is_worker_online
from cicada.worker import create_worker

app = typer.Typer(
    name="cicada", help="Cicada 后端命令行", no_args_is_help=True, add_completion=False
)
jobs_app = typer.Typer(help="查看和管理任务队列", no_args_is_help=True)
backup_app = typer.Typer(help="备份状态", no_args_is_help=True)
app.add_typer(jobs_app, name="jobs")
app.add_typer(backup_app, name="backup-status")


HEALTHCHECK_TIMEOUT_SECONDS = 5.0


async def _get_with_deadline(url: str, seconds: float) -> tuple[int, str]:
    """GET 一个地址，整个请求（连接 + 读取）不超过 ``seconds`` 秒。"""
    # 本机探活不走代理（trust_env=False 忽略 HTTP_PROXY 等环境变量）。
    async with (
        asyncio.timeout(seconds),
        httpx.AsyncClient(timeout=seconds, trust_env=False) as client,
    ):
        response = await client.get(url)
        return response.status_code, response.text


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


def _load_settings() -> Settings:
    try:
        settings = Settings()  # type: ignore[call-arg]  # 必填项从环境变量读取
    except ValidationError as err:
        raise _fail(f"配置不正确：\n{err}", 2) from err
    configure_logging(settings.log_level, "console")
    return settings


def _load_db_settings() -> DatabaseSettings:
    try:
        settings = DatabaseSettings()  # type: ignore[call-arg]  # 必填项从环境变量读取
    except ValidationError as err:
        raise _fail(f"配置不正确：\n{err}", 2) from err
    configure_logging("INFO", "console")
    return settings


def _cli_database(settings: DatabaseSettings) -> Database:
    return Database(
        settings.database_url, pool_size=1, max_overflow=1, application_name="cicada-cli"
    )


def _print_report(report: CommandReport) -> None:
    for line in report.lines:
        typer.echo(line)
    if not report.ok:
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# 进程
# ---------------------------------------------------------------------------


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="监听地址")] = "0.0.0.0",  # noqa: S104  在容器内监听，由 Caddy 对外
    port: Annotated[int, typer.Option(help="监听端口")] = 8000,
    reload: Annotated[bool, typer.Option(help="代码改动后自动重启（仅开发）")] = False,
) -> None:
    """启动 API 进程。"""
    _load_settings()
    uvicorn.run(
        "cicada.main:create_app",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        log_config=None,
        access_log=False,
    )


@app.command()
def worker(
    concurrency: Annotated[int | None, typer.Option(help="同时执行的任务数（覆盖配置）")] = None,
) -> None:
    """启动 worker 进程。"""
    settings = _load_settings()

    async def _run() -> None:
        instance = create_worker(settings, concurrency=concurrency)
        instance.install_signal_handlers()
        await instance.run()

    asyncio.run(_run())


@app.command()
def migrate(
    revision: Annotated[str, typer.Option(help="目标版本；默认升级全部分支")] = "heads",
) -> None:
    """执行数据库迁移（``alembic upgrade heads``）。"""
    settings = _load_db_settings()
    upgrade(settings.database_url, [revision], alembic_ini=settings.alembic_config)
    typer.echo(f"迁移完成：{revision}")


# ---------------------------------------------------------------------------
# 任务队列
# ---------------------------------------------------------------------------


def _with_store[T](call: Callable[[JobStore], Awaitable[T]]) -> T:
    settings = _load_db_settings()

    async def _run() -> T:
        database = _cli_database(settings)
        try:
            return await call(JobStore(database.session_factory))
        finally:
            await database.dispose()

    return asyncio.run(_run())


@jobs_app.command("list")
def jobs_list(
    status: Annotated[
        str | None, typer.Option(help="按状态过滤：queued、running、failed……")
    ] = None,
    job_type: Annotated[str | None, typer.Option("--type", help="按任务类型过滤")] = None,
    limit: Annotated[int, typer.Option(help="最多显示多少条")] = 20,
) -> None:
    """查看任务。"""
    jobs = _with_store(lambda store: store.list_jobs(status=status, type=job_type, limit=limit))
    if not jobs:
        typer.echo("没有任务")
        return
    typer.echo(f"{'ID':>8}  {'类型':<24}{'状态':<11}{'次数':<7}{'下次执行':<27}错误")
    for job in jobs:
        error = (job.last_error or "").replace("\n", " ")[:60]
        typer.echo(
            f"{job.id:>8}  {job.type:<26}{job.status:<12}{job.attempts}/{job.max_attempts:<5}"
            f"{job.run_after.isoformat(timespec='seconds'):<29}{error}"
        )


@jobs_app.command("retry")
def jobs_retry(
    job_id: Annotated[int | None, typer.Argument(help="任务 ID")] = None,
    all_failed: Annotated[bool, typer.Option("--all-failed", help="重试全部失败的任务")] = False,
) -> None:
    """失败任务重新排队（attempts 清零）。"""
    if (job_id is None) == (not all_failed):
        raise _fail("请指定一个任务 ID，或者 --all-failed")

    async def _retry(store: JobStore) -> list[str]:
        ids = await store.failed_ids() if all_failed else [job_id] if job_id is not None else []
        lines: list[str] = []
        for jid in ids:
            try:
                retried = await store.retry(jid)
            except JobConflictError as err:
                lines.append(f"任务 {jid}：{err}")
                continue
            lines.append(f"任务 {jid}：{'已重新排队' if retried else '不是失败状态，未改动'}")
        return lines or ["没有失败的任务"]

    for line in _with_store(_retry):
        typer.echo(line)


@jobs_app.command("cancel")
def jobs_cancel(job_id: Annotated[int, typer.Argument(help="任务 ID")]) -> None:
    """取消排队中的任务。"""
    if not _with_store(lambda store: store.cancel(job_id)):
        raise _fail(f"任务 {job_id} 不存在或不在排队中")
    typer.echo(f"任务 {job_id} 已取消")


# ---------------------------------------------------------------------------
# 运维
# ---------------------------------------------------------------------------


def _with_runtime[T](settings: Settings, call: Callable[[Runtime], Awaitable[T]]) -> T:
    async def _run() -> T:
        runtime = build_runtime(settings, process="cli")
        await runtime.startup()
        try:
            return await call(runtime)
        finally:
            await runtime.shutdown()

    return asyncio.run(_run())


@app.command()
def maintenance() -> None:
    """立即执行一次每日维护。"""
    settings = _load_settings()
    results = _with_runtime(settings, lambda runtime: runtime.maintenance.run())
    for result in results:
        typer.echo(f"{result.name}: {result.rows} 行, {result.bytes} 字节 {result.detail}".rstrip())


@app.command("error-codes")
def error_codes(
    output_format: Annotated[
        Literal["table", "json"], typer.Option("--format", help="输出格式")
    ] = "table",
) -> None:
    """打印汇总后的错误码表（前端维护错误提示时对照）。"""
    settings = _load_settings()
    runtime = build_runtime(settings, process="cli")
    codes = runtime.errors.codes()
    if output_format == "json":
        typer.echo(
            json.dumps(
                [{"code": c.code, "status": c.status, "sources": list(c.sources)} for c in codes],
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    for info in codes:
        typer.echo(f"{info.code:<32}{info.status:<6}{', '.join(info.sources)}")


@app.command()
def healthcheck(
    api: Annotated[
        str | None, typer.Option(help="API 基地址，如 http://127.0.0.1:8000（自动拼就绪检查路径）")
    ] = None,
    worker_check: Annotated[
        bool, typer.Option("--worker", help="检查 worker 的 LISTEN 连接是否在线")
    ] = False,
) -> None:
    """容器健康检查：``--api URL`` 请求就绪检查；``--worker`` 查 worker 是否在线。"""
    if (api is None) == (not worker_check):
        raise _fail("请指定 --api URL 或 --worker 之一", 2)
    if api is not None:
        url = f"{api.rstrip('/')}{READY_PATH}"
        try:
            status, body = asyncio.run(_get_with_deadline(url, HEALTHCHECK_TIMEOUT_SECONDS))
        except (httpx.HTTPError, TimeoutError) as err:
            raise _fail(f"请求失败：{err!r}") from err
        if status != 200:
            raise _fail(f"不健康：HTTP {status} {body[:200]}")
        typer.echo("ok")
        return
    settings = _load_db_settings()

    async def _check() -> bool:
        database = _cli_database(settings)
        try:
            return await is_worker_online(database.session_factory)
        finally:
            await database.dispose()

    if not asyncio.run(_check()):
        raise _fail("worker 不在线")
    typer.echo("ok")


@backup_app.command("record")
def backup_status_record(
    file: Annotated[str, typer.Option(help="备份文件名")],
    size: Annotated[int, typer.Option("--bytes", help="备份文件大小（字节）")],
) -> None:
    """记录一次成功的备份（备份脚本成功后调用）。"""
    settings = _load_db_settings()

    async def _record() -> None:
        database = _cli_database(settings)
        try:
            await SettingsStore(database.session_factory).set(
                BACKUP_LAST_SUCCESS_KEY,
                {"at": utcnow().isoformat(), "file": file, "bytes": size},
            )
        finally:
            await database.dispose()

    asyncio.run(_record())
    typer.echo("已记录")


# ---------------------------------------------------------------------------
# 由各模块实现的命令
# ---------------------------------------------------------------------------


def _find_extension(runtime: Runtime, export_name: str, owner: str) -> object:
    found = runtime.exports.find(export_name)
    if not found:
        raise _fail(f"这个命令由 {owner} 模块实现（导出 {export_name!r}），该模块还没有接入")
    if len(found) > 1:
        modules = ", ".join(module for module, _ in found)
        raise _fail(f"多个模块导出了 {export_name!r}：{modules}")
    return found[0][1]


@app.command()
def notify(
    title: Annotated[str, typer.Option(help="标题")],
    body: Annotated[str, typer.Option(help="正文")] = "",
) -> None:
    """给自己发一条推送（运维告警用）。"""
    settings = _load_settings()

    async def _call(runtime: Runtime) -> CommandReport:
        notifier = _find_extension(runtime, CLI_NOTIFY, "notifications")
        if not isinstance(notifier, OpsNotifier):
            raise _fail(f"{CLI_NOTIFY} 的签名不对")
        return await notifier(title=title, body=body)

    _print_report(_with_runtime(settings, _call))


@app.command("set-password")
def set_password(
    stdin: Annotated[bool, typer.Option("--stdin", help="从标准输入读一行作为密码")] = False,
) -> None:
    """设置登录密码。"""
    settings = _load_settings()
    if stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("新密码：")
        if getpass.getpass("再输入一次：") != password:
            raise _fail("两次输入的密码不一致")

    async def _call(runtime: Runtime) -> CommandReport:
        setter = _find_extension(runtime, CLI_SET_PASSWORD, "identity")
        if not isinstance(setter, PasswordSetter):
            raise _fail(f"{CLI_SET_PASSWORD} 的签名不对")
        try:
            return await setter(password=password)
        except ValueError as err:
            raise _fail(str(err)) from err

    _print_report(_with_runtime(settings, _call))


@app.command()
def reindex(
    batch_size: Annotated[int, typer.Option(help="每批处理的分块数")] = 64,
    tokens: Annotated[bool, typer.Option("--tokens", help="只重建分词索引，不重算向量")] = False,
) -> None:
    """入队 ``records.reindex``（换嵌入模型或分词规则后用）。"""
    settings = _load_settings()

    async def _call(runtime: Runtime) -> CommandReport:
        reindexer = _find_extension(runtime, CLI_REINDEX, "records")
        if not isinstance(reindexer, Reindexer):
            raise _fail(f"{CLI_REINDEX} 的签名不对")
        return await reindexer(batch_size=batch_size, tokens_only=tokens)

    _print_report(_with_runtime(settings, _call))


def _run_simple_extension(export_name: str, owner: str) -> None:
    """调用一个无参数、返回 ``CommandReport`` 的模块导出命令。"""
    settings = _load_settings()

    async def _call(runtime: Runtime) -> CommandReport:
        command = _find_extension(runtime, export_name, owner)
        if not callable(command):
            raise _fail(f"{export_name} 的签名不对")
        report = await command()
        if not isinstance(report, CommandReport):
            raise _fail(f"{export_name} 的返回值不对")
        return report

    _print_report(_with_runtime(settings, _call))


@app.command("revoke-sessions")
def revoke_sessions() -> None:
    """让所有设备上的登录全部失效（退出所有设备）。"""
    _run_simple_extension("cli.revoke_sessions", "identity")


@app.command("rotate-vapid")
def rotate_vapid() -> None:
    """重新生成 Web Push 的 VAPID 密钥（旧的推送订阅会全部失效）。"""
    _run_simple_extension("cli.rotate_vapid", "notifications")


@app.command("check-models")
def check_models() -> None:
    """检查 ``models.yaml`` 里的模型是否存在、能否调通。"""
    settings = _load_settings()

    async def _call(runtime: Runtime) -> CommandReport:
        checker = _find_extension(runtime, CLI_CHECK_MODELS, "模型层（platform/llm）")
        if not isinstance(checker, ModelChecker):
            raise _fail(f"{CLI_CHECK_MODELS} 的签名不对")
        return await checker()

    _print_report(_with_runtime(settings, _call))


def main() -> None:
    """``cicada`` 命令的入口。"""
    app()
