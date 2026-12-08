"""启动时的模型检查（模型层详细设计 §10），也是 ``cicada check-models`` 的实现。

1. 静态校验在加载 ``models.yaml`` 时已经做完（失败时进程起不来）。
2. 远程检查（API、worker 启动时在后台进行，不阻塞启动；结果写入 ``ModelHealth``）：
   - 对话角色用到的 ``openai-completions`` provider：``GET {base_url}/models``，确认模型名在列表里；
   - 嵌入：实际请求一次 ``embed_query("ping")``，检查维度；
   - 语音 provider 不做远程检查（火山引擎没有模型列表接口；转写一次要花钱），记 ``unchecked``，
     第一次真实调用后更新。
3. 不健康的角色写告警日志；``GET /usage-stats`` 的 ``modelStatus`` 返回同样的结果。
"""

import asyncio
import contextlib
import logging
from collections import defaultdict

from cicada.platform.llm.errors import CapabilityError, LLMError, ProviderAuthError
from cicada.platform.llm.fake import FakeTranscriptionProvider
from cicada.platform.llm.health import HEALTHY_STATUSES, RoleHealth
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.types import CHAT_ROLES, CallContext, ChatRoleName
from cicada.platform.modules import CommandReport

logger = logging.getLogger(__name__)

CHECK_PURPOSE = "platform.check_models"


class ModelStartupCheck:
    """远程检查；实例本身就是 ``cli.check_models`` 的实现（``async () -> CommandReport``）。"""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router
        self._task: asyncio.Task[list[RoleHealth]] | None = None

    async def _check_chat(self) -> None:
        router, health = self._router, self._router.health
        by_provider: dict[str, list[ChatRoleName]] = defaultdict(list)
        for role in CHAT_ROLES:
            by_provider[router.chat(role).info.provider].append(role)
        for provider_name, roles in by_provider.items():
            provider = router.chat_provider(roles[0])
            try:
                available = await provider.list_models()
            except ProviderAuthError as err:
                for role in roles:
                    health.set(role, "auth_failed", err.message[:300])
                continue
            except LLMError as err:
                for role in roles:
                    health.set(role, "unreachable", err.message[:300])
                continue
            if available is None:
                continue
            for role in roles:
                model = router.chat(role).info.model
                if model in available:
                    health.set(role, "ok")
                else:
                    health.set(role, "model_missing", f"{provider_name} 的模型列表里没有 {model}")

    async def _check_embedding(self) -> None:
        try:
            await self._router.embedding().embed_query("ping", CallContext(purpose=CHECK_PURPOSE))
        except CapabilityError:
            pass  # 维度不符：EmbeddingModel 已经把状态记成 dimension_mismatch
        except LLMError as err:
            current = self._router.health.get("embedding")
            if current.status in ("ok", "unchecked"):
                self._router.health.set("embedding", "unreachable", err.message[:300])

    def _check_asr(self) -> None:
        if isinstance(self._router.asr_provider(), FakeTranscriptionProvider):
            self._router.health.set("asr", "ok")

    async def run(self) -> list[RoleHealth]:
        """执行远程检查，返回全部角色的状态；不健康的写告警日志。"""
        await self._check_chat()
        await self._check_embedding()
        self._check_asr()
        results = self._router.health.snapshot()
        for item in results:
            if item.status not in HEALTHY_STATUSES:
                logger.warning(
                    "模型检查：角色 %s（%s/%s）状态 %s %s",
                    item.role,
                    item.provider,
                    item.model,
                    item.status,
                    item.detail or "",
                )
        return results

    async def start_background(self) -> None:
        """启动钩子：在后台检查，不阻塞启动。"""
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run_logged())

    async def _run_logged(self) -> list[RoleHealth]:
        try:
            return await self.run()
        except Exception:
            logger.exception("模型远程检查出错")
            return []

    async def stop(self) -> None:
        """退出钩子：取消还没做完的检查。"""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def __call__(self) -> CommandReport:
        """``cicada check-models``：静态校验结果 + 远程检查结果；有不健康的角色时 ``ok=False``。"""
        router = self._router
        lines = [f"配置文件：{router.config_path or '（未知）'}", "静态校验：通过"]
        lines += [f"告警：{w}" for w in router.warnings]
        results = await self.run()
        for item in results:
            detail = f"  {item.detail}" if item.detail else ""
            lines.append(f"{item.role:<10}{item.provider}/{item.model}  {item.status}{detail}")
        ok = all(item.status in HEALTHY_STATUSES for item in results)
        return CommandReport(ok=ok, lines=lines)
