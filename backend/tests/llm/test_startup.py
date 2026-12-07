"""启动检查（远程检查结果写入 ModelHealth）、模块组装、``cicada check-models``。"""

import asyncio
import dataclasses
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from cicada.bootstrap import build_runtime
from cicada.cli import app
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.module import EXPORT_ROUTER, MODULE_NAME, build
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.startup import ModelStartupCheck
from cicada.platform.llm.testing import fake_model_router
from cicada.platform.modules import CLI_CHECK_MODELS, BuildContext, DomainModule, ModelChecker
from tests.conftest import TEST_PUBLIC_ORIGIN, truncate_all
from tests.llm.support import DEEPSEEK, SILICONFLOW, make_router

BACKEND = Path(__file__).resolve().parents[2]
FAKE_CONFIG = BACKEND / "config" / "models.fake.yaml"


def models_list(*names: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "object": "list",
            "data": [{"id": n, "object": "model", "owned_by": "x"} for n in names],
        },
    )


def embedding(dims: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "object": "list",
            "model": "m",
            "data": [{"object": "embedding", "index": 0, "embedding": [0.1] * dims}],
            "usage": {"prompt_tokens": 1, "total_tokens": 1},
        },
    )


async def test_fake_router_checks_all_ok() -> None:
    router = fake_model_router()
    report = await ModelStartupCheck(router)()
    assert report.ok
    assert all(h.status == "ok" for h in router.health.snapshot())
    assert any(line.startswith("agent") and line.endswith("ok") for line in report.lines)


async def test_remote_check_all_good_except_asr_unchecked() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.get(f"{DEEPSEEK}/models").mock(return_value=models_list("deepseek-flash"))
        mock.post(f"{SILICONFLOW}/embeddings").mock(return_value=embedding(1024))
        report = await ModelStartupCheck(router)()
    statuses = {h.role: h.status for h in router.health.snapshot()}
    assert statuses == {
        "agent": "ok",
        "fast": "ok",
        "vision": "ok",
        "reflect": "ok",
        "embedding": "ok",
        "asr": "unchecked",
    }
    assert report.ok
    await router.aclose()


async def test_remote_check_reports_missing_model_and_dimension_mismatch() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.get(f"{DEEPSEEK}/models").mock(return_value=models_list("deepseek-v4-pro"))
        mock.post(f"{SILICONFLOW}/embeddings").mock(return_value=embedding(768))
        report = await ModelStartupCheck(router)()
    assert router.health.get("agent").status == "model_missing"
    assert "deepseek-flash" in (router.health.get("agent").detail or "")
    assert router.health.get("embedding").status == "dimension_mismatch"
    assert not report.ok
    await router.aclose()


async def test_remote_check_auth_failure_and_unreachable() -> None:
    router = make_router()
    with respx.mock() as mock:
        mock.get(f"{DEEPSEEK}/models").mock(return_value=httpx.Response(401))
        mock.post(f"{SILICONFLOW}/embeddings").mock(side_effect=httpx.ConnectError("连不上"))
        await ModelStartupCheck(router).run()
    assert router.health.get("fast").status == "auth_failed"
    assert router.health.get("embedding").status == "unreachable"
    await router.aclose()


async def test_background_check_can_be_stopped() -> None:
    router = make_router()
    check = ModelStartupCheck(router)
    with respx.mock(assert_all_called=False) as mock:
        gate = asyncio.Event()

        async def slow(request: httpx.Request) -> httpx.Response:
            await gate.wait()
            return models_list("deepseek-flash")

        mock.get(f"{DEEPSEEK}/models").mock(side_effect=slow)
        await check.start_background()
        await asyncio.sleep(0.01)
        await check.stop()
    assert router.health.get("agent").status == "unchecked"
    await router.aclose()


# ---------------------------------------------------------------------------
# 模块组装
# ---------------------------------------------------------------------------


def fake_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"models_config": FAKE_CONFIG})


async def test_module_builds_own_router_when_ctx_has_none(settings: Settings) -> None:
    def without_llm(ctx: BuildContext) -> DomainModule:
        return build(dataclasses.replace(ctx, llm=None))

    runtime = build_runtime(fake_settings(settings), process="cli", builders=[without_llm])
    router = runtime.exports.require(MODULE_NAME, EXPORT_ROUTER, ModelRouter)
    ((_, checker),) = runtime.exports.find(CLI_CHECK_MODELS)
    assert isinstance(checker, ModelChecker)
    module = next(m for m in runtime.modules if m.name == MODULE_NAME)
    assert list(module.on_startup) == []  # 命令行进程不做后台检查
    assert len(module.on_shutdown) == 1  # 自己建的路由自己关
    await runtime.startup()
    await runtime.shutdown()
    assert router.config.roles.agent.provider == "fake"


async def test_module_uses_router_from_context(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CICADA_LLM_STARTUP_CHECK", "true")
    shared = fake_model_router()

    def with_llm(ctx: BuildContext) -> DomainModule:
        return build(dataclasses.replace(ctx, llm=shared))

    runtime = build_runtime(settings, process="api", builders=[with_llm])
    assert runtime.exports.require(MODULE_NAME, EXPORT_ROUTER, ModelRouter) is shared
    module = next(m for m in runtime.modules if m.name == MODULE_NAME)
    assert len(module.on_startup) == 1  # API 进程在后台做远程检查
    assert len(module.on_shutdown) == 1  # 只停检查，路由由组合根关闭
    await runtime.startup()
    await runtime.shutdown()
    await shared.aclose()


async def test_startup_check_can_be_disabled(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CICADA_LLM_STARTUP_CHECK", "false")
    runtime = build_runtime(fake_settings(settings), process="worker", builders=[build])
    module = next(m for m in runtime.modules if m.name == MODULE_NAME)
    assert list(module.on_startup) == []
    await runtime.shutdown()


# ---------------------------------------------------------------------------
# cicada check-models
# ---------------------------------------------------------------------------


def test_check_models_command(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(BACKEND)
    monkeypatch.setenv("CICADA_DATABASE_URL", database_url)
    monkeypatch.setenv("CICADA_PUBLIC_ORIGIN", TEST_PUBLIC_ORIGIN)
    monkeypatch.setenv("CICADA_ENV", "dev")
    monkeypatch.setenv("CICADA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CICADA_MODELS_CONFIG", "config/models.fake.yaml")
    monkeypatch.setattr("cicada.bootstrap.MODULE_BUILDERS", [build])

    async def clean() -> None:
        db = Database(database_url)
        try:
            await truncate_all(db)
        finally:
            await db.dispose()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, clean()).result()

    result = CliRunner().invoke(app, ["check-models"])
    assert result.exit_code == 0, result.output
    assert "config/models.fake.yaml" in result.output
    assert "静态校验：通过" in result.output
    assert "embedding" in result.output
    assert "fake/fake-chat  ok" in result.output
