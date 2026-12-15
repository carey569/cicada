import Foundation

/// 搜索片段里的一段文字：命中的（要高亮）或普通的。
public struct HighlightSegment: Sendable, Equatable {
    /// 文字。
    public let text: String
    /// 是不是命中的词。
    public let isHighlighted: Bool

    /// 创建。
    public init(text: String, isHighlighted: Bool) {
        self.text = text
        self.isHighlighted = isHighlighted
    }
}

extension SearchMatch {
    /// 按高亮区间把片段切成几段（区间按 `unicodeScalars` 计数换算，见 ``highlightRanges``）。
    ///
    /// 拼起来就是原片段；空的段不出现。
    public var segments: [HighlightSegment] {
        let scalars = snippet.unicodeScalars
        var result: [HighlightSegment] = []
        var cursor = scalars.startIndex
        for range in highlightRanges {
            if cursor < range.lowerBound {
                result.append(
                    HighlightSegment(text: Self.text(scalars[cursor..<range.lowerBound]), isHighlighted: false))
            }
            result.append(HighlightSegment(text: Self.text(scalars[range]), isHighlighted: true))
            cursor = range.upperBound
        }
        if cursor < scalars.endIndex {
            result.append(HighlightSegment(text: Self.text(scalars[cursor...]), isHighlighted: false))
        }
        return result
    }

    private static func text(_ slice: Substring.UnicodeScalarView) -> String {
        String(Substring(slice))
    }
}

extension RecordItem {
    /// 同一条记录换一个搜索命中（详情页改了标题、标签后，回到搜索结果时保留原来的片段）。
    public func replacingMatch(_ match: SearchMatch?) -> RecordItem {
        RecordItem(
            id: id,
            kind: kind,
            origin: origin,
            rawText: rawText,
            note: note,
            sourceURL: sourceURL,
            file: file,
            title: title,
            summary: summary,
            tags: tags,
            status: status,
            warnings: warnings,
            failure: failure,
            isRetryable: isRetryable,
            reminders: reminders,
            reminderSuggestions: reminderSuggestions,
            capturedAt: capturedAt,
            createdAt: createdAt,
            processedAt: processedAt,
            takenAt: takenAt,
            album: album,
            match: match
        )
    }

    /// 列表里的状态说明：已处理时为 nil；识别中是「处理中…」；失败是「处理失败」（和网页版一致）。
    public var listStatusText: String? {
        switch status {
        case .ready: nil
        case .pending, .processing: "处理中…"
        case .failed: status.label
        }
    }

    /// 详情页的失败说明：`处理失败：<原因>`，原因用错误码对应的提示，没有登记时用服务器的说明。
    ///
    /// - Parameter messages: 错误码 → 提示（App 传 `ErrorMessages.table`）。
    public func failureText(messages: [String: String]) -> String? {
        guard status == .failed else { return nil }
        guard let failure else { return "处理失败：原因未知" }
        return "处理失败：\(messages[failure.code] ?? failure.message)"
    }

    /// 详情页的警告：认识的用说明，不认识的显示代码（和网页版一致）。
    public var warningTexts: [String] {
        warnings.map { $0.message ?? $0.code }
    }
}
