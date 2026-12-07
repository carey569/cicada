"""组件注册入口（详细设计 §4.5）：工具、钩子、提示片段、上下文提供者。

组合根里组装::

    components = AgentComponents.empty()
    register_core(components, ...)
    # Phase 1 以后在这里加一行，循环代码不动：
    # memory.register(components, ...)       # profile 片段、memory_recall 提供者、remember 工具、抽取钩子
    # evolution.register(components, ...)    # guidelines 片段、反馈钩子
    components.freeze(codec)

冻结之后运行期不能再增减；工具集合在进程生命周期内不变，保证前缀缓存稳定。
"""

from dataclasses import dataclass, field

from .hooks import AgentHook, HookChain
from .prompt import ContextProvider, PromptFragment
from .tools import ToolCodec, ToolRegistry, ToolSpec


@dataclass
class AgentComponents:
    """agent 的可插拔部件。"""

    tools: ToolRegistry = field(default_factory=ToolRegistry)
    hooks: list[AgentHook] = field(default_factory=list)
    fragments: list[PromptFragment] = field(default_factory=list)
    context_providers: list[ContextProvider] = field(default_factory=list)
    _frozen: bool = False

    @classmethod
    def empty(cls) -> "AgentComponents":
        """空的注册表。"""
        return cls()

    def _check(self) -> None:
        if self._frozen:
            raise ValueError("agent 组件已经冻结，运行期不能再增减")

    def register_tool(self, spec: ToolSpec) -> None:
        """注册工具（名字重复直接报错）。"""
        self._check()
        self.tools.register(spec)

    def register_hook(self, hook: AgentHook) -> None:
        """注册钩子（名字重复直接报错）。"""
        self._check()
        if any(h.name == hook.name for h in self.hooks):
            raise ValueError(f"钩子名重复：{hook.name}")
        self.hooks.append(hook)

    def register_fragment(self, fragment: PromptFragment) -> None:
        """注册系统提示片段（key 重复直接报错）。"""
        self._check()
        if any(f.key == fragment.key for f in self.fragments):
            raise ValueError(f"提示片段重复：{fragment.key}")
        self.fragments.append(fragment)

    def register_context(self, provider: ContextProvider) -> None:
        """注册上下文提供者（key 重复直接报错）。"""
        self._check()
        if any(p.key == provider.key for p in self.context_providers):
            raise ValueError(f"上下文提供者重复：{provider.key}")
        self.context_providers.append(provider)

    def freeze(self, codec: ToolCodec) -> None:
        """冻结：生成工具定义、计算摘要。"""
        self.tools.freeze(codec)
        self._frozen = True

    @property
    def frozen(self) -> bool:
        """是否已冻结。"""
        return self._frozen

    def hook_chain(self) -> HookChain:
        """按 order 排好的钩子链。"""
        return HookChain(self.hooks)
