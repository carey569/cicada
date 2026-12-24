"""领域模块清单：``bootstrap.build_runtime`` 按这个顺序构建各领域模块。

由集成者维护。接入一个领域：在它的 ``cicada/<领域>/module.py`` 里实现
``build(ctx: BuildContext) -> DomainModule``，然后在下面 import 并加进列表。
被依赖的模块排在前面（例如 notifications → reminders → records → assistant），
后面的模块才能在构建时通过 ``ctx.exports`` 取到前面模块导出的用例。

示例::

    from cicada.notifications.module import build as build_notifications
    from cicada.records.module import build as build_records
from cicada.reminders.module import build as build_reminders

    MODULE_BUILDERS: list[ModuleBuilder] = [build_notifications, build_reminders]

说明文档见 ``docs/guides/2026-12-07-backend-module-integration.md``。
"""

from cicada.assistant.module import build as build_assistant
from cicada.evolution.module import build as build_evolution
from cicada.identity.module import build as build_identity
from cicada.memory.module import build as build_memory
from cicada.notifications.module import build as build_notifications
from cicada.platform.data_export import build as build_data_export
from cicada.platform.llm.module import build as build_llm
from cicada.platform.modules import ModuleBuilder
from cicada.records.module import build as build_records
from cicada.reminders.module import build as build_reminders

# identity 必须第一个：它的中间件包住其它模块的中间件和全部路由。
MODULE_BUILDERS: list[ModuleBuilder] = [
    build_identity,
    build_llm,
    build_notifications,
    build_reminders,
    build_records,
    build_memory,
    build_evolution,
    build_assistant,
    build_data_export,  # 必须最后：导出接口汇总前面全部模块的 data_export.dump
]
