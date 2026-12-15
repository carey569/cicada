import Foundation

/// 上传失败后的退避（和网页版一致）：2 秒、4 秒、8 秒……最长 5 分钟，一直重试。
public struct CaptureRetryPolicy: Sendable, Equatable {
    /// 第一次失败后等多久（秒）。
    public let baseDelay: TimeInterval
    /// 最长等多久（秒）。
    public let maxDelay: TimeInterval

    /// 默认：2 秒起每次翻倍，最长 5 分钟。
    public static let standard = CaptureRetryPolicy(baseDelay: 2, maxDelay: 300)

    /// 创建。
    public init(baseDelay: TimeInterval, maxDelay: TimeInterval) {
        self.baseDelay = baseDelay
        self.maxDelay = maxDelay
    }

    /// 第 `attempt` 次失败（从 1 开始）之后要等的秒数。
    public func delay(afterAttempt attempt: Int) -> TimeInterval {
        // 指数封顶在 30，免得失败很多次后 2 的幂溢出成无穷大。
        let exponent = Double(min(max(attempt - 1, 0), 30))
        return min(baseDelay * pow(2, exponent), maxDelay)
    }
}

/// 待上传队列的规则。
public enum CaptureRules {
    /// 不可重试的错误码（和网页版一致）：再传一次也不会成功，标为失败，由用户重试或删除。
    public static let permanentFailureCodes: Set<String> = [
        "FILE_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
        "AUDIO_TOO_LONG",
        "INVALID_ARGUMENT",
        "PAYLOAD_TOO_LARGE",
        "CONFLICT",
        CaptureErrorCode.localFileMissing,
    ]

    /// 这个错误码是不是不可重试。
    public static func isPermanentFailure(code: String) -> Bool {
        permanentFailureCodes.contains(code)
    }
}

/// 上传限制（和网页版一致）。
public enum CaptureLimits {
    /// 单个文件最大 50 MB。
    public static let maxFileBytes: Int64 = 50 * 1024 * 1024
    /// 一次最多选 20 个（每个文件都会存成一条记录、各做一次识别）。
    public static let maxBatchFiles = 20

    /// 从选中的文件里挑出能保存的：超过 50 MB 的跳过，最多保留前 20 个。
    ///
    /// - Parameters:
    ///   - items: 选中的文件。
    ///   - size: 取文件的字节数；取不到时返回 nil（不当作超限）。
    public static func select<Item>(_ items: [Item], size: (Item) -> Int64?) -> AttachmentSelection<Item> {
        let fitting = items.filter { (size($0) ?? 0) <= maxFileBytes }
        return AttachmentSelection(
            kept: Array(fitting.prefix(maxBatchFiles)),
            chosenCount: items.count,
            tooLargeCount: items.count - fitting.count,
            droppedCount: max(fitting.count - maxBatchFiles, 0)
        )
    }
}

/// 一次选择的结果：保留哪些、跳过了几个、要提示什么。
public struct AttachmentSelection<Item> {
    /// 保留的（最多 20 个）。
    public let kept: [Item]
    /// 一共选了几个。
    public let chosenCount: Int
    /// 超过 50 MB 跳过的个数。
    public let tooLargeCount: Int
    /// 超过 20 个丢掉的个数。
    public let droppedCount: Int

    /// 要给用户的提示（和网页版一致）。
    public var notices: [String] {
        var notices: [String] = []
        if tooLargeCount > 0 {
            notices.append(chosenCount == 1 ? "文件太大（不能超过 50 MB）" : "\(tooLargeCount) 个文件超过 50 MB，已跳过")
        }
        if droppedCount > 0 {
            let limit = CaptureLimits.maxBatchFiles
            notices.append("一次最多保存 \(limit) 个，已保留前 \(limit) 个")
        }
        return notices
    }
}

/// 链接识别：去掉首尾空白后整段是一个 http(s) 链接时，提示「将保存为链接」（真正的类型由服务器判断）。
public enum CaptureLink {
    /// 是不是只有一个 http(s) 链接。
    public static func isSingleLink(_ text: String) -> Bool {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let lowered = value.lowercased()
        guard lowered.hasPrefix("http://") || lowered.hasPrefix("https://") else { return false }
        guard !value.unicodeScalars.contains(where: { CharacterSet.whitespacesAndNewlines.contains($0) }) else {
            return false
        }
        // URL(string:) 会把中文等字符编码后再解析，和浏览器的 new URL() 一样能认出主机名。
        guard let host = URL(string: value)?.host(), !host.isEmpty else { return false }
        return true
    }
}

/// 文件命名。
public enum CaptureNaming {
    /// 录音的文件名：`录音-20261215-142233.m4a`。
    public static func recordingFileName(at date: Date, timeZone: TimeZone) -> String {
        "录音-\(timestamp(date, timeZone: timeZone)).m4a"
    }

    /// 没有名字的文件（如拍照）的文件名：`照片-20261215-142233.jpg`。
    public static func fileName(prefix: String, at date: Date, timeZone: TimeZone, extension ext: String) -> String {
        let base = "\(prefix)-\(timestamp(date, timeZone: timeZone))"
        return ext.isEmpty ? base : "\(base).\(ext)"
    }

    /// 压缩成 JPEG 后的文件名：扩展名换成 `.jpg`（和网页版一致）。
    public static func jpegName(_ name: String) -> String {
        guard let dot = name.lastIndex(of: "."), dot != name.startIndex else { return "\(name).jpg" }
        return "\(name[..<dot]).jpg"
    }

    /// 文件名里的时间：`20261215-142233`。
    public static func timestamp(_ date: Date, timeZone: TimeZone) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let parts = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        func pad(_ value: Int?, _ width: Int = 2) -> String {
            let text = String(value ?? 0)
            return text.count >= width ? text : String(repeating: "0", count: width - text.count) + text
        }
        return
            "\(pad(parts.year, 4))\(pad(parts.month))\(pad(parts.day))-\(pad(parts.hour))\(pad(parts.minute))\(pad(parts.second))"
    }
}

/// 照片压缩规则（和网页版一致）：长边缩到 2048 像素、JPEG 质量 0.85；本来就不超过 2048 像素且小于 2 MB 的不压缩。
public enum ImageCompression {
    /// 长边最多多少像素。
    public static let maxEdge = 2048
    /// JPEG 质量。
    public static let quality = 0.85
    /// 小于这个大小、尺寸也不超的不压缩。
    public static let smallFileBytes: Int64 = 2 * 1024 * 1024
    /// 选「原图」时可以原样上传的类型（服务器能直接接收的）；其它类型仍转成 JPEG。
    public static let originalMimeTypes: Set<String> = [
        "image/jpeg", "image/png", "image/webp", "image/gif", "image/heic",
    ]

    /// 等比缩放后的尺寸；长边不超过 ``maxEdge`` 时原样返回。
    public static func fittedSize(width: Int, height: Int) -> (width: Int, height: Int) {
        let longEdge = max(width, height)
        guard longEdge > maxEdge, longEdge > 0 else { return (width, height) }
        let scale = Double(maxEdge) / Double(longEdge)
        return (max(1, Int((Double(width) * scale).rounded())), max(1, Int((Double(height) * scale).rounded())))
    }

    /// 要不要压缩：GIF 不压（保留动图）；长边超过 2048 或文件不小于 2 MB 时压。
    public static func needsCompression(width: Int, height: Int, byteCount: Int64, mimeType: String) -> Bool {
        if mimeType == "image/gif" { return false }
        return max(width, height) > maxEdge || byteCount >= smallFileBytes
    }

    /// 选了「原图」时这种类型能不能原样上传。
    public static func keepsOriginal(mimeType: String, originalRequested: Bool) -> Bool {
        originalRequested && originalMimeTypes.contains(mimeType)
    }
}

/// 录音的时长限制（和网页版一致）。
public enum RecordingLimits {
    /// 不到 1 秒的当作误触，丢弃。
    public static let minimumDuration: TimeInterval = 1
    /// 19 分钟时提示「还剩 1 分钟」。
    public static let warningDuration: TimeInterval = 19 * 60
    /// 20 分钟自动保存（服务器的录音上限）。
    public static let maximumDuration: TimeInterval = 20 * 60

    /// 录音条上的时长：`03:07`。
    public static func clock(_ seconds: TimeInterval) -> String {
        let total = max(Int(seconds), 0)
        let minutes = total / 60
        let rest = total % 60
        return "\(minutes < 10 ? "0" : "")\(minutes):\(rest < 10 ? "0" : "")\(rest)"
    }
}

/// EXIF 里的拍摄时间。
public enum ExifTime {
    /// 把 EXIF 的 `2026:12:15 14:22:33` 和偏移 `+08:00` 换成时间。
    ///
    /// 没有偏移时按 `fallbackTimeZone`（手机时区）理解；格式不对或日期不存在时返回 nil。
    public static func date(_ text: String?, offset: String?, fallbackTimeZone: TimeZone) -> Date? {
        guard let text else { return nil }
        let bytes = Array(text.utf8)
        guard bytes.count >= 19 else { return nil }
        func number(_ range: Range<Int>) -> Int? {
            var value = 0
            for byte in bytes[range] {
                guard (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte) else { return nil }
                value = value * 10 + Int(byte - UInt8(ascii: "0"))
            }
            return value
        }
        let colon = UInt8(ascii: ":")
        guard bytes[4] == colon, bytes[7] == colon, bytes[13] == colon, bytes[16] == colon,
            bytes[10] == UInt8(ascii: " ") || bytes[10] == UInt8(ascii: "T"),
            let year = number(0..<4), let month = number(5..<7), let day = number(8..<10),
            let hour = number(11..<13), let minute = number(14..<16), let second = number(17..<19),
            year > 0
        else { return nil }
        let zone = offset.flatMap(timeZone(offset:)) ?? fallbackTimeZone
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        let components = DateComponents(year: year, month: month, day: day, hour: hour, minute: minute, second: second)
        guard components.isValidDate(in: calendar), let date = calendar.date(from: components) else { return nil }
        return date
    }

    /// `+08:00`、`-05:30` → 时区；格式不对时返回 nil。
    static func timeZone(offset: String) -> TimeZone? {
        let value = offset.trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "\0")))
        let parts = value.split(separator: ":", omittingEmptySubsequences: false)
        guard value.utf8.count == 6, parts.count == 2, let sign = value.first, sign == "+" || sign == "-",
            let hours = Int(parts[0].dropFirst()), let minutes = Int(parts[1]),
            parts[0].count == 3, parts[1].count == 2, (0...18).contains(hours), (0..<60).contains(minutes)
        else { return nil }
        let seconds = (hours * 3600 + minutes * 60) * (sign == "-" ? -1 : 1)
        return TimeZone(secondsFromGMT: seconds)
    }
}
