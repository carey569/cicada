"""Phase 0 的核心组件：8 个工具、5 个默认钩子、``base`` 提示片段、``clock`` 上下文提供者；
以及可选的联网搜索（配置了搜索服务时注册）。

工具的注册顺序就是发给模型的顺序（前缀缓存要求固定），改顺序等于改工具定义。
"""

from .generate_title import GenerateTitle
from .hooks.event_log import EventLogHook
from .hooks.heartbeat import HeartbeatHook
from .hooks.permission import PermissionHook
from .hooks.privacy import PrivacyGuardHook
from .hooks.title import TitleHook
from .hooks.usage import UsageHook
from .kernel.components import AgentComponents
from .ports import (
    BackgroundTasks,
    Clock,
    EventLog,
    LunarCalendar,
    PrivacyJudge,
    RecordSearch,
    RecordWriter,
    ReminderBook,
    UnitOfWorkFactory,
    WebSearch,
)
from .prompts import BaseFragment, ClockProvider
from .tools.records import (
    get_record_tool,
    save_record_tool,
    search_records_tool,
    update_record_tool,
)
from .tools.reminders import (
    cancel_reminder_tool,
    create_reminder_tool,
    list_reminders_tool,
    update_reminder_tool,
)
from .tools.web import WebSearchFragment, web_search_tool

TOOL_ORDER = (
    "search_records",
    "get_record",
    "list_reminders",
    "save_record",
    "update_record",
    "create_reminder",
    "update_reminder",
    "cancel_reminder",
)


def register_core(
    components: AgentComponents,
    *,
    record_search: RecordSearch,
    record_writer: RecordWriter,
    reminder_book: ReminderBook,
    uow: UnitOfWorkFactory,
    events: EventLog,
    clock: Clock,
    generate_title: GenerateTitle,
    background: BackgroundTasks,
    turn_token_budget: int,
    lunar: LunarCalendar | None = None,
) -> None:
    """注册 Phase 0 的全部核心组件。"""
    components.register_tool(search_records_tool(record_search))
    components.register_tool(get_record_tool(record_search))
    components.register_tool(list_reminders_tool(reminder_book))
    components.register_tool(save_record_tool(record_writer))
    components.register_tool(update_record_tool(record_writer))
    components.register_tool(create_reminder_tool(reminder_book))
    components.register_tool(update_reminder_tool(reminder_book))
    components.register_tool(cancel_reminder_tool(reminder_book))

    components.register_hook(HeartbeatHook(uow, clock))
    components.register_hook(PermissionHook())
    components.register_hook(UsageHook(turn_token_budget))
    components.register_hook(EventLogHook(events))
    components.register_hook(TitleHook(generate_title, background))

    components.register_fragment(BaseFragment())
    components.register_context(ClockProvider(lunar))


def register_web_search(
    components: AgentComponents, *, search: WebSearch, privacy: PrivacyJudge
) -> None:
    """注册联网搜索：``web_search`` 工具（排在核心工具之后）、提示片段 ``web_search``，以及搜索词里有
    个人信息时请用户确认的 ``PrivacyGuardHook``。"""
    components.register_tool(web_search_tool(search))
    components.register_fragment(WebSearchFragment())
    components.register_hook(PrivacyGuardHook(privacy))
