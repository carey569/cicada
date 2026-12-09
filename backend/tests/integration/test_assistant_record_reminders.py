"""真实 records + reminders + assistant（fake 模型）：记录加工时自动创建的提醒，问答时随工具结果交给模型。

回归：用户记了「明天上午 9 点提醒我……」，加工时已经自动建好提醒，问答里 agent 却看不到，
反问「要我帮你设这个提醒吗？」。
"""

import json

from cicada.assistant.app.timefmt import local_minute
from cicada.assistant.module import AssistantParts, AssistantSettings
from cicada.assistant.module import make_builder as assistant_builder
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.fake import make_tool_call
from cicada.platform.llm.types import SystemMessage, ToolMessage
from tests.assistant.fakes import FakeTitles
from tests.assistant.support import BASE, parse_sse
from tests.records.support import enrichment, intent, records_app, tomorrow_nine_beijing


async def test_auto_created_reminder_reaches_the_model(
    settings: Settings, database: Database
) -> None:
    fire = tomorrow_nine_beijing()
    captured: list[AssistantParts] = []
    assistant = assistant_builder(
        settings=AssistantSettings(_env_file=None),  # type: ignore[call-arg]
        titles=FakeTitles(),
        on_build=captured.append,
    )
    async with records_app(settings, extra_builders=[assistant]) as h:
        created = await h.create("明天上午 9 点提醒我整理黄山的照片")
        h.chat.script([enrichment("整理黄山的照片", intents=[intent("整理黄山的照片", fire)])])
        assert await h.run_jobs() == []
        record = await h.get(created["id"])
        [reminder] = record["reminders"]
        assert (reminder["status"], reminder["auto"]) == ("active", True)

        h.chat.script(
            [
                make_tool_call("search_records", {"query": "黄山 照片"}, "c1"),
                make_tool_call("get_record", {"id": created["id"]}, "c2"),
                f"提醒已经设好了 [#{created['id']}]。",
            ]
        )
        conversation = await h.client.post(BASE, json={})
        assert conversation.status_code == 201, conversation.text
        cid = conversation.json()["data"]["id"]
        response = await h.client.post(
            f"{BASE}/{cid}/messages", json={"text": "黄山照片那条记录呢？"}
        )
        assert response.status_code == 200, response.text
        await captured[-1].supervisor.drain()
        events = parse_sse(response.text)
        assert [d["ok"] for e, d in events if e == "tool_end"] == [True, True]
        assert events[-1][0] == "done"

        expected = [
            {
                "id": reminder["reminderId"],
                "summary": f"整理黄山的照片 · {local_minute(fire, 'Asia/Shanghai')} · 进行中",
                "status": "active",
                "auto": True,
            }
        ]
        request = h.chat.requests[-1]
        system = next(m for m in request.messages if isinstance(m, SystemMessage))
        assert "remindersCreated" in system.content
        searched, read = (
            json.loads(m.content) for m in request.messages if isinstance(m, ToolMessage)
        )
        [hit] = [r for r in searched["results"] if r["id"] == created["id"]]
        assert hit["remindersCreated"] == expected
        assert read["remindersCreated"] == expected
