"""用例：记录显式反馈（``POST /feedback``）与每轮结束后识别纠正 / 指令（``evolution.detect_feedback``）。"""

import logging
from dataclasses import dataclass

from ..domain.model import (
    Feedback,
    FeedbackDetector,
    FeedbackKind,
    FeedbackSignal,
    FeedbackTargetType,
    GuidelineScope,
    GuidelineSource,
    looks_like_feedback_candidate,
    should_auto_activate_instruction,
)
from .guidelines import CreateGuideline, CreateGuidelineCommand
from .ports import (
    Clock,
    ConversationSource,
    FeedbackClassifier,
    MemoryBridge,
    UnitOfWorkFactory,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecordFeedbackCommand:
    """前端提交的一条 👍 / 👎 反馈。"""

    target_type: FeedbackTargetType
    target_id: str
    value: int
    comment: str | None = None


class RecordFeedback:
    """保存显式 👍 / 👎 反馈并写事件日志。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: RecordFeedbackCommand) -> Feedback:
        """执行。"""
        now = self._clock.now()
        fb = Feedback.thumb(
            target_type=cmd.target_type,
            target_id=cmd.target_id,
            value=cmd.value,
            comment=cmd.comment,
            now=now,
        )
        async with self._uow() as uow:
            added = await uow.feedback.add(fb)
            assert added.id is not None  # noqa: S101
            await uow.events.append(
                "evolution.feedback.recorded",
                "feedback",
                str(added.id),
                {
                    "targetType": added.target_type.value,
                    "targetId": added.target_id,
                    "kind": added.kind.value,
                    "value": added.value,
                },
            )
            await uow.commit()
        return added


class DetectFeedback:
    """任务 ``evolution.detect_feedback``：规则初筛 + ``fast`` 分类，把事实纠正写固定记忆、指令建准则。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        conversations: ConversationSource,
        classifier: FeedbackClassifier,
        memory: MemoryBridge,
        create_guideline: CreateGuideline,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._conversations = conversations
        self._classifier = classifier
        self._memory = memory
        self._create_guideline = create_guideline
        self._clock = clock

    async def __call__(self, conversation_id: int, turn_id: int) -> str:
        """执行检测；返回分类结果（skipped / none / praise / correction_fact / correction_behavior / instruction）。"""
        pair = await self._conversations.turn_pair(conversation_id, turn_id)
        if pair is None or not pair.previous_answer:
            return "skipped"
        if not looks_like_feedback_candidate(pair.user_text):
            return "skipped"

        classified = await self._classifier.classify(
            assistant_answer=pair.previous_answer,
            user_message=pair.user_text,
        )
        kind = classified.kind.strip().lower()
        if kind in ("none", "praise") or not classified.statement:
            return kind

        now = self._clock.now()
        statement = classified.statement.strip()
        target_id = pair.previous_turn_id or pair.turn_id

        if kind == "correction_fact":
            fb = Feedback(
                id=None,
                target_type=FeedbackTargetType.MESSAGE,
                target_id=target_id,
                kind=FeedbackKind.CORRECTION,
                value=-1,
                comment=statement,
                signal=FeedbackSignal.EXPLICIT,
                detected_by=FeedbackDetector.LLM,
                context={
                    "conversationId": pair.conversation_id,
                    "turnId": pair.turn_id,
                    "userText": pair.user_text,
                    "confidence": classified.confidence,
                },
                handled_at=now,
                created_at=now,
            )
            async with self._uow() as uow:
                added_fb = await uow.feedback.add(fb)
                await uow.commit()
            await self._memory.remember_fact(
                statement,
                source_type="message",
                source_id=pair.turn_id,
                quote=pair.user_text[:60],
            )
            logger.info("识别到事实纠正 feedback=%s，已写入固定记忆", added_fb.id)
            return "correction_fact"

        if kind == "instruction":
            auto_activate = should_auto_activate_instruction(pair.user_text, classified.confidence)
            fb = Feedback(
                id=None,
                target_type=FeedbackTargetType.MESSAGE,
                target_id=target_id,
                kind=FeedbackKind.INSTRUCTION,
                value=0,
                comment=statement,
                signal=FeedbackSignal.EXPLICIT,
                detected_by=FeedbackDetector.LLM,
                context={
                    "conversationId": pair.conversation_id,
                    "turnId": pair.turn_id,
                    "userText": pair.user_text,
                    "scope": classified.scope,
                    "confidence": classified.confidence,
                },
                handled_at=now,
                created_at=now,
            )
            async with self._uow() as uow:
                added_fb = await uow.feedback.add(fb)
                await uow.commit()
            scope = _parse_scope(classified.scope)
            await self._create_guideline(
                CreateGuidelineCommand(
                    scope=scope,
                    content=statement,
                    source=GuidelineSource.USER_INSTRUCTION,
                    active=auto_activate,
                    reason=f"从对话指令识别：「{pair.user_text[:40]}」",
                    evidence=[{"type": "feedback", "id": str(added_fb.id or "")}],
                )
            )
            return "instruction"

        if kind == "correction_behavior":
            fb = Feedback(
                id=None,
                target_type=FeedbackTargetType.MESSAGE,
                target_id=target_id,
                kind=FeedbackKind.CORRECTION,
                value=-1,
                comment=statement,
                signal=FeedbackSignal.EXPLICIT,
                detected_by=FeedbackDetector.LLM,
                context={
                    "conversationId": pair.conversation_id,
                    "turnId": pair.turn_id,
                    "userText": pair.user_text,
                },
                handled_at=None,
                created_at=now,
            )
            async with self._uow() as uow:
                await uow.feedback.add(fb)
                await uow.commit()
            return "correction_behavior"

        return "none"


def _parse_scope(raw: str | None) -> GuidelineScope:
    if not raw:
        return GuidelineScope.CHAT
    try:
        return GuidelineScope(raw.strip().lower())
    except ValueError:
        return GuidelineScope.CHAT
