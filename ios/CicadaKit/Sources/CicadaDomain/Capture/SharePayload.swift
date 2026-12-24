import Foundation

/// 分享扩展里的文本与链接拼装规则。
public enum ShareTextComposer {
    /// 判断是不是可保存的网页链接（http/https 且有主机名）。
    public static func isWebURL(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return false }
        guard let host = url.host(), !host.isEmpty else { return false }
        return true
    }

    /// 规范化网页链接字符串；不是 http(s) 链接时返回 nil。
    public static func normalizedWebURLString(_ url: URL) -> String? {
        guard isWebURL(url) else { return nil }
        let value = url.absoluteString.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }

    /// 把分享来的网页链接与用户补充的附言拼成 `POST /api/v1/records` 的 `text`。
    ///
    /// 附言为空时只发送纯链接，服务器会识别为链接记录并自动抓标题和摘要；
    /// 附言非空时拼成「链接 + 换行 + 附言」，服务器同样按单个链接识别并保留附言。
    public static func composeLink(url: String, note: String) -> String {
        let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedNote.isEmpty { return trimmedURL }
        return "\(trimmedURL)\n\(trimmedNote)"
    }

    /// 清理纯文本内容；全空白时返回 nil。
    public static func composeText(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}

/// 分享扩展支持的文件类型与批量筛选规则（和网页版、主 App「记」一致）。
public enum ShareFileSupport {
    /// 支持的扩展名（不含点，小写）。
    public static let supportedExtensions: Set<String> = [
        // 图片
        "jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "bmp", "tif", "tiff",
        // 音频
        "m4a", "mp3", "wav", "ogg", "oga", "opus", "flac", "aac", "webm", "amr", "caf",
        // 文档
        "pdf", "docx", "txt", "md", "markdown",
    ]

    /// 文档类 MIME 白名单（图片和音频按 `image/`、`audio/` 前缀判断）。
    public static let supportedDocumentMimeTypes: Set<String> = [
        "application/pdf",
        "text/plain",
        "text/markdown",
        "text/x-markdown",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ]

    /// 按 MIME 类型判断是不是支持的文件。
    public static func isSupportedMimeType(_ mimeType: String) -> Bool {
        let normalized =
            mimeType.split(separator: ";").first.map {
                String($0).trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            } ?? ""
        if normalized.hasPrefix("image/") || normalized.hasPrefix("audio/") { return true }
        return supportedDocumentMimeTypes.contains(normalized)
    }

    /// 按文件名和 MIME 类型判断是否支持；MIME 缺失或为 `application/octet-stream` 时回退看扩展名。
    public static func isSupported(fileName: String, mimeType: String?) -> Bool {
        if let mimeType {
            let normalized =
                mimeType.split(separator: ";").first.map {
                    String($0).trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                } ?? ""
            if !normalized.isEmpty, normalized != "application/octet-stream" {
                return isSupportedMimeType(normalized)
            }
        }
        let ext = (fileName as NSString).pathExtension.lowercased()
        return !ext.isEmpty && supportedExtensions.contains(ext)
    }

    /// 从分享进来的文件里筛出能上传的：先过滤不支持的类型，再按 50 MB / 最多 20 个规则筛选。
    public static func select<Item>(
        _ items: [Item],
        fileName: (Item) -> String,
        mimeType: (Item) -> String?,
        size: (Item) -> Int64?
    ) -> ShareFileSelection<Item> {
        var supported: [Item] = []
        var unsupportedCount = 0
        for item in items {
            if isSupported(fileName: fileName(item), mimeType: mimeType(item)) {
                supported.append(item)
            } else {
                unsupportedCount += 1
            }
        }
        let batch = CaptureLimits.select(supported, size: size)
        return ShareFileSelection(
            kept: batch.kept,
            chosenCount: items.count,
            unsupportedCount: unsupportedCount,
            tooLargeCount: batch.tooLargeCount,
            droppedCount: batch.droppedCount
        )
    }
}

/// 分享文件的筛选结果：保留哪些、跳过哪些以及给用户的提示。
public struct ShareFileSelection<Item> {
    /// 保留下来可保存的文件（最多 20 个）。
    public let kept: [Item]
    /// 一共收到多少个文件。
    public let chosenCount: Int
    /// 不支持类型的文件数。
    public let unsupportedCount: Int
    /// 超过 50 MB 的文件数。
    public let tooLargeCount: Int
    /// 超过 20 个被截断的文件数。
    public let droppedCount: Int

    /// 给用户展示的中文提示。
    public var notices: [String] {
        var messages: [String] = []
        if unsupportedCount > 0 {
            if chosenCount == 1 {
                messages.append("暂不支持这类文件（支持图片、音频、PDF、DOCX、TXT、Markdown）")
            } else {
                messages.append("\(unsupportedCount) 个不支持的文件已跳过")
            }
        }
        if tooLargeCount > 0 {
            if chosenCount == 1 {
                messages.append("文件太大（不能超过 50 MB）")
            } else {
                messages.append("\(tooLargeCount) 个文件超过 50 MB，已跳过")
            }
        }
        if droppedCount > 0 {
            let limit = CaptureLimits.maxBatchFiles
            messages.append("一次最多保存 \(limit) 个，已保留前 \(limit) 个")
        }
        return messages
    }
}
