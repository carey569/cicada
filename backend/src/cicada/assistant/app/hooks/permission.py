"""``PermissionHook``（order 10）：``READ``、``WRITE_OWN`` 放行；``HIGH_RISK`` 拒绝。"""

from ..kernel.context import TurnContext
from ..kernel.hooks import AgentHook, PreparedCall, ToolDecision
from ..kernel.tools import ToolPermission

DENIED_REASON = "此操作需要用户批准，当前版本不支持"


class PermissionHook(AgentHook):
    """按工具的权限级别放行或拒绝；``ask`` 留给 Phase 4。"""

    name = "permission"
    order = 10

    async def before_tool(self, turn: TurnContext, call: PreparedCall) -> ToolDecision:
        """高风险工具一律拒绝。"""
        if call.spec is not None and call.spec.permission is ToolPermission.HIGH_RISK:
            return ToolDecision.deny(DENIED_REASON)
        return ToolDecision.allow()
