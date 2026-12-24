"""assistant 模块的组装：路由、错误码、导出、启动和退出钩子。

- 路由：``/conversations``（见 ``adapters/api/router.py``）。
- 导出（``ctx.exports`` 里模块名 ``assistant``）：``data_export.dump``——
  ``async () -> list[tuple[str, bytes]]``，把全部会话导出成 Markdown + JSON。
- 联网搜索：有 DeepSeek 的 API Key（``DEEPSEEK_API_KEY``，和对话模型同一个）时注册 ``web_search``，调用
  DeepSeek Search API；``CICADA_AGENT_WEB_SEARCH_ENABLED=false`` 可以关掉。
- 依赖（调用时才按名字查找，对构建顺序没有硬性要求）：``records`` 的 ``agent.search``、``agent.read``、
  ``agent.capture_text``；``reminders`` 的 ``create_reminder``、``update_reminder``、``cancel_reminder``、
  ``list_reminders``；模型网关 ``ctx.llm``（``agent`` 角色对话、``fast`` 角色生成标题）。
- 启动（API 进程）：把心跳超时的 running 轮次标为 ``failed / interrupted``；退出：最多等 30 秒让进行中的
  轮次结束，仍未结束的标为 ``failed / interrupted``。
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.assistant.adapters.api.errors import ERROR_CODES
from cicada.assistant.adapters.api.router import build_router
from cicada.assistant.adapters.db.uow import AssistantUnitOfWork
from cicada.assistant.adapters.deepseek_search import DEFAULT_URL, DeepSeekWebSearch
from cicada.assistant.adapters.llm.chat_model import RouterChatModel
from cicada.assistant.adapters.llm.codec import DataclassToolCodec
from cicada.assistant.adapters.llm.privacy import RouterPrivacyJudge
from cicada.assistant.adapters.llm.titles import RouterTitleGenerator
from cicada.assistant.adapters.lunar import BoraxLunarCalendar
from cicada.assistant.adapters.memory import GuidelinesAdapter, MemoryAdapter
from cicada.assistant.adapters.records import RecordsAdapter
from cicada.assistant.adapters.reminders import RemindersAdapter
from cicada.assistant.app.cancel_turn import CancelTurn
from cicada.assistant.app.conversations import (
    CreateConversation,
    GetConversation,
    ListConversations,
    ListTurns,
)
from cicada.assistant.app.core import register_core, register_web_search
from cicada.assistant.app.export_conversations import ExportConversations
from cicada.assistant.app.generate_title import GenerateTitle
from cicada.assistant.app.kernel.components import AgentComponents
from cicada.assistant.app.kernel.context import LoopSettings
from cicada.assistant.app.kernel.loop import AgentLoop
from cicada.assistant.app.ports import (
    ChatModel,
    Clock,
    ModelCatalog,
    PrivacyJudge,
    RecordSearch,
    RecordWriter,
    ReminderBook,
    TitleGenerator,
    UnitOfWork,
    WebSearch,
)
from cicada.assistant.app.resolve_approval import ResolveApproval
from cicada.assistant.app.run_turn import RunTurn
from cicada.assistant.app.session_log import SessionLog
from cicada.assistant.app.start_turn import StartTurn
from cicada.assistant.app.supervisor import TurnSupervisor
from cicada.assistant.app.tools.memory import (
    GuidelinesFragment,
    ProfileFragment,
    remember_tool,
    search_memories_tool,
)
from cicada.assistant.app.trace import GetConversationTrace, ReadConversationTurns
from cicada.platform.llm.router import ModelRouter
from cicada.platform.modules import BuildContext, DomainModule, ModuleBuilder

MODULE_NAME = "assistant"
EXPORT_DUMP = "data_export.dump"


class AssistantSettings(BaseSettings):
    """assistant 自己的配置（环境变量前缀 ``CICADA_AGENT_``）。"""

    model_config = SettingsConfigDict(
        env_prefix="CICADA_AGENT_", env_file=".env", extra="ignore", populate_by_name=True
    )

    max_steps: int = 20
    """一轮最多几次允许调用工具的请求。"""
    max_output_tokens: int = 8192
    """单步输出上限。"""
    history_budget_tokens: int = 64_000
    """上一轮输入超过它就截断历史。"""
    tool_result_max_chars: int = 8000
    tool_timeout_s: float = 15.0
    turn_timeout_s: float = 600.0
    """单轮总时长上限。"""
    turn_token_budget: int = 400_000
    """单轮累计 token 上限（防失控）。"""
    heartbeat_s: float = 30.0
    stale_after_s: float = 120.0
    """running 轮次心跳超过它视为进程中断留下的。"""
    shutdown_grace_s: float = 30.0
    ping_interval_s: float = 15.0
    """SSE 连接空闲时多久发一次 ``: ping``。"""
    web_search_enabled: bool = True
    """问答能否联网搜索（DeepSeek Search API）。"""
    deepseek_api_key: SecretStr | None = Field(default=None, validation_alias="DEEPSEEK_API_KEY")
    """DeepSeek 的 API Key（环境变量 ``DEEPSEEK_API_KEY``，和对话模型同一个）；没有就不开联网搜索。"""
    web_search_url: str = DEFAULT_URL

    def web_search_key(self) -> str | None:
        """开启联网搜索且有 API Key 时返回去掉空白的 Key，否则 None。"""
        if not self.web_search_enabled or self.deepseek_api_key is None:
            return None
        return self.deepseek_api_key.get_secret_value().strip() or None


@dataclass(frozen=True)
class AssistantParts:
    """组装好的对象（测试里用 ``make_builder(on_build=...)`` 拿到）。"""

    components: AgentComponents
    supervisor: TurnSupervisor
    start_turn: StartTurn
    run_turn: RunTurn
    cancel_turn: CancelTurn
    export: ExportConversations
    generate_title: GenerateTitle
    loop_settings: LoopSettings
    uow: Callable[[], UnitOfWork]
    chat_model: ChatModel
    catalog: ModelCatalog
    router: ModelRouter


def _model_router(ctx: BuildContext) -> ModelRouter:
    if isinstance(ctx.llm, ModelRouter):
        return ctx.llm
    exported = ctx.exports.get("llm", "router")
    if isinstance(exported, ModelRouter):
        return exported
    raise RuntimeError("assistant 需要模型网关（BuildContext.llm）")


def make_builder(
    *,
    settings: AssistantSettings | None = None,
    clock: Clock | None = None,
    chat_model: ChatModel | None = None,
    catalog: ModelCatalog | None = None,
    titles: TitleGenerator | None = None,
    record_search: RecordSearch | None = None,
    record_writer: RecordWriter | None = None,
    reminder_book: ReminderBook | None = None,
    web_search: WebSearch | None = None,
    privacy_judge: PrivacyJudge | None = None,
    on_build: Callable[[AssistantParts], None] | None = None,
) -> ModuleBuilder:
    """返回 ``build`` 函数；测试可以替换时钟、模型、跨领域端口，并通过 ``on_build`` 拿到内部对象。"""

    def build(ctx: BuildContext) -> DomainModule:
        cfg = settings or AssistantSettings()
        clk = clock or ctx.clock
        router = _model_router(ctx)

        def uow() -> UnitOfWork:
            return AssistantUnitOfWork(ctx.database.session_factory)

        router_model = RouterChatModel(router)
        model: ChatModel = chat_model or router_model
        model_catalog: ModelCatalog = catalog or router_model
        records = RecordsAdapter(ctx.exports)
        searcher: RecordSearch = record_search or records
        writer: RecordWriter = record_writer or records
        book: ReminderBook = reminder_book or RemindersAdapter(ctx.exports)
        codec = DataclassToolCodec()
        loop_settings = LoopSettings(
            max_steps=cfg.max_steps,
            max_output_tokens=cfg.max_output_tokens,
            tool_timeout_s=cfg.tool_timeout_s,
            tool_result_max_chars=cfg.tool_result_max_chars,
            turn_token_budget=cfg.turn_token_budget,
        )

        components = AgentComponents.empty()
        loop = AgentLoop(model, SessionLog(uow), components, codec, loop_settings)
        run_turn = RunTurn(
            uow,
            loop,
            components,
            clk,
            record_search=searcher,
            turn_timeout_s=cfg.turn_timeout_s,
        )
        supervisor = TurnSupervisor(
            run_turn,
            uow,
            clk,
            heartbeat_s=cfg.heartbeat_s,
            shutdown_grace_s=cfg.shutdown_grace_s,
        )
        generate_title = GenerateTitle(uow, titles or RouterTitleGenerator(router), clk)
        register_core(
            components,
            record_search=searcher,
            record_writer=writer,
            reminder_book=book,
            uow=uow,
            events=ctx.events,
            clock=clk,
            generate_title=generate_title,
            background=supervisor,
            turn_token_budget=cfg.turn_token_budget,
            lunar=BoraxLunarCalendar(),
        )
        searcher_web = web_search
        key = cfg.web_search_key()
        if searcher_web is None and key is not None:
            searcher_web = DeepSeekWebSearch(key, url=cfg.web_search_url)
        if searcher_web is not None:
            register_web_search(
                components,
                search=searcher_web,
                privacy=privacy_judge or RouterPrivacyJudge(router),
            )
        # Phase 1：注册记忆检索 / 固定记忆工具、画像与准则系统提示片段，然后冻结。
        memory_adapter = MemoryAdapter(ctx.exports)
        guidelines_adapter = GuidelinesAdapter(ctx.exports)
        components.register_tool(search_memories_tool(memory_adapter))
        components.register_tool(remember_tool(memory_adapter))
        components.register_fragment(ProfileFragment(memory_adapter))
        components.register_fragment(GuidelinesFragment(guidelines_adapter))
        components.freeze(codec)
        turn_reader = ReadConversationTurns(uow)
        get_trace = GetConversationTrace(uow)

        start_turn = StartTurn(
            uow,
            components,
            model_catalog,
            ctx.settings_store,
            clk,
            history_budget_tokens=cfg.history_budget_tokens,
            stale_after=timedelta(seconds=cfg.stale_after_s),
        )
        cancel_turn = CancelTurn(uow, supervisor, clk)
        export = ExportConversations(uow, ctx.settings_store, clk)

        async def reclaim_stale_turns() -> None:
            now = clk.now()
            async with uow() as tx:
                await tx.turns.reclaim_stale(now - timedelta(seconds=cfg.stale_after_s), now)
                await tx.commit()

        if on_build is not None:
            on_build(
                AssistantParts(
                    components=components,
                    supervisor=supervisor,
                    start_turn=start_turn,
                    run_turn=run_turn,
                    cancel_turn=cancel_turn,
                    export=export,
                    generate_title=generate_title,
                    loop_settings=loop_settings,
                    uow=uow,
                    chat_model=model,
                    catalog=model_catalog,
                    router=router,
                )
            )
        return DomainModule(
            name=MODULE_NAME,
            routers=[
                build_router(
                    create=CreateConversation(uow, model_catalog, clk),
                    list_conversations=ListConversations(uow),
                    get_conversation=GetConversation(uow, approvals=supervisor),
                    list_turns=ListTurns(uow),
                    get_trace=get_trace,
                    start_turn=start_turn,
                    supervisor=supervisor,
                    cancel_turn=cancel_turn,
                    resolve_approval=ResolveApproval(supervisor),
                    ping_interval_s=cfg.ping_interval_s,
                )
            ],
            error_codes=ERROR_CODES,
            exports={
                EXPORT_DUMP: export,
                "turns_after": turn_reader.turns_after,
                "turn_pair": turn_reader.turn_pair,
                "recent_conversations_digest": turn_reader.recent_conversations_digest,
            },
            on_startup=[reclaim_stale_turns] if ctx.process == "api" else [],
            on_shutdown=[supervisor.shutdown] if ctx.process == "api" else [],
        )

    return build


def build(ctx: BuildContext) -> DomainModule:
    """``MODULE_BUILDERS`` 用的构建函数。"""
    return make_builder()(ctx)
