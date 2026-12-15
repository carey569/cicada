import Foundation
import Testing

@testable import CicadaDomain

private let now = Date(timeIntervalSince1970: 1_800_000_000)
private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

private func textItem(_ text: String = "明天下午三点开会") -> PendingCapture {
    .new(id: "l1", idempotencyKey: "k1", content: .text(text), capturedAt: now)
}

private func fileItem(mime: String, name: String = "a.bin", caption: String? = nil) -> PendingCapture {
    let file = CaptureFile(storedName: "l1.bin", uploadName: name, mimeType: mime, byteCount: 10, takenAt: nil)
    return .new(id: "l1", idempotencyKey: "k1", content: .file(file, caption: caption), capturedAt: now)
}

private func record(id: String, at date: Date) -> RecordItem {
    RecordItem(
        id: id, kind: .text, origin: .capture, rawText: id, note: "", sourceURL: nil, file: nil, title: nil,
        summary: nil, tags: [], status: .ready, warnings: [], failure: nil, isRetryable: false, reminders: [],
        reminderSuggestions: [], capturedAt: date, createdAt: nil, processedAt: nil, takenAt: nil, album: nil,
        match: nil)
}

@Suite("待上传记录的状态流转")
struct PendingCaptureTests {
    @Test("正常流程：待上传 → 上传中 → 已上传")
    func happyPath() throws {
        var item = textItem()
        #expect(item.isDue(at: now))
        try item.markUploading()
        #expect(item.status == .uploading)
        #expect(item.uploadToken == "1")
        #expect(!item.isDue(at: now))
        try item.markDone(recordId: "101")
        #expect(item.status == .done)
        #expect(item.recordId == "101")
        #expect(throws: CaptureTransitionError.self) { try item.markDone(recordId: "102") }
    }

    @Test("网络错误、5xx 退避：2 秒、4 秒、8 秒……幂等键不变")
    func transientBackoff() throws {
        var item = textItem()
        var delays: [TimeInterval] = []
        for _ in 0..<4 {
            try item.markUploading()
            try item.recordFailure(code: "NETWORK_ERROR", now: now)
            #expect(item.status == .pending)
            #expect(item.isBackingOff)
            delays.append((item.nextAttemptAt ?? now).timeIntervalSince(now))
        }
        #expect(delays == [2, 4, 8, 16])
        #expect(item.attempts == 4)
        #expect(item.uploadCount == 4)
        #expect(item.idempotencyKey == "k1")
        #expect(!item.isDue(at: now.addingTimeInterval(15)))
        #expect(item.isDue(at: now.addingTimeInterval(16)))
    }

    @Test("不可重试的错误码直接失败；重试后清零")
    func permanentFailure() throws {
        for code in [
            "FILE_TOO_LARGE", "UNSUPPORTED_MEDIA_TYPE", "AUDIO_TOO_LONG", "INVALID_ARGUMENT",
            "PAYLOAD_TOO_LARGE", "CONFLICT", "LOCAL_FILE_MISSING",
        ] {
            var item = textItem()
            try item.markUploading()
            try item.recordFailure(code: code, now: now)
            #expect(item.status == .failed, "\(code)")
            #expect(item.lastErrorCode == code)
            #expect(item.nextAttemptAt == nil)
            #expect(!item.isDue(at: now.addingTimeInterval(3600)))
            try item.resetForRetry()
            #expect(item.status == .pending)
            #expect(item.lastErrorCode == nil)
            #expect(item.attempts == 0)
            #expect(item.isDue(at: now))
        }
    }

    @Test("被打断、401 回到待上传，不算失败次数")
    func interruptedAndUnauthorized() throws {
        var item = textItem()
        try item.markUploading()
        try item.markInterrupted()
        #expect(item.status == .pending)
        #expect(item.attempts == 0)
        #expect(item.isDue(at: now))

        try item.markUploading()
        try item.markNeedsLogin()
        #expect(item.isWaitingForLogin)
        #expect(item.attempts == 0)
        #expect(item.isDue(at: now))
    }

    @Test("不合法的流转抛错")
    func invalidTransitions() throws {
        var item = textItem()
        #expect(throws: CaptureTransitionError.self) { try item.markInterrupted() }
        #expect(throws: CaptureTransitionError.self) { try item.markNeedsLogin() }
        #expect(throws: CaptureTransitionError.self) { try item.recordFailure(code: "X", now: now) }
        try item.markUploading()
        #expect(throws: CaptureTransitionError.self) { try item.markUploading() }
        #expect(throws: CaptureTransitionError.self) { try item.resetForRetry() }
    }

    @Test("服务器建好了记录时，任何状态都以它为准（过期的上传结果后到）")
    func lateSuccess() throws {
        var pending = textItem()
        try pending.markDone(recordId: "1")
        #expect(pending.status == .done)

        var failed = textItem()
        try failed.markUploading()
        try failed.recordFailure(code: "CONFLICT", now: now)
        try failed.markDone(recordId: "2")
        #expect(failed.status == .done)
        #expect(failed.lastErrorCode == nil)
    }

    @Test("显示的类型和标题和网页版一致")
    func display() {
        #expect(textItem("https://example.com/a").displayKind == .link)
        #expect(textItem("看看 https://example.com").displayKind == .text)
        #expect(fileItem(mime: "audio/mp4").displayKind == .audio)
        #expect(fileItem(mime: "image/heic").displayKind == .image)
        #expect(fileItem(mime: "application/pdf").displayKind == .file)

        #expect(textItem(String(repeating: "字", count: 50)).displayTitle.count == 40)
        #expect(textItem("  第一行\n").displayTitle == "第一行")
        #expect(fileItem(mime: "image/jpeg", name: "IMG_1.JPG", caption: "晚饭").displayTitle == "晚饭")
        #expect(fileItem(mime: "image/jpeg", name: "IMG_1.JPG").displayTitle == "IMG_1.JPG")
    }
}

@Suite("「记」的规则")
struct CaptureRulesTests {
    @Test("退避最长 5 分钟")
    func retryPolicy() {
        let policy = CaptureRetryPolicy.standard
        #expect(policy.delay(afterAttempt: 1) == 2)
        #expect(policy.delay(afterAttempt: 8) == 256)
        #expect(policy.delay(afterAttempt: 9) == 300)
        #expect(policy.delay(afterAttempt: 1000) == 300)
    }

    @Test("链接识别：只有一个 http(s) 链接")
    func links() {
        #expect(CaptureLink.isSingleLink("https://example.com"))
        #expect(CaptureLink.isSingleLink("  HTTP://example.com/a?b=1#c \n"))
        #expect(CaptureLink.isSingleLink("https://例子.测试/路径"))
        #expect(!CaptureLink.isSingleLink("https://"))
        #expect(!CaptureLink.isSingleLink("ftp://example.com"))
        #expect(!CaptureLink.isSingleLink("example.com"))
        #expect(!CaptureLink.isSingleLink("看看 https://example.com"))
        #expect(!CaptureLink.isSingleLink("https://a.com https://b.com"))
        #expect(!CaptureLink.isSingleLink(""))
    }

    @Test("文件名")
    func naming() {
        let date = Date(timeIntervalSince1970: 1_797_228_153)  // 2026-12-14 14:02:33 +08:00
        #expect(CaptureNaming.recordingFileName(at: date, timeZone: shanghai) == "录音-20261214-140233.m4a")
        #expect(
            CaptureNaming.fileName(prefix: "照片", at: date, timeZone: shanghai, extension: "jpg")
                == "照片-20261214-140233.jpg")
        #expect(CaptureNaming.jpegName("IMG_0001.HEIC") == "IMG_0001.jpg")
        #expect(CaptureNaming.jpegName("a.b.png") == "a.b.jpg")
        #expect(CaptureNaming.jpegName("noext") == "noext.jpg")
        #expect(CaptureNaming.jpegName(".hidden") == ".hidden.jpg")
    }

    @Test("照片压缩规则")
    func compression() {
        #expect(ImageCompression.fittedSize(width: 4032, height: 3024) == (2048, 1536))
        #expect(ImageCompression.fittedSize(width: 3024, height: 4032) == (1536, 2048))
        #expect(ImageCompression.fittedSize(width: 1000, height: 800) == (1000, 800))
        let big: Int64 = 3 * 1024 * 1024
        #expect(ImageCompression.needsCompression(width: 4032, height: 3024, byteCount: 1000, mimeType: "image/heic"))
        #expect(ImageCompression.needsCompression(width: 1000, height: 800, byteCount: big, mimeType: "image/jpeg"))
        #expect(!ImageCompression.needsCompression(width: 2048, height: 800, byteCount: 1000, mimeType: "image/jpeg"))
        #expect(!ImageCompression.needsCompression(width: 4000, height: 4000, byteCount: big, mimeType: "image/gif"))
        #expect(ImageCompression.keepsOriginal(mimeType: "image/heic", originalRequested: true))
        #expect(!ImageCompression.keepsOriginal(mimeType: "image/heic", originalRequested: false))
        #expect(!ImageCompression.keepsOriginal(mimeType: "image/tiff", originalRequested: true))
    }

    @Test("选文件：超过 50 MB 跳过，最多 20 个")
    func selection() {
        let mb: Int64 = 1024 * 1024
        let one = CaptureLimits.select([60 * mb]) { $0 }
        #expect(one.kept.isEmpty)
        #expect(one.notices == ["文件太大（不能超过 50 MB）"])

        let many = CaptureLimits.select(Array(repeating: mb, count: 23) + [51 * mb, 50 * mb]) { $0 }
        #expect(many.kept.count == 20)
        #expect(many.tooLargeCount == 1)
        #expect(many.droppedCount == 4)
        #expect(many.notices == ["1 个文件超过 50 MB，已跳过", "一次最多保存 20 个，已保留前 20 个"])

        let unknown = CaptureLimits.select(["a"]) { _ in nil }
        #expect(unknown.kept == ["a"])
        #expect(unknown.notices.isEmpty)
    }

    @Test("EXIF 拍摄时间：有偏移按偏移，没有按手机时区")
    func exifTime() {
        let withOffset = ExifTime.date("2026:12:14 14:02:33", offset: "+08:00", fallbackTimeZone: .gmt)
        #expect(withOffset == Date(timeIntervalSince1970: 1_797_228_153))
        let negative = ExifTime.date("2026:12:14 01:02:33", offset: "-05:30", fallbackTimeZone: .gmt)
        // 01:02:33 -05:30 = 06:32:33 UTC，比上面的 06:02:33 UTC 晚半小时。
        #expect(negative == Date(timeIntervalSince1970: 1_797_228_153 + 1800))
        let local = ExifTime.date("2026:12:14 14:02:33\0", offset: nil, fallbackTimeZone: shanghai)
        #expect(local == withOffset)
        let badOffset = ExifTime.date("2026:12:14 14:02:33", offset: "0800", fallbackTimeZone: shanghai)
        #expect(badOffset == withOffset)
        #expect(ExifTime.date("2026:02:30 10:00:00", offset: nil, fallbackTimeZone: .gmt) == nil)
        #expect(ExifTime.date("0000:00:00 00:00:00", offset: nil, fallbackTimeZone: .gmt) == nil)
        #expect(ExifTime.date("2026-12-14 14:02:33", offset: nil, fallbackTimeZone: .gmt) == nil)
        #expect(ExifTime.date("    :  :     :  :  ", offset: nil, fallbackTimeZone: .gmt) == nil)
        #expect(ExifTime.date(nil, offset: "+08:00", fallbackTimeZone: .gmt) == nil)
    }

    @Test("录音时长显示")
    func clock() {
        #expect(RecordingLimits.clock(0) == "00:00")
        #expect(RecordingLimits.clock(187.9) == "03:07")
        #expect(RecordingLimits.clock(1200) == "20:00")
    }

    @Test("时间线按天分组，去掉重复")
    func grouping() {
        let today = Date(timeIntervalSince1970: 1_797_228_153)  // 12月14日 14:02 上海
        let records = [
            record(id: "3", at: today),
            record(id: "2", at: today.addingTimeInterval(-3600)),
            record(id: "2", at: today.addingTimeInterval(-3600)),
            record(id: "1", at: today.addingTimeInterval(-86_400)),
        ]
        let days = TimelineDay.group(records, now: today, timeZone: shanghai)
        #expect(days.map(\.title) == ["今天", "昨天"])
        #expect(days.map(\.key) == ["2026-12-14", "2026-12-13"])
        #expect(days[0].records.map(\.id) == ["3", "2"])
    }
}
