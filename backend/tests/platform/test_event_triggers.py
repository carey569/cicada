"""平台层事件 → 任务触发注册表的单元测试。"""

from datetime import timedelta

from cicada.platform.events import EventJobTrigger, EventTriggerRegistry


def test_event_trigger_registry_matches_by_event_type() -> None:
    """只返回匹配事件类型的触发器，保持登记顺序。"""
    t1 = EventJobTrigger(
        event_type="records.record.processed",
        job_type="memory.extract_record",
        payload_builder=lambda _st, sid, _data: {"record_id": sid},
        dedupe_key_builder=lambda _st, sid, _data: f"record:{sid}",
    )
    t2 = EventJobTrigger(
        event_type="assistant.turn.completed",
        job_type="memory.extract_conversation",
        payload_builder=lambda _st, _sid, data: {"conversation_id": str(data["conversationId"])},
        dedupe_key_builder=lambda _st, _sid, data: f"conversation:{data['conversationId']}",
        delay=timedelta(minutes=10),
        defer_on_conflict=True,
    )
    t3 = EventJobTrigger(
        event_type="assistant.turn.completed",
        job_type="evolution.detect_feedback",
        payload_builder=lambda _st, sid, data: {
            "turn_id": sid,
            "conversation_id": str(data["conversationId"]),
        },
        dedupe_key_builder=lambda _st, sid, _data: f"turn:{sid}",
    )
    registry = EventTriggerRegistry([t1, t2, t3])

    assert registry.for_event("records.record.processed") == (t1,)
    assert registry.for_event("assistant.turn.completed") == (t2, t3)
    assert registry.for_event("unknown.event.happened") == ()
