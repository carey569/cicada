// 接口 JSON 样例：按后端 schemas.py 的字段写（camelCase、时间是 pydantic 输出的 RFC 3339，UTC 带微秒）。
// 改接口时同步改这里。

enum Samples {
    /// 文字记录：识别出一个提醒，还有一个没采纳的建议（records `RecordOut`）。
    static let textRecord = #"""
        {
          "id": "101",
          "kind": "text",
          "origin": "capture",
          "rawText": "明天下午三点开会，记得带电脑",
          "note": "",
          "sourceUrl": null,
          "file": null,
          "title": "明天下午开会",
          "summary": "明天 15:00 开会，需要带电脑。",
          "tags": ["工作", "会议"],
          "status": "ready",
          "warnings": [],
          "error": null,
          "retryable": false,
          "reminders": [
            {
              "reminderId": "55",
              "title": "开会",
              "status": "active",
              "fireAt": "2026-12-15T07:00:00Z",
              "nextFireAt": null,
              "rrule": null,
              "auto": true
            }
          ],
          "reminderSuggestions": [
            {
              "id": "a1b2c3",
              "title": "带电脑",
              "fireAt": "2026-12-15T06:30:00Z",
              "rrule": "FREQ=WEEKLY;BYDAY=MO",
              "nextFireAt": "2026-12-21T06:30:00Z",
              "note": "",
              "confidence": 0.62,
              "evidence": "记得带电脑",
              "reason": "置信度不够，没有自动创建",
              "accepted": false,
              "reminderId": null
            }
          ],
          "capturedAt": "2026-12-14T08:05:09.123456Z",
          "createdAt": "2026-12-14T08:05:09.456789Z",
          "processedAt": "2026-12-14T08:05:15.000001Z",
          "takenAt": null,
          "album": null
        }
        """#

    /// 链接记录：网页没抓到，可以重试；时间带 +08:00 偏移。
    static let linkRecord = #"""
        {
          "id": "102",
          "kind": "link",
          "origin": "capture",
          "rawText": "https://example.com/post/1 好文章",
          "note": "好文章",
          "sourceUrl": "https://example.com/post/1",
          "file": null,
          "title": null,
          "summary": null,
          "tags": [],
          "status": "ready",
          "warnings": ["link_fetch_failed"],
          "error": null,
          "retryable": true,
          "reminders": [],
          "reminderSuggestions": [],
          "capturedAt": "2026-12-14T09:00:00+08:00",
          "createdAt": "2026-12-14T01:00:00.5Z",
          "processedAt": null,
          "takenAt": null,
          "album": null
        }
        """#

    /// 相册同步来的 HEIC 照片，在相册里。
    static let heicRecord = #"""
        {
          "id": "203",
          "kind": "image",
          "origin": "photo_sync",
          "rawText": "",
          "note": "",
          "sourceUrl": null,
          "file": {"name": "IMG_0001.HEIC", "mime": "image/heic", "size": 2345678, "url": "/api/v1/records/203/file"},
          "title": "海边日落",
          "summary": "傍晚的海边，太阳快落山了。",
          "tags": ["旅行", "海边"],
          "status": "ready",
          "warnings": [],
          "error": null,
          "retryable": false,
          "reminders": [],
          "reminderSuggestions": [],
          "capturedAt": "2026-12-10T09:31:02.000123Z",
          "createdAt": "2026-12-10T09:31:02.000123Z",
          "processedAt": "2026-12-10T09:31:20Z",
          "takenAt": "2026-12-10T09:30:00Z",
          "album": {"id": "8", "title": "厦门之旅"}
        }
        """#

    /// 加工失败的录音（太长）。
    static let failedAudioRecord = #"""
        {
          "id": "301",
          "kind": "audio",
          "origin": "capture",
          "rawText": "",
          "note": "",
          "sourceUrl": null,
          "file": {"name": "录音-20261214-160509.m4a", "mime": "audio/mp4", "size": 123456, "url": "/api/v1/records/301/file"},
          "title": null,
          "summary": null,
          "tags": [],
          "status": "failed",
          "warnings": [],
          "error": {"code": "AUDIO_TOO_LONG", "message": "录音超过 20 分钟"},
          "retryable": true,
          "reminders": [
            {
              "reminderId": "60",
              "title": "交周报",
              "status": "cancelled",
              "fireAt": "2026-12-12T01:00:00Z",
              "nextFireAt": "2026-12-19T01:00:00Z",
              "rrule": "FREQ=WEEKLY",
              "auto": false
            }
          ],
          "reminderSuggestions": [],
          "capturedAt": "2026-12-14T08:05:09Z",
          "createdAt": null,
          "processedAt": null,
          "takenAt": null,
          "album": null
        }
        """#

    /// 时间线的一页（`RecordPageOut`，不带搜索词，没有 `degraded`）。
    static let recordPage = #"""
        {"items": [\#(textRecord), \#(linkRecord), \#(heicRecord), \#(failedAudioRecord)], "total": 45, "page": 1, "pageSize": 20}
        """#

    /// 搜索结果的一页（`SearchPageOut`）：每项多 `match`，语义检索降级。
    static let searchPage = #"""
        {
          "items": [
            {
              "id": "101",
              "kind": "text",
              "origin": "chat",
              "rawText": "😀明天下午三点开会",
              "note": "",
              "sourceUrl": null,
              "file": null,
              "title": "开会",
              "summary": null,
              "tags": [],
              "status": "processing",
              "warnings": [],
              "error": null,
              "retryable": false,
              "reminders": [],
              "reminderSuggestions": [],
              "capturedAt": "2026-12-14T08:05:09.123456Z",
              "createdAt": null,
              "processedAt": null,
              "takenAt": null,
              "album": null,
              "match": {"snippet": "😀明天下午三点开会", "highlights": [[5, 7], [1, 3]], "score": 0.834512}
            }
          ],
          "total": 1,
          "page": 1,
          "pageSize": 20,
          "degraded": ["vector"]
        }
        """#

    /// 把记录样例变成详情：在最后的 `}` 前补上正文和 extras。
    static func detail(_ record: String, content: String, offset: Int, total: Int, next: String, extras: String)
        -> String
    {
        let body = record.trimmingCharacters(in: .whitespacesAndNewlines).dropLast()
        return
            #"\#(body), "content": "\#(content)", "contentOffset": \#(offset), "contentTotalChars": \#(total), "contentNextOffset": \#(next), "extras": \#(extras)}"#
    }

    /// 录音详情：转写分句（`asr` → `audio`）。
    static let audioDetail = detail(
        failedAudioRecord,
        content: "今天的会议主要讨论预算",
        offset: 0,
        total: 11,
        next: "null",
        extras: #"""
            {"audio": {"durationMs": 20500, "utterances": [{"startMs": 0, "endMs": 3200, "text": "今天的会议"}, {"startMs": 3200, "endMs": 8000, "text": "主要讨论预算"}], "logId": "log-1"}}
            """#
    )

    /// 链接详情：网页信息。
    static let linkDetail = detail(
        linkRecord,
        content: "一篇好文章\\n正文第一段",
        offset: 0,
        total: 11,
        next: "null",
        extras: #"""
            {"web": {"finalUrl": "https://example.com/post/1?ref=x", "title": "一篇好文章", "siteName": "Example 博客", "author": null, "publishedAt": "2026-12-01", "canonicalUrl": "https://example.com/post/1"}}
            """#
    )

    /// PDF 详情：第二段正文，后面还有；分页信息。
    static let pdfDetail = detail(
        #"""
        {
          "id": "401", "kind": "file", "origin": "capture", "rawText": "", "note": "季度报告",
          "sourceUrl": null,
          "file": {"name": null, "mime": "application/pdf", "size": 52428800, "url": "/api/v1/records/401/file"},
          "title": "季度报告", "summary": "收入增长。", "tags": ["报告"], "status": "ready",
          "warnings": ["pdf_ocr_truncated"], "error": null, "retryable": false, "reminders": [],
          "reminderSuggestions": [], "capturedAt": "2026-12-14T08:05:09Z", "createdAt": "2026-12-14T08:05:09Z",
          "processedAt": "2026-12-14T08:06:09Z", "takenAt": null, "album": null
        }
        """#,
        content: "【第 2 页】",
        offset: 20000,
        total: 45000,
        next: "40000",
        extras: #"""
            {"pages": [{"page": 1, "charStart": 0, "charEnd": 120, "ocr": false}, {"page": 2, "charStart": 122, "charEnd": 300, "ocr": true, "skipped": true}], "audio": "不是对象", "image": {"imageType": "screenshot"}}
            """#
    )

    /// 设备列表（identity `DeviceListOut`）。
    static let devices = #"""
        {
          "items": [
            {"id": "3", "name": "Carey 的 iPhone", "scope": "app", "createdAt": "2026-12-15T02:00:00.123456Z",
             "lastUsedAt": "2026-12-15T03:00:00Z", "photoSyncEnabled": true, "photoSyncSeenAt": null, "current": true},
            {"id": "1", "name": "旧 iPhone", "scope": "photo_sync", "createdAt": "2026-12-01T02:00:00Z",
             "lastUsedAt": null, "photoSyncEnabled": true, "photoSyncSeenAt": "2026-12-05T05:00:00Z", "current": false}
          ]
        }
        """#

    /// 签发的设备（identity `IssuedDeviceOut`）。
    static let issuedDevice = #"""
        {"id": "3", "name": "Carey 的 iPhone", "scope": "app", "createdAt": "2026-12-15T02:00:00.123456Z",
         "lastUsedAt": null, "photoSyncEnabled": false, "photoSyncSeenAt": null, "current": false, "token": "dev_abc123"}
        """#

    /// 当前登录状态（identity `MeOut`，设备令牌没有过期时间）。
    static let me = #"{"authenticated": true, "expiresAt": null, "timezone": "Asia/Shanghai"}"#

    /// 用量统计（`UsageStatsOut`）。
    static let usageStats = #"""
        {
          "month": "2026-12",
          "timezone": "Asia/Shanghai",
          "currency": "CNY",
          "totalCost": "12.345600",
          "cacheHitRate": 0.82,
          "byRole": [
            {"role": "agent", "kind": "chat", "calls": 120, "errors": 1, "inputTokens": 100000, "cacheHitTokens": 80000,
             "outputTokens": 20000, "reasoningTokens": 5000, "audioSeconds": 0, "cost": "10.000000"},
            {"role": "asr", "kind": "asr", "calls": 5, "errors": 0, "inputTokens": 0, "cacheHitTokens": 0,
             "outputTokens": 0, "reasoningTokens": 0, "audioSeconds": 300, "cost": "2.345600"}
          ],
          "daily": [{"date": "2026-12-01", "cost": "1.200000"}],
          "modelStatus": [
            {"role": "agent", "provider": "deepseek", "model": "deepseek-chat", "status": "ok",
             "checkedAt": "2026-12-15T00:00:00Z", "detail": null},
            {"role": "vision", "provider": "qwen", "model": "qwen-vl", "status": "unreachable", "checkedAt": null,
             "detail": "连接超时"}
          ]
        }
        """#
}
