"""模型层接入组合根：``GET /usage-stats`` 路由、``cicada check-models``、启动时的远程检查，
以及导出 ``ModelRouter``（模块名 ``llm``，导出名 ``router``）。

``ModelRouter`` 由组合根（``bootstrap.build_runtime``）创建并放进 ``ctx.llm``，进程退出时由组合根
``aclose()``。组合根还没接入时（``ctx.llm`` 为 None），这里按 ``ctx.settings.models_config`` 自己
创建一个，并在退出时关闭。
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.platform.llm.api import build_usage_router
from cicada.platform.llm.router import ModelRouter, load_model_router
from cicada.platform.llm.startup import ModelStartupCheck
from cicada.platform.llm.usage import UsageStatsReader, UsageStatsService
from cicada.platform.modules import CLI_CHECK_MODELS, BuildContext, DomainModule, LifecycleHook

MODULE_NAME = "llm"
EXPORT_ROUTER = "router"
"""``ctx.exports.require("llm", "router", ModelRouter)``。"""


class LlmSettings(BaseSettings):
    """模型层自己的配置（``CICADA_LLM_*``）；模型配置文件路径在平台配置 ``CICADA_MODELS_CONFIG``。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_LLM_", env_file=".env", extra="ignore")

    startup_check: bool = True
    """API、worker 启动时是否在后台做远程检查（``/models`` 和一次嵌入请求）。"""


def build(ctx: BuildContext) -> DomainModule:
    """组装模型层模块。

    Raises:
        ModelsConfigError: 自己创建 ``ModelRouter`` 时配置不正确。
    """
    settings = LlmSettings()
    on_startup: list[LifecycleHook] = []
    on_shutdown: list[LifecycleHook] = []
    if isinstance(ctx.llm, ModelRouter):
        router = ctx.llm
    else:
        router = load_model_router(
            ctx.settings.models_config,
            session_factory=ctx.database.session_factory,
            clock=ctx.clock,
        )
        on_shutdown.append(router.aclose)
    checker = ModelStartupCheck(router)
    if ctx.process in ("api", "worker") and settings.startup_check:
        on_startup.append(checker.start_background)
        on_shutdown.append(checker.stop)  # 退出钩子逆序执行：先停检查，再关连接
    service = UsageStatsService(
        UsageStatsReader(ctx.database.session_factory),
        currency=router.config.pricing.currency,
        now=ctx.clock.now,
        timezone_name=ctx.settings_store.timezone_name,
    )
    return DomainModule(
        name=MODULE_NAME,
        routers=[build_usage_router(service, router.health)],
        exports={EXPORT_ROUTER: router, CLI_CHECK_MODELS: checker},
        on_startup=on_startup,
        on_shutdown=on_shutdown,
    )
