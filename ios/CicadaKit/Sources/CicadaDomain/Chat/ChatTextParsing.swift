import Foundation

/// 个人信息高亮切分的一段文字（和网页版 `highlight-items.ts` 一致）。
public struct SensitiveHighlightSegment: Sendable, Equatable {
    /// 在原文中的起始字符偏移。
    public let start: Int
    /// 文字内容。
    public let text: String
    /// 个人信息类别；普通文字为 nil。
    public let kind: String?

    /// 创建。
    public init(start: Int, text: String, kind: String?) {
        self.start = start
        self.text = text
        self.kind = kind
    }
}

/// 回答正文引用切分的一段（普通文字或记录引用）。
public enum CitationSegment: Sendable, Equatable {
    case text(String)
    case citation(recordId: String)
}

/// Markdown 正文的块级结构（用于原生 SwiftUI 渲染，无需第三方依赖）。
public enum MarkdownBlock: Sendable, Equatable {
    case heading(level: Int, text: String)
    case codeBlock(language: String?, code: String)
    case bullet(text: String)
    case numbered(prefix: String, text: String)
    case quote(text: String)
    case paragraph(text: String)
}

/// 对话文本解析工具：个人信息高亮、内联引用识别、Markdown 引用链接改写与块级拆分。
public enum ChatTextParsing {
    /// 内联引用点击时用的自定义 URL scheme：`cicada-record://<recordId>`。
    public static let citationURLScheme = "cicada-record"

    /// 从自定义引用 URL 提取记录 ID。
    public static func recordId(from url: URL) -> String? {
        guard url.scheme?.lowercased() == citationURLScheme else { return nil }
        if let host = url.host(), !host.isEmpty { return host }
        let path = url.path().trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return path.isEmpty ? nil : path
    }

    // MARK: - 个人信息高亮（highlight-items.ts）

    /// 把待发出的内容切成段，标出其中的个人信息（同一片段出现几次标几次；重叠时取先出现、再取更长的）。
    public static func highlightSensitive(content: String, items: [SensitiveItem]) -> [SensitiveHighlightSegment] {
        guard !content.isEmpty else { return [] }
        struct Mark {
            let start: String.Index
            let end: String.Index
            let kind: String
        }
        var marks: [Mark] = []
        for item in items where !item.text.isEmpty {
            var searchStart = content.startIndex
            while searchStart < content.endIndex,
                let range = content.range(of: item.text, range: searchStart..<content.endIndex)
            {
                marks.append(Mark(start: range.lowerBound, end: range.upperBound, kind: item.kind))
                searchStart = range.upperBound
            }
        }
        marks.sort { lhs, rhs in
            if lhs.start != rhs.start { return lhs.start < rhs.start }
            return lhs.end > rhs.end
        }

        var segments: [SensitiveHighlightSegment] = []
        var cursor = content.startIndex
        var offset = 0
        for mark in marks {
            if mark.start < cursor { continue }
            if mark.start > cursor {
                let plain = String(content[cursor..<mark.start])
                segments.append(SensitiveHighlightSegment(start: offset, text: plain, kind: nil))
                offset += plain.count
            }
            let matched = String(content[mark.start..<mark.end])
            segments.append(SensitiveHighlightSegment(start: offset, text: matched, kind: mark.kind))
            offset += matched.count
            cursor = mark.end
        }
        if cursor < content.endIndex {
            let tail = String(content[cursor..<content.endIndex])
            segments.append(SensitiveHighlightSegment(start: offset, text: tail, kind: nil))
        }
        return segments
    }

    // MARK: - 内联引用识别（remark-citations.ts）

    private static let citationGroupPattern = #"[\[【［]([#＃]\d+(?:\s*[,，、]\s*[#＃]\d+)*)[\]】］]"#

    /// 把普通文字里的 `[#123]`、`[#123, #456]`、`【#123】` 切成普通文字和引用（只有 `knownIds` 里的才算引用）。
    public static func splitCitations(_ text: String, knownIds: Set<String>) -> [CitationSegment] {
        guard !text.isEmpty, !knownIds.isEmpty,
            let regex = try? NSRegularExpression(pattern: citationGroupPattern)
        else {
            return text.isEmpty ? [] : [.text(text)]
        }

        let nsText = text as NSString
        let matches = regex.matches(in: text, range: NSRange(location: 0, length: nsText.length))
        guard !matches.isEmpty else { return [.text(text)] }

        var parts: [CitationSegment] = []
        func pushText(_ value: String) {
            guard !value.isEmpty else { return }
            if case .text(let previous) = parts.last {
                parts[parts.count - 1] = .text(previous + value)
            } else {
                parts.append(.text(value))
            }
        }

        var cursor = 0
        for match in matches {
            guard match.numberOfRanges >= 2 else { continue }
            let inner = nsText.substring(with: match.range(at: 1))
            let ids = parseIds(inner)
            guard ids.contains(where: { knownIds.contains($0) }) else { continue }
            if match.range.location > cursor {
                pushText(nsText.substring(with: NSRange(location: cursor, length: match.range.location - cursor)))
            }
            for (index, id) in ids.enumerated() {
                if index > 0 { pushText(" ") }
                if knownIds.contains(id) {
                    parts.append(.citation(recordId: id))
                } else {
                    pushText("[#\(id)]")
                }
            }
            cursor = match.range.location + match.range.length
        }
        if cursor < nsText.length {
            pushText(nsText.substring(from: cursor))
        }
        return parts
    }

    /// 把单段行内 Markdown 里的已知引用（跳过行内代码 `` `...` `` 和已有 `[...](...)` 链接）改写成 `[#id](cicada-record://id)`。
    public static func inlineMarkdownWithCitationLinks(_ text: String, knownIds: Set<String>) -> String {
        guard !knownIds.isEmpty, !text.isEmpty else { return text }
        var result = ""
        var plainBuffer = ""
        var index = text.startIndex

        func flushPlain() {
            guard !plainBuffer.isEmpty else { return }
            for segment in splitCitations(plainBuffer, knownIds: knownIds) {
                switch segment {
                case .text(let value):
                    result += value
                case .citation(let recordId):
                    result += "[#\(recordId)](\(citationURLScheme)://\(recordId))"
                }
            }
            plainBuffer = ""
        }

        while index < text.endIndex {
            let char = text[index]
            // 跳过行内代码 `...`
            if char == "`" {
                var tickEnd = index
                while tickEnd < text.endIndex, text[tickEnd] == "`" {
                    tickEnd = text.index(after: tickEnd)
                }
                let fence = String(text[index..<tickEnd])
                if let closing = text.range(of: fence, range: tickEnd..<text.endIndex) {
                    flushPlain()
                    result += text[index..<closing.upperBound]
                    index = closing.upperBound
                    continue
                }
            }
            // 跳过已有 Markdown 链接 [label](url)（支持 label 内嵌套方括号，如 [说明 [#12]](url)）
            if char == "[", let linkEnd = matchMarkdownLinkEnd(in: text, from: index) {
                flushPlain()
                result += text[index..<linkEnd]
                index = linkEnd
                continue
            }
            plainBuffer.append(char)
            index = text.index(after: index)
        }
        flushPlain()
        return result
    }

    // MARK: - Markdown 块级拆分

    /// 把 Markdown 文本拆成标题、代码块、列表、引用和段落，方便原生排版。
    public static func parseMarkdownBlocks(_ markdown: String) -> [MarkdownBlock] {
        let lines = markdown.replacingOccurrences(of: "\r\n", with: "\n").split(
            separator: "\n",
            omittingEmptySubsequences: false
        )
        var blocks: [MarkdownBlock] = []
        var paragraphLines: [String] = []
        var inCodeBlock = false
        var codeFence = ""
        var codeLanguage: String?
        var codeLines: [String] = []

        func flushParagraph() {
            guard !paragraphLines.isEmpty else { return }
            let joined = paragraphLines.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !joined.isEmpty {
                blocks.append(.paragraph(text: joined))
            }
            paragraphLines = []
        }

        for rawLine in lines {
            let line = String(rawLine)
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if inCodeBlock {
                if trimmed.hasPrefix(codeFence) {
                    blocks.append(.codeBlock(language: codeLanguage, code: codeLines.joined(separator: "\n")))
                    inCodeBlock = false
                    codeFence = ""
                    codeLanguage = nil
                    codeLines = []
                } else {
                    codeLines.append(line)
                }
                continue
            }

            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                flushParagraph()
                let marker = trimmed.hasPrefix("```") ? "```" : "~~~"
                inCodeBlock = true
                codeFence = marker
                let lang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                codeLanguage = lang.isEmpty ? nil : lang
                codeLines = []
                continue
            }

            if trimmed.isEmpty {
                flushParagraph()
                continue
            }

            if let heading = parseHeading(trimmed) {
                flushParagraph()
                blocks.append(.heading(level: heading.level, text: heading.text))
                continue
            }

            if trimmed.hasPrefix("> ") || trimmed == ">" {
                flushParagraph()
                let body = trimmed == ">" ? "" : String(trimmed.dropFirst(2))
                blocks.append(.quote(text: body))
                continue
            }

            if let bullet = parseBullet(trimmed) {
                flushParagraph()
                blocks.append(.bullet(text: bullet))
                continue
            }

            if let numbered = parseNumbered(trimmed) {
                flushParagraph()
                blocks.append(.numbered(prefix: numbered.prefix, text: numbered.text))
                continue
            }

            paragraphLines.append(line)
        }

        if inCodeBlock {
            blocks.append(.codeBlock(language: codeLanguage, code: codeLines.joined(separator: "\n")))
        } else {
            flushParagraph()
        }
        return blocks
    }

    // MARK: - 内部

    private static func matchMarkdownLinkEnd(in text: String, from start: String.Index) -> String.Index? {
        var depth = 0
        var cursor = start
        while cursor < text.endIndex {
            let ch = text[cursor]
            if ch == "[" {
                depth += 1
            } else if ch == "]" {
                depth -= 1
                if depth == 0 {
                    let afterBracket = text.index(after: cursor)
                    guard afterBracket < text.endIndex, text[afterBracket] == "(" else { return nil }
                    var parenDepth = 0
                    var p = afterBracket
                    while p < text.endIndex {
                        if text[p] == "(" {
                            parenDepth += 1
                        } else if text[p] == ")" {
                            parenDepth -= 1
                            if parenDepth == 0 {
                                return text.index(after: p)
                            }
                        }
                        p = text.index(after: p)
                    }
                    return nil
                }
            }
            cursor = text.index(after: cursor)
        }
        return nil
    }

    private static func parseIds(_ inner: String) -> [String] {
        inner
            .split { $0 == "," || $0 == "，" || $0 == "、" }
            .map { part in
                let trimmed = part.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix("#") || trimmed.hasPrefix("＃") {
                    return String(trimmed.dropFirst())
                }
                return trimmed
            }
            .filter { !$0.isEmpty }
    }

    private static func parseHeading(_ line: String) -> (level: Int, text: String)? {
        var level = 0
        var index = line.startIndex
        while index < line.endIndex, line[index] == "#", level < 6 {
            level += 1
            index = line.index(after: index)
        }
        guard level > 0, index < line.endIndex, line[index] == " " else { return nil }
        let text = String(line[line.index(after: index)...]).trimmingCharacters(in: .whitespaces)
        return text.isEmpty ? nil : (level, text)
    }

    private static func parseBullet(_ line: String) -> String? {
        for prefix in ["- ", "* ", "+ "] where line.hasPrefix(prefix) {
            return String(line.dropFirst(prefix.count))
        }
        return nil
    }

    private static func parseNumbered(_ line: String) -> (prefix: String, text: String)? {
        var index = line.startIndex
        while index < line.endIndex, line[index].isASCII, line[index].isNumber {
            index = line.index(after: index)
        }
        guard index > line.startIndex, index < line.endIndex, line[index] == "." else { return nil }
        let afterDot = line.index(after: index)
        guard afterDot < line.endIndex, line[afterDot] == " " else { return nil }
        let prefix = String(line[...index])
        let text = String(line[line.index(after: afterDot)...])
        return (prefix, text)
    }
}
