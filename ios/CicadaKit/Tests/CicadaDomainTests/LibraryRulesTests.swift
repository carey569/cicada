import CicadaDomain
import Foundation
import Testing

private func zone(_ identifier: String) throws -> TimeZone {
    try #require(TimeZone(identifier: identifier))
}

private func moment(_ text: String) throws -> Date {
    try #require(try? Date.ISO8601FormatStyle(timeZoneSeparator: .colon).parse(text))
}

private func item(
    status: RecordStatus = .ready,
    warnings: [String] = [],
    failure: RecordFailure? = nil,
    match: SearchMatch? = nil
) -> RecordItem {
    RecordItem(
        id: "1", kind: .text, origin: .capture, rawText: "原文", note: "", sourceURL: nil, file: nil, title: "标题",
        summary: nil, tags: ["工作"], status: status, warnings: warnings.map(RecordWarning.init(code:)),
        failure: failure, isRetryable: false, reminders: [], reminderSuggestions: [],
        capturedAt: Date(timeIntervalSince1970: 1_800_000_000), createdAt: nil, processedAt: nil, takenAt: nil,
        album: AlbumLink(id: "3", title: "周末"), match: match)
}

@Suite("库的时间筛选")
struct RecordDateRangeTests {
    @Test("最近 7 天、30 天：从用户时区的 0 点算起，含今天，不限结束")
    func presets() throws {
        let shanghai = try zone("Asia/Shanghai")
        let now = try moment("2026-12-15T10:00:00+08:00")
        #expect(RecordDateRange.all.bounds(now: now, in: shanghai) == RecordDateBounds(since: nil, until: nil))
        #expect(
            RecordDateRange.last7Days.bounds(now: now, in: shanghai)
                == RecordDateBounds(since: try moment("2026-12-09T00:00:00+08:00"), until: nil))
        #expect(
            RecordDateRange.last30Days.bounds(now: now, in: shanghai)
                == RecordDateBounds(since: try moment("2026-11-16T00:00:00+08:00"), until: nil))
    }

    @Test("按传入的时区算日界：上海已经过了零点，UTC 还是前一天")
    func timeZoneMatters() throws {
        let now = try moment("2026-12-15T00:30:00+08:00")
        let shanghai = RecordDateRange.last7Days.bounds(now: now, in: try zone("Asia/Shanghai"))
        let utc = RecordDateRange.last7Days.bounds(now: now, in: .gmt)
        #expect(shanghai.since == (try moment("2026-12-09T00:00:00+08:00")))
        #expect(utc.since == (try moment("2026-12-08T00:00:00Z")))
    }

    @Test("自定义：开始那天 0 点到结束那天的次日 0 点；顺序反了也一样")
    func custom() throws {
        let shanghai = try zone("Asia/Shanghai")
        let start = try moment("2026-12-01T21:15:00+08:00")
        let end = try moment("2026-12-07T08:00:00+08:00")
        let expected = RecordDateBounds(
            since: try moment("2026-12-01T00:00:00+08:00"), until: try moment("2026-12-08T00:00:00+08:00"))
        #expect(RecordDateRange.custom(start: start, end: end).bounds(in: shanghai) == expected)
        #expect(RecordDateRange.custom(start: end, end: start).bounds(in: shanghai) == expected)
    }

    @Test("自定义跨夏令时：那天只有 23 小时")
    func daylightSaving() throws {
        let newYork = try zone("America/New_York")
        let day = try moment("2026-03-08T12:00:00-04:00")
        let bounds = RecordDateRange.custom(start: day, end: day).bounds(in: newYork)
        #expect(bounds.since == (try moment("2026-03-08T00:00:00-05:00")))
        #expect(bounds.until == (try moment("2026-03-09T00:00:00-04:00")))
    }

    @Test("自定义的初值是 6 天前到今天")
    func defaultCustom() throws {
        let shanghai = try zone("Asia/Shanghai")
        let now = try moment("2026-12-15T10:00:00+08:00")
        let bounds = RecordDateRange.defaultCustom(now: now, in: shanghai).bounds(now: now, in: shanghai)
        #expect(bounds.since == (try moment("2026-12-09T00:00:00+08:00")))
        #expect(bounds.until == (try moment("2026-12-16T00:00:00+08:00")))
    }

    @Test("筛选条上的写法")
    func titles() throws {
        let shanghai = try zone("Asia/Shanghai")
        let now = try moment("2026-12-15T10:00:00+08:00")
        #expect(RecordDateRange.all.title(now: now, in: shanghai) == "不限")
        #expect(RecordDateRange.last7Days.title(now: now, in: shanghai) == "最近 7 天")
        #expect(RecordDateRange.last30Days.title(now: now, in: shanghai) == "最近 30 天")
        let first = try moment("2026-12-01T09:00:00+08:00")
        let last = try moment("2026-12-07T23:00:00+08:00")
        #expect(RecordDateRange.custom(start: first, end: last).title(now: now, in: shanghai) == "12月1日 – 12月7日")
        #expect(RecordDateRange.custom(start: first, end: first).title(now: now, in: shanghai) == "12月1日")
        let lastYear = try moment("2025-12-30T09:00:00+08:00")
        #expect(
            RecordDateRange.custom(start: lastYear, end: first).title(now: now, in: shanghai)
                == "2025年12月30日 – 12月1日")
    }

    @Test("类型筛选的顺序和图标")
    func kinds() {
        #expect(RecordKind.libraryFilterOrder == [.text, .audio, .link, .image, .file])
        #expect(Set(RecordKind.allCases.map(\.symbolName)).count == RecordKind.allCases.count)
    }
}

@Suite("标签和标题的输入")
struct RecordEditingTests {
    @Test("标签按空格、逗号、顿号拆分，去掉 #，去重")
    func parseTags() {
        #expect(
            RecordTagInput.parse("#工作 会议,学习，阅读、 #工作  ##跑步\n＃读书　旅行")
                == ["工作", "会议", "学习", "阅读", "跑步", "读书", "旅行"])
        #expect(RecordTagInput.parse("  #  , 、") == [])
        #expect(RecordTagInput.parse("") == [])
        #expect(RecordTagInput.parse("C++ #a#b") == ["C++", "a#b"])
    }

    @Test("编辑框初值和上限")
    func editingAndLimit() {
        #expect(RecordTagInput.editingText(["工作", "会议"]) == "#工作 #会议")
        #expect(RecordTagInput.editingText([]) == "")
        #expect(RecordTagInput.validationMessage(Array(repeating: "a", count: 10)) == nil)
        #expect(RecordTagInput.validationMessage((0..<11).map { "t\($0)" }) == "标签最多 10 个")
    }

    @Test("字数按码点算，截断时不拆开一个字符")
    func clamp() {
        #expect(TextLimit.count("a👍🏽") == 3)
        #expect(TextLimit.clamp("abc", to: 2) == "ab")
        #expect(TextLimit.clamp("a👍🏽b", to: 2) == "a")
        #expect(TextLimit.clamp("a👍🏽b", to: 3) == "a👍🏽")
        #expect(TextLimit.clamp("短", to: 30) == "短")
        #expect(TextLimit.clamp(String(repeating: "字", count: 250), to: TextLimit.recordTitle).count == 200)
    }

    @Test("保存的标题：去首尾空白；空的、没改的不保存")
    func titleToSave() {
        #expect(TextLimit.titleToSave("  新标题 ", current: "旧标题", limit: 200) == "新标题")
        #expect(TextLimit.titleToSave("   ", current: "旧标题", limit: 200) == nil)
        #expect(TextLimit.titleToSave(" 旧标题", current: "旧标题", limit: 200) == nil)
        #expect(TextLimit.titleToSave(String(repeating: "长", count: 40), current: "", limit: 30)?.count == 30)
    }
}

@Suite("长正文折叠")
struct RecordTextCollapseTests {
    @Test("超过 1500 字或 30 行才折叠")
    func threshold() {
        #expect(!RecordTextCollapse.isLong(String(repeating: "字", count: 1500)))
        #expect(RecordTextCollapse.isLong(String(repeating: "字", count: 1501)))
        let thirty = (1...30).map { "第\($0)行" }.joined(separator: "\n")
        #expect(!RecordTextCollapse.isLong(thirty))
        #expect(RecordTextCollapse.isLong(thirty + "\n第31行"))
        #expect(RecordTextCollapse.isLong(thirty + "\r\n"))
    }

    @Test("折叠时显示前 30 行、最多 1500 字，加省略号")
    func preview() {
        let lines = (1...40).map { "第\($0)行" }.joined(separator: "\n")
        let shown = RecordTextCollapse.preview(lines)
        #expect(shown.hasPrefix("第1行\n第2行"))
        #expect(shown.hasSuffix("第30行…"))
        #expect(!shown.contains("第31行"))

        let long = String(repeating: "字", count: 2000)
        #expect(RecordTextCollapse.preview(long) == String(repeating: "字", count: 1500) + "…")
        #expect(RecordTextCollapse.preview("短文") == "短文")
    }
}

@Suite("库里的数字写法")
struct LibraryFormatTests {
    @Test("文件大小")
    func byteSize() {
        #expect(LibraryFormat.byteSize(512) == "512 B")
        #expect(LibraryFormat.byteSize(482_113) == "471 KB")
        #expect(LibraryFormat.byteSize(3 * 1024 * 1024) == "3.0 MB")
        #expect(LibraryFormat.byteSize(1536 * 1024) == "1.5 MB")
    }

    @Test("播放时长")
    func duration() {
        #expect(LibraryFormat.duration(0) == "00:00")
        #expect(LibraryFormat.duration(42.9) == "00:42")
        #expect(LibraryFormat.duration(725) == "12:05")
        #expect(LibraryFormat.duration(3723) == "1:02:03")
        #expect(LibraryFormat.duration(.nan) == "00:00")
        #expect(LibraryFormat.duration(-3) == "00:00")
    }
}

@Suite("搜索高亮和记录的显示")
struct SearchHighlightTests {
    @Test("按高亮区间切段，拼起来是原片段")
    func segments() {
        let match = SearchMatch(snippet: "明天开会带电脑", highlights: [4..<7, 0..<2])
        #expect(
            match.segments == [
                HighlightSegment(text: "明天", isHighlighted: true),
                HighlightSegment(text: "开会", isHighlighted: false),
                HighlightSegment(text: "带电脑", isHighlighted: true),
            ])
        #expect(SearchMatch(snippet: "没有命中", highlights: []).segments.map(\.isHighlighted) == [false])
    }

    @Test("区间按码点计：表情占两个码点")
    func scalarOffsets() {
        let match = SearchMatch(snippet: "👍🏽好开会", highlights: [2..<3, 4..<9])
        #expect(
            match.segments == [
                HighlightSegment(text: "👍🏽", isHighlighted: false),
                HighlightSegment(text: "好", isHighlighted: true),
                HighlightSegment(text: "开", isHighlighted: false),
                HighlightSegment(text: "会", isHighlighted: true),
            ])
        let inside = SearchMatch(snippet: "👍🏽好", highlights: [1..<2])
        #expect(inside.segments.map(\.text).joined() == "👍🏽好")
    }

    @Test("换搜索命中、列表状态、失败说明、警告")
    func recordDisplay() {
        let match = SearchMatch(snippet: "原文", highlights: [0..<1])
        let replaced = item().replacingMatch(match)
        #expect(replaced.match == match)
        #expect(replaced.title == "标题")
        #expect(replaced.album == AlbumLink(id: "3", title: "周末"))
        #expect(replaced.replacingMatch(nil) == item())

        #expect(item().listStatusText == nil)
        #expect(item(status: .pending).listStatusText == "处理中…")
        #expect(item(status: .processing).listStatusText == "处理中…")
        #expect(item(status: .failed).listStatusText == "处理失败")

        let messages = ["AUDIO_TOO_LONG": "录音太长（不能超过 20 分钟）"]
        #expect(item().failureText(messages: messages) == nil)
        #expect(item(status: .failed).failureText(messages: messages) == "处理失败：原因未知")
        #expect(
            item(status: .failed, failure: RecordFailure(code: "AUDIO_TOO_LONG", message: "too long"))
                .failureText(messages: messages) == "处理失败：录音太长（不能超过 20 分钟）")
        #expect(
            item(status: .failed, failure: RecordFailure(code: "NEW_CODE", message: "服务器说明"))
                .failureText(messages: messages) == "处理失败：服务器说明")

        #expect(item(warnings: ["silent_audio", "brand_new"]).warningTexts == ["录音里没有识别到说话声", "brand_new"])
    }
}
