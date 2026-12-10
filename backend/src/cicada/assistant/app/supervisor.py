"""``TurnSupervisor``：在后台运行轮次、广播事件（详细设计 §7.2），纯 asyncio，在 API 进程内。

- 用 ``asyncio.create_task`` 在后台运行 ``RunTurn``，与 HTTP 连接解耦：客户端断开（手机锁屏、切网络）
  只是订阅者离开，本轮继续跑完并写入日志，用户回到对话页时从会话详情看到完整回答。
- 每个轮次一个广播器：订阅者拿到一个队列；订阅者断开后，后续事件对它直接丢弃。
- 后台任务每隔 ``heartbeat_s`` 秒更新一次 ``turns.heartbeat_at``（每一步开始时也会更新）。
- 「停止」：标记 ``cancel_requested`` 后取消任务；已经进入收尾的不再取消（收尾以数据库状态为准）。
- 进程退出：最多等 ``shutdown_grace_s`` 秒让进行中的轮次结束，仍未结束的取消，按 ``failed / interrupted`` 收尾。
- 确认：工具调用等用户确认时，确认接口经这里找到那一轮的 ``ApprovalGate``；会话详情也从这里取还在等待的确认。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ..domain.model import ConversationId, TurnId
from .kernel.approvals import PendingApproval
from .kernel.events import TERMINAL_EVENTS, AgentEvent, TurnFailed
from .ports import Clock, UnitOfWorkFactory
from .run_turn import RunTurn, TurnControl
from .start_turn import StartedTurn

logger = logging.getLogger(__name__)


class Subscription:
    """一个订阅者（一条 SSE 连接）。"""

    def __init__(self, on_close: Callable[["Subscription"], None]) -> None:
        self._queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self._on_close = on_close
        self.closed = False

    def put(self, event: AgentEvent) -> None:
        """广播器调用。"""
        if not self.closed:
            self._queue.put_nowait(event)

    async def get(self) -> AgentEvent:
        """等下一条事件。"""
        return await self._queue.get()

    def close(self) -> None:
        """断开：之后的事件丢弃（可以重复调用）。"""
        if not self.closed:
            self.closed = True
            self._on_close(self)


@dataclass
class _TurnRun:
    conversation_id: ConversationId
    control: TurnControl = field(default_factory=TurnControl)
    subscribers: set[Subscription] = field(default_factory=set)
    task: "asyncio.Task[None] | None" = None
    terminal_sent: bool = False

    def publish(self, event: AgentEvent) -> None:
        if isinstance(event, TERMINAL_EVENTS):
            self.terminal_sent = True
        for subscriber in list(self.subscribers):
            subscriber.put(event)

    def subscribe(self) -> Subscription:
        subscription = Subscription(self.subscribers.discard)
        self.subscribers.add(subscription)
        return subscription


class TurnSupervisor:
    """后台运行轮次；同时实现 ``BackgroundTasks``（标题生成等小任务）。"""

    def __init__(
        self,
        run_turn: RunTurn,
        uow: UnitOfWorkFactory,
        clock: Clock,
        *,
        heartbeat_s: float = 30.0,
        shutdown_grace_s: float = 30.0,
        cancel_wait_s: float = 5.0,
    ) -> None:
        self._run_turn = run_turn
        self._uow = uow
        self._clock = clock
        self._heartbeat_s = heartbeat_s
        self._grace = shutdown_grace_s
        self._cancel_wait = cancel_wait_s
        self._runs: dict[TurnId, _TurnRun] = {}
        self._background: set[asyncio.Task[None]] = set()

    # ---- 轮次 ----

    def launch(self, started: StartedTurn) -> Subscription:
        """在后台运行一轮，返回第一个订阅者（订阅先于任务开始，不会漏事件）。"""
        run = _TurnRun(started.turn.conversation_id)
        subscription = run.subscribe()
        self._runs[started.turn_id] = run
        run.task = asyncio.create_task(self._drive(started, run), name=f"turn-{started.turn_id}")
        return subscription

    def is_running(self, turn_id: TurnId) -> bool:
        """这个进程里是否正在运行这一轮。"""
        run = self._runs.get(turn_id)
        return run is not None and run.task is not None and not run.task.done()

    async def _drive(self, started: StartedTurn, run: _TurnRun) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(started.turn_id))
        try:
            await self._run_turn(started, run.publish, run.control)
        except asyncio.CancelledError:
            logger.info("轮次 %s 随进程退出中断", started.turn_id)
        except Exception:
            logger.exception("轮次 %s 的后台任务出错", started.turn_id)
        finally:
            heartbeat.cancel()
            if not run.terminal_sent:
                run.publish(TurnFailed(code="INTERNAL", message="服务器内部错误"))
            self._runs.pop(started.turn_id, None)

    async def _heartbeat(self, turn_id: TurnId) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_s)
            try:
                async with self._uow() as uow:
                    await uow.turns.heartbeat(turn_id, self._clock.now())
                    await uow.commit()
            except Exception:
                logger.warning("更新轮次 %s 的心跳失败", turn_id, exc_info=True)

    async def cancel(self, turn_id: TurnId) -> bool:
        """停止这个进程里正在运行的一轮，等它收尾（最多 ``cancel_wait_s`` 秒）。返回是否找到了它。"""
        run = self._runs.get(turn_id)
        if run is None or run.task is None or run.task.done():
            return False
        run.control.cancel_requested = True
        if not run.control.finishing:
            run.task.cancel()
        await asyncio.wait({run.task}, timeout=self._cancel_wait)
        return True

    def resolve_approval(
        self, conversation_id: ConversationId, turn_id: TurnId, call_id: str, allow: bool
    ) -> bool:
        """用户对一条确认点了「允许 / 不允许」；找不到（不在运行、已处理、已超时）时返回 False。"""
        run = self._runs.get(turn_id)
        if run is None or run.conversation_id != conversation_id:
            return False
        return run.control.approvals.resolve(call_id, allow)

    def pending_approvals(self, turn_id: TurnId) -> list[PendingApproval]:
        """这一轮还在等用户回应的确认。"""
        run = self._runs.get(turn_id)
        return [] if run is None else run.control.approvals.pending()

    async def wait(self, turn_id: TurnId) -> None:
        """等某一轮跑完（测试和排查用）。"""
        run = self._runs.get(turn_id)
        if run is not None and run.task is not None:
            await asyncio.wait({run.task})

    # ---- 后台小任务 ----

    def spawn(self, name: str, factory: Callable[[], Awaitable[None]]) -> None:
        """启动一个后台任务；出错只记日志。"""

        async def guarded() -> None:
            try:
                await factory()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("后台任务 %s 失败", name, exc_info=True)

        task = asyncio.create_task(guarded(), name=name)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def drain(self) -> None:
        """等全部轮次和后台小任务结束（测试用）。"""
        while self._runs or self._background:
            tasks = [r.task for r in self._runs.values() if r.task is not None]
            tasks += list(self._background)
            if not tasks:
                break
            await asyncio.wait(tasks)

    # ---- 进程退出 ----

    async def shutdown(self) -> None:
        """最多等 ``shutdown_grace_s`` 秒；仍未结束的轮次取消并标为 ``failed / interrupted``。"""
        tasks = [r.task for r in self._runs.values() if r.task is not None and not r.task.done()]
        if tasks:
            logger.info("等待 %s 个进行中的轮次结束", len(tasks))
            _, pending = await asyncio.wait(tasks, timeout=self._grace)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=5)
        background = list(self._background)
        if background:
            _, pending_bg = await asyncio.wait(background, timeout=5)
            for task in pending_bg:
                task.cancel()
