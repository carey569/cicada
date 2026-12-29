"""``ToolCodec``：生成的 JSON Schema 与详细设计 §5.2 写出的契约一致（§11 用例 16），参数校验。"""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from cicada.assistant.adapters.llm.codec import DataclassToolCodec, parse_arguments
from cicada.assistant.app.core import TOOL_ORDER
from cicada.assistant.app.kernel.tools import OMITTED, ToolArgumentError
from cicada.assistant.app.tools.records import (
    SaveRecordArgs,
    SearchRecordsArgs,
    UpdateRecordArgs,
)
from cicada.assistant.app.tools.reminders import CreateReminderArgs, UpdateReminderArgs
from tests.assistant.fakes import Harness

DURATION_PATTERN = r"^P(\d+W)?(\d+D)?(T(\d+H)?(\d+M)?)?$"
CONTRACT: dict[str, dict[str, object]] = {
    "search_records": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "检索词：关键词或一句话",
            },
            "kinds": {
                "type": "array",
                "items": {"type": "string", "enum": ["text", "audio", "link", "image", "file"]},
                "description": "只查这些类型；不填表示全部",
            },
            "since": {
                "type": "string",
                "format": "date-time",
                "description": "只查这个时间之后的记录，带时区的 ISO 8601",
            },
            "until": {
                "type": "string",
                "format": "date-time",
                "description": "只查这个时间之前的记录，带时区的 ISO 8601",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 20,
                "default": 8,
                "description": "最多返回几条",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    "get_record": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": "^[0-9]+$", "description": "记录 id"},
            "offset": {
                "type": "integer",
                "minimum": 0,
                "default": 0,
                "description": "从正文第几个字开始读",
            },
        },
        "required": ["id"],
        "additionalProperties": False,
    },
    "list_reminders": {
        "type": "object",
        "properties": {
            "status": {
                "type": "string",
                "enum": ["open", "done", "cancelled", "all"],
                "default": "open",
                "description": "open 表示还没完成的（包括已经响过、还没点完成的）",
            },
            "start": {
                "type": "string",
                "format": "date-time",
                "description": "只列这个时间之后触发的",
            },
            "end": {
                "type": "string",
                "format": "date-time",
                "description": "只列这个时间之前触发的",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
        },
        "additionalProperties": False,
    },
    "save_record": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "minLength": 1,
                "maxLength": 20000,
                "description": "要保存的内容，保留用户提供的事实，不要改写",
            },
            "tags": {"type": "array", "items": {"type": "string", "maxLength": 20}, "maxItems": 5},
        },
        "required": ["text"],
        "additionalProperties": False,
    },
    "update_record": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": "^[0-9]+$", "description": "记录 id"},
            "append_note": {
                "type": "string",
                "minLength": 1,
                "maxLength": 20000,
                "description": (
                    "追加到记录附言的补充内容（不改原文，会重新建立检索索引），"
                    "保留用户给出的事实，不要改写"
                ),
            },
            "title": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "新的标题（不填不改）",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string", "maxLength": 20},
                "maxItems": 10,
                "description": "新的完整标签列表（替换原有标签；传空数组表示清空）",
            },
        },
        "required": ["id"],
        "additionalProperties": False,
    },
    "create_reminder": {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "minLength": 1,
                "maxLength": 100,
                "description": "提醒内容，简短",
            },
            "fire_at": {
                "type": "string",
                "format": "date-time",
                "description": "第一次提醒的时间，带时区偏移，如 2026-12-08T09:00:00+08:00",
            },
            "rrule": {
                "type": "string",
                "maxLength": 200,
                "description": (
                    "重复规则（RFC 5545，不带 RRULE: 前缀），如 FREQ=WEEKLY;BYDAY=MO；"
                    "农历加 RSCALE=CHINESE，如 FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2；"
                    "不重复就不填"
                ),
            },
            "note": {"type": "string", "maxLength": 500, "description": "补充说明"},
            "advance": {
                "type": "array",
                "items": {"type": "string", "pattern": DURATION_PATTERN},
                "maxItems": 5,
                "description": (
                    "提前提醒：每次正式提醒之前再各提醒一次，ISO 8601 时长，"
                    '如 ["P30D", "P7D"]（提前一个月写 P30D）、["PT2H"]；不需要就不填'
                ),
            },
        },
        "required": ["title", "fire_at"],
        "additionalProperties": False,
    },
    "update_reminder": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": "^[0-9]+$"},
            "title": {"type": "string", "minLength": 1, "maxLength": 100},
            "fire_at": {
                "type": "string",
                "format": "date-time",
                "description": "新的下一次提醒时间，带时区偏移",
            },
            "rrule": {
                "type": ["string", "null"],
                "maxLength": 200,
                "description": "新的重复规则；传 null 表示改为不重复",
            },
            "note": {"type": ["string", "null"], "maxLength": 500},
            "advance": {
                "type": ["array", "null"],
                "items": {"type": "string", "pattern": DURATION_PATTERN},
                "maxItems": 5,
                "description": "新的提前提醒（ISO 8601 时长）；传 [] 或 null 表示去掉提前提醒",
            },
        },
        "required": ["id"],
        "additionalProperties": False,
    },
    "cancel_reminder": {
        "type": "object",
        "properties": {"id": {"type": "string", "pattern": "^[0-9]+$"}},
        "required": ["id"],
        "additionalProperties": False,
    },
}


def test_tool_definitions_match_contract() -> None:
    harness = Harness()
    definitions = harness.components.tools.definitions
    assert [d.name for d in definitions] == list(TOOL_ORDER)
    for definition in definitions:
        assert definition.parameters == CONTRACT[definition.name], definition.name
        assert definition.description


def test_tools_digest_is_stable() -> None:
    assert Harness().components.tools.digest == Harness().components.tools.digest
    # 键顺序也固定（前缀缓存）
    first = json.dumps([d.parameters for d in Harness().components.tools.definitions])
    second = json.dumps([d.parameters for d in Harness().components.tools.definitions])
    assert first == second


def test_parse_valid_arguments() -> None:
    args = parse_arguments(
        SearchRecordsArgs,
        '{"query": "跑步", "kinds": ["text", "audio"], "since": "2026-11-30T00:00:00+08:00", "limit": 5.0}',
    )
    assert args == SearchRecordsArgs(
        query="跑步",
        kinds=("text", "audio"),
        since=datetime(2026, 11, 30, tzinfo=timezone(timedelta(hours=8))),
        limit=5,
    )
    assert parse_arguments(SearchRecordsArgs, '{"query": "x", "since": null}') == SearchRecordsArgs(
        query="x"
    )
    created = parse_arguments(
        CreateReminderArgs, '{"title": "开会", "fire_at": "2026-12-08T01:00:00Z"}'
    )
    assert isinstance(created, CreateReminderArgs)
    assert created.fire_at == datetime(2026, 12, 8, 1, tzinfo=UTC)
    assert parse_arguments(SaveRecordArgs, '{"text": "记一下", "tags": ["a"]}') == SaveRecordArgs(
        text="记一下", tags=("a",)
    )
    assert parse_arguments(
        UpdateRecordArgs, '{"id": "7", "append_note": "用来验 API", "tags": []}'
    ) == UpdateRecordArgs(id="7", append_note="用来验 API", tags=())


def test_nullable_differs_from_omitted() -> None:
    omitted = parse_arguments(UpdateReminderArgs, '{"id": "3", "title": "新"}')
    assert isinstance(omitted, UpdateReminderArgs)
    assert omitted.rrule is OMITTED
    cleared = parse_arguments(UpdateReminderArgs, '{"id": "3", "rrule": null}')
    assert isinstance(cleared, UpdateReminderArgs)
    assert cleared.rrule is None


@pytest.mark.parametrize(
    ("args_type", "raw", "expected"),
    [
        (SearchRecordsArgs, "{not json", "参数不是合法的 JSON"),
        (SearchRecordsArgs, "[1]", "参数必须是 JSON 对象"),
        (SearchRecordsArgs, "{}", "query：必填"),
        (SearchRecordsArgs, '{"query": ""}', "query：不能为空"),
        (SearchRecordsArgs, '{"query": "x", "limit": 21}', "limit：不能大于 20"),
        (SearchRecordsArgs, '{"query": "x", "limit": true}', "limit：必须是整数"),
        (
            SearchRecordsArgs,
            '{"query": "x", "kinds": ["video"]}',
            "kinds：第 1 项只能是 text、audio、link、image、file 之一",
        ),
        (SearchRecordsArgs, '{"query": "x", "extra": 1}', "extra：没有这个参数"),
        (
            CreateReminderArgs,
            '{"title": "开会", "fire_at": "2026-12-08T09:00:00"}',
            "fire_at：必须带时区偏移，例如 2026-12-08T09:00:00+08:00",
        ),
        (CreateReminderArgs, '{"title": "开会", "fire_at": "明天"}', "fire_at：不是合法的时间"),
        (
            CreateReminderArgs,
            '{"title": null, "fire_at": "2026-12-08T09:00:00Z"}',
            "title：不能为 null",
        ),
        (UpdateReminderArgs, '{"id": "abc"}', "id：格式不对"),
        (SaveRecordArgs, '{"text": "x", "tags": ["a","b","c","d","e","f"]}', "tags：最多 5 项"),
    ],
)
def test_parse_errors(args_type: type, raw: str, expected: str) -> None:
    with pytest.raises(ToolArgumentError) as info:
        parse_arguments(args_type, raw)
    assert expected in str(info.value)


def test_codec_reports_all_problems() -> None:
    codec = DataclassToolCodec()
    spec = Harness().components.tools.get("create_reminder")
    assert spec is not None
    with pytest.raises(ToolArgumentError) as info:
        codec.parse(spec, '{"fire_at": "2026-12-08", "bogus": 1}')
    assert info.value.messages == [
        "bogus：没有这个参数",
        "title：必填",
        "fire_at：必须带时区偏移，例如 2026-12-08T09:00:00+08:00",
    ]
