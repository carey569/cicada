import Foundation

/// 记录的类型。
public enum RecordKind: String, Sendable, CaseIterable {
    /// 文字。
    case text
    /// 链接。
    case link
    /// 语音。
    case audio
    /// 图片。
    case image
    /// 文件（PDF、DOCX、TXT、Markdown 等）。
    case file
    /// 定期反思生成的小结 / 回顾。
    case insight

    /// 界面上的名字（和网页版一致）。
    public var label: String {
        switch self {
        case .text: "文字"
        case .link: "链接"
        case .audio: "语音"
        case .image: "图片"
        case .file: "文件"
        case .insight: "回顾"
        }
    }
}

/// 记录的加工状态。
public enum RecordStatus: String, Sendable, CaseIterable {
    /// 等待加工。
    case pending
    /// 加工中。
    case processing
    /// 已加工。
    case ready
    /// 加工失败。
    case failed

    /// 界面上的名字（和网页版一致）。
    public var label: String {
        switch self {
        case .pending: "等待处理"
        case .processing: "处理中"
        case .ready: "已处理"
        case .failed: "处理失败"
        }
    }

    /// 还在识别中（列表要定时刷新）。
    public var isProcessing: Bool { self == .pending || self == .processing }
}

/// 记录从哪里来。
public enum RecordOrigin: String, Sendable {
    /// 用户在「记」里录入。
    case capture
    /// 对话里让助手记下的。
    case chat
    /// 相册同步上传的照片。
    case photoSync = "photo_sync"
    /// 定期反思生成的 insight 记录。
    case reflection
}

/// 记录的警告：记录已经可用，但某一步没有完全成功（如链接没抓到、录音无声）。
public struct RecordWarning: Sendable, Hashable {
    /// 服务器给的警告代码，如 `link_fetch_failed`。
    public let code: String

    /// 创建。
    public init(code: String) {
        self.code = code
    }

    /// 给用户看的说明（和网页版一致）；不认识的代码返回 nil。
    public var message: String? { Self.messages[code] }

    /// 警告代码 → 说明。
    public static let messages: [String: String] = [
        "link_fetch_failed": "网页没抓取到，只保存了链接和附言",
        "link_fetch_blocked": "这个链接指向内网等受限地址，出于安全没有抓取",
        "silent_audio": "录音里没有识别到说话声",
        "pdf_encrypted": "PDF 已加密，没能提取文字",
        "pdf_ocr_truncated": "扫描件超过 20 页，只识别了前 20 页",
        "content_truncated": "正文太长，只保留了前 100 万字",
        "extraction_unsupported": "不认识的文件格式，只保存了文件",
        "enrich_failed": "标题和标签没生成，用了默认标题",
        "embedding_failed": "暂时只能按关键词搜到这条记录",
    ]
}

/// 最近一次加工失败的原因。
public struct RecordFailure: Sendable, Equatable {
    /// 错误码：`AUDIO_TOO_LONG`、`UNSUPPORTED_MEDIA_TYPE`、`RECORD_FILE_MISSING`、`RECORD_PROCESSING_FAILED`。
    public let code: String
    /// 服务器给的说明。
    public let message: String

    /// 创建。
    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}

/// 记录的原文件。路径都是服务器根路径下的绝对路径（如 `/api/v1/records/12/file`），用 HTTP 客户端带令牌请求。
public struct RecordFile: Sendable, Equatable {
    /// 上传时的文件名。
    public let name: String?
    /// 按文件头识别出的真实类型。
    public let mimeType: String
    /// 字节数。
    public let byteCount: Int
    /// 下载原文件。
    public let downloadPath: String
    /// 页面里显示图片用的地址：HEIC / HEIF 用服务器转好的 2048 像素 JPEG 预览，其它就是原文件。
    public let displayPath: String
    /// 缩略图（长边 480 像素，只有图片记录有）。
    public let thumbnailPath: String?

    /// 创建。
    public init(
        name: String?,
        mimeType: String,
        byteCount: Int,
        downloadPath: String,
        displayPath: String,
        thumbnailPath: String?
    ) {
        self.name = name
        self.mimeType = mimeType
        self.byteCount = byteCount
        self.downloadPath = downloadPath
        self.displayPath = displayPath
        self.thumbnailPath = thumbnailPath
    }

    /// 显示用的文件名（没有时为「文件」）。
    public var displayName: String {
        guard let name, !name.isEmpty else { return "文件" }
        return name
    }
}

/// 提醒的当前状态。
public enum ReminderState: String, Sendable {
    /// 等待触发。
    case active
    /// 已经响过。
    case fired
    /// 错过了。
    case missed
    /// 已完成。
    case done
    /// 已取消。
    case cancelled
}

/// 由这条记录创建的提醒（加工时自动创建，或用户采纳建议创建）。
public struct LinkedReminder: Sendable, Equatable, Identifiable {
    /// 提醒 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 当前状态；提醒服务暂时不可用时为 nil。
    public let state: ReminderState?
    /// 第一次提醒时间。
    public let fireAt: Date
    /// 下一次提醒时间（重复提醒）。
    public let nextFireAt: Date?
    /// 重复规则（RRULE）；单次提醒为 nil。
    public let rrule: String?
    /// true：加工时自动创建；false：用户采纳建议创建。
    public let isAutomatic: Bool

    /// 创建。
    public init(
        id: String,
        title: String,
        state: ReminderState?,
        fireAt: Date,
        nextFireAt: Date?,
        rrule: String?,
        isAutomatic: Bool
    ) {
        self.id = id
        self.title = title
        self.state = state
        self.fireAt = fireAt
        self.nextFireAt = nextFireAt
        self.rrule = rrule
        self.isAutomatic = isAutomatic
    }

    /// 显示的时间：下一次提醒，没有时用第一次的时间。
    public var displayTime: Date { nextFireAt ?? fireAt }

    /// 已取消。
    public var isCancelled: Bool { state == .cancelled }
}

/// 提醒建议：用户点「设为提醒」才创建。
public struct ReminderSuggestion: Sendable, Equatable, Identifiable {
    /// 建议 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 模型给出的时间（重复提醒是第一次的参考时间）。
    public let fireAt: Date
    /// 重复规则（RRULE）。
    public let rrule: String?
    /// 采纳后第一次提醒的时间（按规则算，农历以规则为准）；已采纳或算不出时为 nil。
    public let nextFireAt: Date?
    /// 备注。
    public let note: String
    /// 置信度（0–1）。
    public let confidence: Double
    /// 原文里对应的那句话。
    public let evidence: String
    /// 为什么没有自动创建（例如来自网页内容）。
    public let reason: String?
    /// 是否已采纳。
    public let isAccepted: Bool
    /// 采纳后创建的提醒 ID。
    public let reminderId: String?

    /// 创建。
    public init(
        id: String,
        title: String,
        fireAt: Date,
        rrule: String?,
        nextFireAt: Date?,
        note: String,
        confidence: Double,
        evidence: String,
        reason: String?,
        isAccepted: Bool,
        reminderId: String?
    ) {
        self.id = id
        self.title = title
        self.fireAt = fireAt
        self.rrule = rrule
        self.nextFireAt = nextFireAt
        self.note = note
        self.confidence = confidence
        self.evidence = evidence
        self.reason = reason
        self.isAccepted = isAccepted
        self.reminderId = reminderId
    }

    /// 显示的时间：采纳后第一次提醒的时间，算不出时退回模型给的时间（和网页版一致）。
    public var displayTime: Date { nextFireAt ?? fireAt }
}

/// 记录所在的相册。
public struct AlbumLink: Sendable, Equatable, Identifiable {
    /// 相册 ID。
    public let id: String
    /// 相册标题。
    public let title: String

    /// 创建。
    public init(id: String, title: String) {
        self.id = id
        self.title = title
    }
}

/// 搜索命中的片段和高亮。
public struct SearchMatch: Sendable, Equatable {
    /// 命中片段（纯文本）。
    public let snippet: String
    /// 高亮区间 `[start, end)`，按 Unicode 码点计，相对 ``snippet``（服务器给的原样）。
    public let highlights: [Range<Int>]

    /// 创建。
    public init(snippet: String, highlights: [Range<Int>]) {
        self.snippet = snippet
        self.highlights = highlights
    }

    /// 把码点区间换算成 ``snippet`` 里的字符串区间（按 `unicodeScalars` 计数）。
    ///
    /// 越界的部分截掉，空区间丢掉，结果按起点排好、互不重叠。
    public var highlightRanges: [Range<String.Index>] {
        let scalars = snippet.unicodeScalars
        let count = scalars.count
        var result: [Range<String.Index>] = []
        var lastEnd = 0
        for range in highlights.sorted(by: { $0.lowerBound < $1.lowerBound }) {
            let lower = max(range.lowerBound, lastEnd, 0)
            let upper = min(range.upperBound, count)
            guard lower < upper else { continue }
            let start = scalars.index(scalars.startIndex, offsetBy: lower)
            let end = scalars.index(start, offsetBy: upper - lower)
            result.append(start..<end)
            lastEnd = upper
        }
        return result
    }
}

/// 列表里的一条记录（记录视图，不含正文）。
public struct RecordItem: Sendable, Equatable, Identifiable {
    /// 没有标题时取正文前多少个字符。
    public static let fallbackTitleLength = 40

    /// 记录 ID。
    public let id: String
    /// 类型。
    public let kind: RecordKind
    /// 来源。
    public let origin: RecordOrigin
    /// 原文（不可变）。
    public let rawText: String
    /// 附言：链接类是原文去掉 URL，文件类是上传时附的文字。
    public let note: String
    /// 链接地址（链接类）。
    public let sourceURL: String?
    /// 原文件（语音、图片、文件类）。
    public let file: RecordFile?
    /// 服务器生成或用户改过的标题；没有时用 ``displayTitle``。
    public let title: String?
    /// 摘要。
    public let summary: String?
    /// 标签。
    public let tags: [String]
    /// 加工状态。
    public let status: RecordStatus
    /// 警告。
    public let warnings: [RecordWarning]
    /// 最近一次失败的原因。
    public let failure: RecordFailure?
    /// 现在能不能重试（以服务器判断为准）。
    public let isRetryable: Bool
    /// 由这条记录创建的提醒。
    public let reminders: [LinkedReminder]
    /// 提醒建议（含已采纳的，看 ``ReminderSuggestion/isAccepted``）。
    public let reminderSuggestions: [ReminderSuggestion]
    /// 用户记下的时间。
    public let capturedAt: Date
    /// 服务器收到的时间。
    public let createdAt: Date?
    /// 加工完成的时间。
    public let processedAt: Date?
    /// 照片的拍摄时间（EXIF）。
    public let takenAt: Date?
    /// 所在相册。
    public let album: AlbumLink?
    /// 搜索命中（只有带搜索词的列表有）。
    public let match: SearchMatch?

    /// 创建。
    public init(
        id: String,
        kind: RecordKind,
        origin: RecordOrigin,
        rawText: String,
        note: String,
        sourceURL: String?,
        file: RecordFile?,
        title: String?,
        summary: String?,
        tags: [String],
        status: RecordStatus,
        warnings: [RecordWarning],
        failure: RecordFailure?,
        isRetryable: Bool,
        reminders: [LinkedReminder],
        reminderSuggestions: [ReminderSuggestion],
        capturedAt: Date,
        createdAt: Date?,
        processedAt: Date?,
        takenAt: Date?,
        album: AlbumLink?,
        match: SearchMatch?
    ) {
        self.id = id
        self.kind = kind
        self.origin = origin
        self.rawText = rawText
        self.note = note
        self.sourceURL = sourceURL
        self.file = file
        self.title = title
        self.summary = summary
        self.tags = tags
        self.status = status
        self.warnings = warnings
        self.failure = failure
        self.isRetryable = isRetryable
        self.reminders = reminders
        self.reminderSuggestions = reminderSuggestions
        self.capturedAt = capturedAt
        self.createdAt = createdAt
        self.processedAt = processedAt
        self.takenAt = takenAt
        self.album = album
        self.match = match
    }

    /// 显示的标题（和网页版一致）：有标题用标题；否则附言或原文的前 40 个字；再没有用文件名、链接、类型名。
    public var displayTitle: String {
        if let title, !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return title
        }
        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = trimmedNote.isEmpty ? rawText.trimmingCharacters(in: .whitespacesAndNewlines) : trimmedNote
        if !text.isEmpty {
            return String(text.prefix(Self.fallbackTitleLength))
        }
        if let name = file?.name, !name.isEmpty {
            return name
        }
        if let sourceURL, !sourceURL.isEmpty {
            return sourceURL
        }
        return kind.label
    }

    /// 还在识别中。
    public var isProcessing: Bool { status.isProcessing }

    /// 还没采纳的提醒建议（已采纳的对应提醒已经在 ``reminders`` 里）。
    public var pendingSuggestions: [ReminderSuggestion] {
        reminderSuggestions.filter { !$0.isAccepted }
    }

    /// 有说明的警告文字（不认识的代码跳过）。
    public var warningMessages: [String] {
        warnings.compactMap(\.message)
    }
}

/// 列表或搜索结果的一页。
public struct RecordPage: Sendable, Equatable {
    /// 这一页的记录。
    public let items: [RecordItem]
    /// 总条数（搜索时最多 100）。
    public let total: Int
    /// 页码，从 1 开始。
    public let page: Int
    /// 每页条数。
    public let pageSize: Int
    /// 搜索时降级的检索路，含 `vector` 表示语义检索暂不可用、只按关键词搜。
    public let degraded: [String]

    /// 创建。
    public init(items: [RecordItem], total: Int, page: Int, pageSize: Int, degraded: [String]) {
        self.items = items
        self.total = total
        self.page = page
        self.pageSize = pageSize
        self.degraded = degraded
    }

    /// 后面还有没有下一页。
    public var hasMore: Bool { page * pageSize < total }

    /// 语义检索暂不可用（要显示提示条）。
    public var isSemanticSearchDegraded: Bool { !degraded.isEmpty }
}
