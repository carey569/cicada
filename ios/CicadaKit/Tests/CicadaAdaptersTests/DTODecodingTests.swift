import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
    try APIJSON.makeDecoder().decode(type, from: Data(json.utf8))
}

private func date(_ text: String) throws -> Date {
    try #require(RFC3339.date(from: text))
}

@Suite("RFC 3339 时间")
struct RFC3339Tests {
    @Test("解析：带不带小数秒、Z 或偏移、t 或空格分隔")
    func parse() throws {
        let base = Date(timeIntervalSince1970: 1_797_235_509)
        #expect(RFC3339.date(from: "2026-12-14T08:05:09Z") == base)
        #expect(RFC3339.date(from: "2026-12-14T16:05:09+08:00") == base)
        #expect(RFC3339.date(from: "2026-12-14 08:05:09+00:00") == base)
        #expect(RFC3339.date(from: "2026-12-14t08:05:09Z") == base)
        let micro = try date("2026-12-14T08:05:09.123456Z")
        #expect(abs(micro.timeIntervalSince(base) - 0.123456) < 0.000_001)
        #expect(RFC3339.date(from: "2026-12-14") == nil)
        #expect(RFC3339.date(from: "昨天") == nil)
    }

    @Test("格式化：带时区偏移，UTC 写 Z")
    func format() throws {
        let moment = Date(timeIntervalSince1970: 1_797_235_509.7)
        let shanghai = try #require(TimeZone(identifier: "Asia/Shanghai"))
        #expect(RFC3339.string(from: moment, timeZone: shanghai) == "2026-12-14T16:05:09+08:00")
        #expect(RFC3339.string(from: moment, timeZone: .gmt) == "2026-12-14T08:05:09Z")
        #expect(UploadRequestBuilder.rfc3339(moment, timeZone: shanghai) == "2026-12-14T16:05:09+08:00")
    }

    @Test("JSON 编码器把时间写成 RFC 3339")
    func encoder() throws {
        struct Body: Encodable { let capturedAt: Date }
        let shanghai = try #require(TimeZone(identifier: "Asia/Shanghai"))
        let data = try APIJSON.makeEncoder(timeZone: shanghai).encode(
            Body(capturedAt: Date(timeIntervalSince1970: 1_797_235_509)))
        #expect(String(decoding: data, as: UTF8.self) == #"{"capturedAt":"2026-12-14T16:05:09+08:00"}"#)
    }
}

@Suite("接口 DTO 解码")
struct DTODecodingTests {
    @Test("时间线的一页：各种类型的记录")
    func recordPage() throws {
        let page = try decode(RecordPageDTO.self, Samples.recordPage).toDomain()
        #expect(page.total == 45)
        #expect(page.hasMore)
        #expect(page.degraded.isEmpty)
        #expect(page.items.map(\.kind) == [.text, .link, .image, .audio])

        let text = page.items[0]
        #expect(text.id == "101")
        #expect(text.origin == .capture)
        #expect(text.displayTitle == "明天下午开会")
        #expect(text.tags == ["工作", "会议"])
        #expect(text.status == .ready)
        #expect(text.file == nil)
        #expect(text.capturedAt == (try date("2026-12-14T08:05:09.123456Z")))
        let reminder = try #require(text.reminders.first)
        #expect(reminder.id == "55")
        #expect(reminder.state == .active)
        #expect(reminder.isAutomatic)
        #expect(reminder.displayTime == (try date("2026-12-15T07:00:00Z")))
        let suggestion = try #require(text.pendingSuggestions.first)
        #expect(suggestion.id == "a1b2c3")
        #expect(suggestion.rrule == "FREQ=WEEKLY;BYDAY=MO")
        #expect(suggestion.displayTime == (try date("2026-12-21T06:30:00Z")))
        #expect(suggestion.reason == "置信度不够，没有自动创建")
        #expect(suggestion.confidence == 0.62)

        let link = page.items[1]
        #expect(link.displayTitle == "好文章")
        #expect(link.sourceURL == "https://example.com/post/1")
        #expect(link.isRetryable)
        #expect(link.warningMessages == ["网页没抓取到，只保存了链接和附言"])
        #expect(link.capturedAt == (try date("2026-12-14T01:00:00Z")))
        #expect(link.processedAt == nil)

        let audio = page.items[3]
        #expect(audio.status == .failed)
        #expect(audio.failure == RecordFailure(code: "AUDIO_TOO_LONG", message: "录音超过 20 分钟"))
        #expect(audio.displayTitle == "录音-20261214-160509.m4a")
        #expect(audio.reminders.first?.isCancelled == true)
        #expect(audio.reminders.first?.displayTime == (try date("2026-12-19T01:00:00Z")))
        #expect(audio.file?.thumbnailPath == nil)
        #expect(audio.file?.displayPath == "/api/v1/records/301/file")
    }

    @Test("HEIC 图片显示服务器转好的预览；在相册里；有拍摄时间")
    func heicImage() throws {
        let image = try decode(RecordDTO.self, Samples.heicRecord).toDomain()
        let file = try #require(image.file)
        #expect(image.origin == .photoSync)
        #expect(file.displayName == "IMG_0001.HEIC")
        #expect(file.mimeType == "image/heic")
        #expect(file.byteCount == 2_345_678)
        #expect(file.downloadPath == "/api/v1/records/203/file")
        #expect(file.displayPath == "/api/v1/records/203/preview")
        #expect(file.thumbnailPath == "/api/v1/records/203/thumbnail")
        #expect(image.album == AlbumLink(id: "8", title: "厦门之旅"))
        #expect(image.takenAt == (try date("2026-12-10T09:30:00Z")))
    }

    @Test("JPEG 图片直接显示原图；完整 URL 的文件地址取路径")
    func jpegImage() throws {
        let json = Samples.heicRecord
            .replacingOccurrences(of: "image/heic", with: "image/jpeg")
            .replacingOccurrences(
                of: "\"/api/v1/records/203/file\"", with: "\"https://cicada.example.com/api/v1/records/203/file\"")
        let file = try #require(try decode(RecordDTO.self, json).toDomain().file)
        #expect(file.downloadPath == "/api/v1/records/203/file")
        #expect(file.displayPath == "/api/v1/records/203/file")
        #expect(file.thumbnailPath == "/api/v1/records/203/thumbnail")
    }

    @Test("搜索结果：命中片段和高亮，降级提示")
    func searchPage() throws {
        let page = try decode(RecordPageDTO.self, Samples.searchPage).toDomain()
        #expect(page.isSemanticSearchDegraded)
        #expect(!page.hasMore)
        let item = try #require(page.items.first)
        #expect(item.origin == .chat)
        #expect(item.isProcessing)
        let match = try #require(item.match)
        #expect(match.highlights == [5..<7, 1..<3])
        #expect(match.highlightRanges.map { String(match.snippet[$0]) } == ["明天", "三点"])
    }

    @Test("录音详情：正文和转写分句")
    func audioDetail() throws {
        let detail = try decode(RecordDetailDTO.self, Samples.audioDetail).toDomain()
        #expect(detail.id == "301")
        #expect(detail.content == RecordContent(text: "今天的会议主要讨论预算", offset: 0, totalCount: 11, nextOffset: nil))
        let audio = try #require(detail.extras.audio)
        #expect(audio.duration == 20.5)
        #expect(
            audio.utterances == [
                Utterance(startMs: 0, endMs: 3200, text: "今天的会议"),
                Utterance(startMs: 3200, endMs: 8000, text: "主要讨论预算"),
            ])
        #expect(detail.extras.web == nil)
    }

    @Test("链接详情：网页信息")
    func linkDetail() throws {
        let detail = try decode(RecordDetailDTO.self, Samples.linkDetail).toDomain()
        #expect(detail.content.text == "一篇好文章\n正文第一段")
        let web = try #require(detail.extras.web)
        #expect(web.siteName == "Example 博客")
        #expect(web.finalURL == "https://example.com/post/1?ref=x")
        #expect(web.author == nil)
        #expect(web.publishedAt == "2026-12-01")
    }

    @Test("PDF 详情：正文分段、分页；认不出的 extras 跳过")
    func pdfDetail() throws {
        let detail = try decode(RecordDetailDTO.self, Samples.pdfDetail).toDomain()
        #expect(detail.record.kind == .file)
        #expect(detail.record.file?.displayName == "文件")
        #expect(detail.record.file?.thumbnailPath == nil)
        #expect(detail.content.offset == 20_000)
        #expect(detail.content.nextOffset == 40_000)
        #expect(detail.content.hasMore)
        #expect(detail.extras.pages.count == 2)
        #expect(
            detail.extras.pages[1] == PDFPageInfo(page: 2, charStart: 122, charEnd: 300, isOCR: true, isSkipped: true))
        #expect(detail.extras.audio == nil)
        #expect(detail.extras.image == ImageInfo(imageType: "screenshot"))
        #expect(detail.record.warningMessages == ["扫描件超过 20 页，只识别了前 20 页"])
    }

    @Test("设备列表、签发结果、登录状态")
    func identity() throws {
        let devices = try decode(DeviceListDTO.self, Samples.devices).items.map { $0.toDomain() }
        #expect(devices.map(\.scope) == [.app, .photoSync])
        #expect(devices[0].isCurrent)
        #expect(devices[0].lastUsedAt == (try date("2026-12-15T03:00:00Z")))
        #expect(devices[1].photoSyncIdleDays(now: try date("2026-12-15T05:00:00Z")) == 10)

        let issued = try decode(IssuedDeviceDTO.self, Samples.issuedDevice)
        #expect(issued.token == "dev_abc123")
        #expect(issued.id == "3")

        let me = try decode(MeDTO.self, Samples.me).toDomain()
        #expect(me.expiresAt == nil)
        #expect(me.timeZone == TimeZone(identifier: "Asia/Shanghai"))
    }

    @Test("用量统计：金额是 Decimal 字符串")
    func usage() throws {
        let stats = try decode(UsageStatsDTO.self, Samples.usageStats).toDomain()
        #expect(stats.month == "2026-12")
        #expect(stats.totalCost == Decimal(string: "12.3456", locale: Locale(identifier: "en_US_POSIX")))
        #expect(stats.cacheHitRate == 0.82)
        #expect(stats.speech?.seconds == 300)
        #expect(stats.speech?.cost == Decimal(string: "2.3456", locale: Locale(identifier: "en_US_POSIX")))
        #expect(stats.daily == [DailyCost(date: "2026-12-01", cost: Decimal(string: "1.2") ?? 0)])
        #expect(stats.modelStatus.map(\.isOK) == [true, false])
        #expect(stats.modelStatus[1].detail == "连接超时")
    }
}
