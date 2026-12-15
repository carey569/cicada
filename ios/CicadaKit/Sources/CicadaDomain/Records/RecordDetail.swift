import Foundation

/// 记录详情：记录视图 + 一段正文 + 按类型的附加信息。
public struct RecordDetail: Sendable, Equatable, Identifiable {
    /// 记录本身。
    public let record: RecordItem
    /// 已经取到的正文。
    public let content: RecordContent
    /// 按类型的附加信息（语音分句、网页信息、PDF 分页、图片类型）。
    public let extras: RecordExtras

    /// 创建。
    public init(record: RecordItem, content: RecordContent, extras: RecordExtras) {
        self.record = record
        self.content = content
        self.extras = extras
    }

    /// 记录 ID。
    public var id: String { record.id }

    /// 接上正文的下一段（「加载更多正文」）。
    public func appendingContent(_ next: RecordContent) -> RecordDetail {
        RecordDetail(record: record, content: content.appending(next), extras: extras)
    }
}

/// 正文的一段。服务器按 Unicode 码点分段，单次最多 2 万字。
public struct RecordContent: Sendable, Equatable {
    /// 从 ``offset`` 开始的正文。
    public let text: String
    /// 这段的起点（码点）。
    public let offset: Int
    /// 正文总字数（码点）。
    public let totalCount: Int
    /// 还有下一段时，下一段的起点。
    public let nextOffset: Int?

    /// 创建。
    public init(text: String, offset: Int, totalCount: Int, nextOffset: Int?) {
        self.text = text
        self.offset = offset
        self.totalCount = totalCount
        self.nextOffset = nextOffset
    }

    /// 后面还有没取到的正文。
    public var hasMore: Bool { nextOffset != nil }

    /// 接上下一段（`next` 应当从 ``nextOffset`` 开始）：文字拼起来，下一段的起点用 `next` 的。
    public func appending(_ next: RecordContent) -> RecordContent {
        RecordContent(
            text: text + next.text,
            offset: offset,
            totalCount: next.totalCount,
            nextOffset: next.nextOffset
        )
    }
}

/// 按类型的附加信息。服务器给的是自由结构，认不出的部分为空，不影响详情显示。
public struct RecordExtras: Sendable, Equatable {
    /// 语音：时长和分句。
    public let audio: AudioTranscript?
    /// 链接：网页信息。
    public let web: WebPageInfo?
    /// PDF：每页在正文里的位置。
    public let pages: [PDFPageInfo]
    /// 图片：识别出的图片类型。
    public let image: ImageInfo?

    /// 创建。
    public init(
        audio: AudioTranscript? = nil,
        web: WebPageInfo? = nil,
        pages: [PDFPageInfo] = [],
        image: ImageInfo? = nil
    ) {
        self.audio = audio
        self.web = web
        self.pages = pages
        self.image = image
    }

    /// 什么都没有。
    public static let empty = RecordExtras()
}

/// 语音转写。
public struct AudioTranscript: Sendable, Equatable {
    /// 时长（毫秒）。
    public let durationMs: Int?
    /// 分句。
    public let utterances: [Utterance]

    /// 创建。
    public init(durationMs: Int?, utterances: [Utterance]) {
        self.durationMs = durationMs
        self.utterances = utterances
    }

    /// 时长（秒）。
    public var duration: TimeInterval? { durationMs.map { TimeInterval($0) / 1000 } }
}

/// 转写的一句话。
public struct Utterance: Sendable, Equatable {
    /// 开始（毫秒）。
    public let startMs: Int
    /// 结束（毫秒）。
    public let endMs: Int
    /// 文字。
    public let text: String

    /// 创建。
    public init(startMs: Int, endMs: Int, text: String) {
        self.startMs = startMs
        self.endMs = endMs
        self.text = text
    }
}

/// 链接抓到的网页信息。
public struct WebPageInfo: Sendable, Equatable {
    /// 跳转后的最终地址。
    public let finalURL: String?
    /// 网页标题。
    public let title: String?
    /// 网站名。
    public let siteName: String?
    /// 作者。
    public let author: String?
    /// 发布时间（网页上写的原样，格式不固定）。
    public let publishedAt: String?
    /// 规范地址。
    public let canonicalURL: String?
    /// 抓取失败的原因。
    public let error: String?
    /// 链接指向文件（如 PDF）时的文件信息。
    public let file: WebFileInfo?

    /// 创建。
    public init(
        finalURL: String?,
        title: String?,
        siteName: String?,
        author: String?,
        publishedAt: String?,
        canonicalURL: String?,
        error: String?,
        file: WebFileInfo?
    ) {
        self.finalURL = finalURL
        self.title = title
        self.siteName = siteName
        self.author = author
        self.publishedAt = publishedAt
        self.canonicalURL = canonicalURL
        self.error = error
        self.file = file
    }
}

/// 链接指向的文件。
public struct WebFileInfo: Sendable, Equatable {
    /// 文件名。
    public let name: String?
    /// 类型。
    public let mimeType: String?
    /// 字节数。
    public let byteCount: Int?

    /// 创建。
    public init(name: String?, mimeType: String?, byteCount: Int?) {
        self.name = name
        self.mimeType = mimeType
        self.byteCount = byteCount
    }
}

/// PDF 的一页在正文里的位置。
public struct PDFPageInfo: Sendable, Equatable {
    /// 页码（从 1 开始）。
    public let page: Int
    /// 在正文里的起点（码点）。
    public let charStart: Int
    /// 在正文里的终点（码点，不含）。
    public let charEnd: Int
    /// 这一页是扫描件，文字是识别出来的。
    public let isOCR: Bool
    /// 扫描件超过页数上限，这一页没识别。
    public let isSkipped: Bool

    /// 创建。
    public init(page: Int, charStart: Int, charEnd: Int, isOCR: Bool, isSkipped: Bool) {
        self.page = page
        self.charStart = charStart
        self.charEnd = charEnd
        self.isOCR = isOCR
        self.isSkipped = isSkipped
    }
}

/// 图片识别的附加信息。
public struct ImageInfo: Sendable, Equatable {
    /// 图片类型（如照片、截图、文档）。
    public let imageType: String?

    /// 创建。
    public init(imageType: String?) {
        self.imageType = imageType
    }
}

/// 删除记录的结果。
public struct RecordDeletion: Sendable, Equatable {
    /// 一并取消的、还没触发的提醒数。
    public let remindersCancelled: Int
    /// 保留的提醒数（已经响过、已完成的）。
    public let remindersKept: Int

    /// 创建。
    public init(remindersCancelled: Int, remindersKept: Int) {
        self.remindersCancelled = remindersCancelled
        self.remindersKept = remindersKept
    }
}
