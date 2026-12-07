"""装了全部模块（含 identity，要先登录）的应用：records 的接口受鉴权保护，写请求要 CSRF 头。"""

from cicada.notifications.module import build as build_notifications
from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.module import build as build_llm
from tests.identity.support import (
    CSRF_HEADERS,
    GOOD_PASSWORD,
    identity_builder,
    login_headers,
    set_password,
)
from tests.records.support import (
    RECORDS,
    enrichment,
    intent,
    make_jpeg,
    records_app,
    tomorrow_nine_beijing,
)


async def test_records_with_all_modules_and_login(settings: Settings, database: Database) -> None:
    async with records_app(
        settings,
        leading_builders=[identity_builder(), build_llm, build_notifications],
    ) as h:
        # 没登录：401
        response = await h.client.get(RECORDS)
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"
        response = await h.client.post(RECORDS, json={"text": "x"}, headers=CSRF_HEADERS)
        assert response.status_code == 401

        await set_password(h.app, GOOD_PASSWORD)
        login = await h.client.post(
            "/api/v1/auth/login", json={"password": GOOD_PASSWORD}, headers=login_headers()
        )
        assert login.status_code == 200, login.text

        # 写请求不带 CSRF 头：403
        response = await h.client.post(RECORDS, json={"text": "x"})
        assert response.status_code == 403

        created = await h.client.post(
            RECORDS, json={"text": "明天 9 点提醒我交周报"}, headers=CSRF_HEADERS
        )
        assert created.status_code == 201, created.text
        record_id = created.json()["data"]["id"]
        uploaded = await h.client.post(
            f"{RECORDS}/files",
            files={"file": ("a.jpg", make_jpeg(), "image/jpeg")},
            headers=CSRF_HEADERS,
        )
        assert uploaded.status_code == 201, uploaded.text
        h.chat.script(
            [
                enrichment("交周报", intents=[intent("交周报", tomorrow_nine_beijing())]),
                {"ocr_text": "", "description": "一张橙色图片", "image_type": "photo"},
                enrichment("橙色"),
            ]
        )
        assert await h.run_jobs() == []
        detail = await h.client.get(f"{RECORDS}/{record_id}")
        assert detail.status_code == 200
        data = detail.json()["data"]
        assert data["status"] == "ready"
        assert data["reminders"][0]["status"] == "active"
        found = await h.client.get(RECORDS, params={"q": "周报"})
        assert [i["id"] for i in found.json()["data"]["items"]] == [record_id]
        image_id = uploaded.json()["data"]["id"]
        download = await h.client.get(f"{RECORDS}/{image_id}/file")
        assert download.status_code == 200
        assert download.headers["content-type"] == "image/jpeg"
        deleted = await h.client.delete(f"{RECORDS}/{record_id}", headers=CSRF_HEADERS)
        assert deleted.status_code == 200
        assert deleted.json()["data"] == {"remindersCancelled": 1, "remindersKept": 0}
        reminders = await h.client.get("/api/v1/reminders", params={"status": "cancelled"})
        assert reminders.json()["data"]["total"] == 1
        # 导出给 assistant 的入口在全量组装里也能取到
        assert h.runtime.exports.get("records", "agent.search") is not None
