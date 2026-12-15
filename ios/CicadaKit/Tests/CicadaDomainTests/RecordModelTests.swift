import CicadaDomain
import Foundation
import Testing

private let captured = Date(timeIntervalSince1970: 1_800_000_000)

private func record(
    kind: RecordKind = .text,
    rawText: String = "",
    note: String = "",
    title: String? = nil,
    sourceURL: String? = nil,
    fileName: String? = nil,
    suggestions: [ReminderSuggestion] = []
) -> RecordItem {
    RecordItem(
        id: "1",
        kind: kind,
        origin: .capture,
        rawText: rawText,
        note: note,
        sourceURL: sourceURL,
        file: fileName.map {
            RecordFile(
                name: $0, mimeType: "application/pdf", byteCount: 10, downloadPath: "/f", displayPath: "/f",
                thumbnailPath: nil)
        },
        title: title,
        summary: nil,
        tags: [],
        status: .ready,
        warnings: [RecordWarning(code: "silent_audio"), RecordWarning(code: "something_new")],
        failure: nil,
        isRetryable: false,
        reminders: [],
        reminderSuggestions: suggestions,
        capturedAt: captured,
        createdAt: nil,
        processedAt: nil,
        takenAt: nil,
        album: nil,
        match: nil
    )
}

private func suggestion(id: String, accepted: Bool, next: Date?) -> ReminderSuggestion {
    ReminderSuggestion(
        id: id, title: "开会", fireAt: captured, rrule: nil, nextFireAt: next, note: "", confidence: 0.9,
        evidence: "明天开会", reason: nil, isAccepted: accepted, reminderId: accepted ? "9" : nil)
}

@Suite("记录模型")
struct RecordModelTests {
    @Test("标题回退：标题 → 附言 / 原文前 40 字 → 文件名 → 链接 → 类型名")
    func displayTitle() {
        #expect(record(rawText: "正文", title: "标题").displayTitle == "标题")
        #expect(record(rawText: "原文", note: "  附言 ", title: "  ").displayTitle == "附言")
        #expect(record(rawText: String(repeating: "字", count: 50)).displayTitle == String(repeating: "字", count: 40))
        #expect(record(kind: .file, fileName: "报告.pdf").displayTitle == "报告.pdf")
        #expect(record(kind: .link, sourceURL: "https://a.com").displayTitle == "https://a.com")
        #expect(record(kind: .audio).displayTitle == "语音")
    }

    @Test("警告说明、待采纳的建议、显示时间")
    func helpers() {
        let later = captured.addingTimeInterval(3600)
        let item = record(suggestions: [
            suggestion(id: "a", accepted: true, next: nil), suggestion(id: "b", accepted: false, next: later),
        ])
        #expect(item.warningMessages == ["录音里没有识别到说话声"])
        #expect(item.pendingSuggestions.map(\.id) == ["b"])
        #expect(item.pendingSuggestions.first?.displayTime == later)
        #expect(item.reminderSuggestions.first?.displayTime == captured)
        #expect(RecordStatus.processing.isProcessing)
        #expect(!RecordStatus.failed.isProcessing)
    }

    @Test("高亮区间按 Unicode 码点换算，越界截掉、重叠合并")
    func highlights() {
        let match = SearchMatch(snippet: "😀跑步 5 公里", highlights: [1..<3, 6..<100, 2..<4, 5..<5])
        let parts = match.highlightRanges.map { String(match.snippet[$0]) }
        #expect(parts == ["跑步", " ", "公里"])
        // 组合字符：é 是 e + 组合重音两个码点。
        let combining = SearchMatch(snippet: "cafe\u{301} 咖啡", highlights: [6..<8])
        #expect(combining.highlightRanges.map { String(combining.snippet[$0]) } == ["咖啡"])
    }

    @Test("正文分段拼接；分页判断")
    func contentPaging() {
        let first = RecordContent(text: "前半", offset: 0, totalCount: 4, nextOffset: 2)
        let second = RecordContent(text: "后半", offset: 2, totalCount: 4, nextOffset: nil)
        #expect(first.hasMore)
        let merged = first.appending(second)
        #expect(merged == RecordContent(text: "前半后半", offset: 0, totalCount: 4, nextOffset: nil))
        let detail = RecordDetail(record: record(), content: first, extras: .empty)
        #expect(detail.appendingContent(second).content.text == "前半后半")

        let page = RecordPage(items: [], total: 41, page: 2, pageSize: 20, degraded: [])
        #expect(page.hasMore)
        #expect(!RecordPage(items: [], total: 40, page: 2, pageSize: 20, degraded: ["vector"]).hasMore)
    }
}

@Suite("设备和用量")
struct DeviceAndUsageTests {
    @Test("同步停了几天：开着自动同步且超过 3 天才算")
    func idleDays() {
        let created = Date(timeIntervalSince1970: 1_800_000_000)
        func device(enabled: Bool, seen: Date?) -> Device {
            Device(
                id: "1", name: "iPhone", scope: .app, createdAt: created, lastUsedAt: nil, photoSyncEnabled: enabled,
                photoSyncSeenAt: seen, isCurrent: true)
        }
        let now = created.addingTimeInterval(5 * 86_400 + 100)
        #expect(device(enabled: true, seen: nil).photoSyncIdleDays(now: now) == 5)
        #expect(device(enabled: true, seen: created.addingTimeInterval(3 * 86_400)).photoSyncIdleDays(now: now) == nil)
        #expect(device(enabled: false, seen: nil).photoSyncIdleDays(now: now) == nil)
        #expect(DeviceScope.photoSync.label == "仅相册同步")
    }

    @Test("语音用量按 asr 角色合计")
    func speechUsage() {
        func role(_ name: String, seconds: Int, cost: Decimal) -> RoleUsage {
            RoleUsage(
                role: name, kind: "chat", calls: 1, errors: 0, inputTokens: 0, cacheHitTokens: 0, outputTokens: 0,
                reasoningTokens: 0, audioSeconds: seconds, cost: cost)
        }
        let stats = UsageStats(
            month: "2026-12", timeZoneIdentifier: "Asia/Shanghai", currency: "CNY", totalCost: 3, cacheHitRate: nil,
            byRole: [
                role("asr", seconds: 60, cost: 1.5), role("agent", seconds: 0, cost: 1),
                role("asr", seconds: 30, cost: 0.5),
            ],
            daily: [], modelStatus: [])
        #expect(stats.speech == SpeechUsage(seconds: 90, cost: 2))
        let quiet = UsageStats(
            month: "2026-12", timeZoneIdentifier: "Asia/Shanghai", currency: "CNY", totalCost: 0, cacheHitRate: nil,
            byRole: [], daily: [], modelStatus: [])
        #expect(quiet.speech == nil)
    }
}
