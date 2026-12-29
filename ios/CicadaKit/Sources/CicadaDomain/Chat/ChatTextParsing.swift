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
    case table(headers: [String], rows: [[String]])
    case divider
    case bullet(level: Int, text: String)
    case numbered(level: Int, prefix: String, text: String)
    case quote(text: String)
    case paragraph(text: String)
}

/// Markdown 块级解析选项。
public struct MarkdownParseOptions: Sendable, Equatable {
    /// 把 OCR 转写里用 ` | ` 分隔单元格的连续行也识别成表格（这类文本没有标准 Markdown 表头分隔行）。
    public var infersOCRTables: Bool

    /// 创建。
    public init(infersOCRTables: Bool = false) {
        self.infersOCRTables = infersOCRTables
    }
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

    /// 提取文本里出现的所有记录引用 ID（支持 `[#123]`、`[#123, #456]`、`【#123】` 等写法）。
    ///
    /// 用于把记录正文（例如每日小结）里的引用全部渲染成可点击链接，而不用事先知道哪些 ID 有效。
    public static func citationIds(in text: String) -> Set<String> {
        guard !text.isEmpty, let regex = try? NSRegularExpression(pattern: citationGroupPattern) else {
            return []
        }
        let nsText = text as NSString
        var ids: Set<String> = []
        for match in regex.matches(in: text, range: NSRange(location: 0, length: nsText.length))
        where match.numberOfRanges >= 2 {
            ids.formUnion(parseIds(nsText.substring(with: match.range(at: 1))))
        }
        return ids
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

    /// 把 Markdown 文本拆成标题、代码块、表格、分隔线、列表、引用和段落，方便原生排版。
    public static func parseMarkdownBlocks(
        _ markdown: String,
        options: MarkdownParseOptions = MarkdownParseOptions()
    ) -> [MarkdownBlock] {
        let lines = markdown.replacingOccurrences(of: "\r\n", with: "\n").split(
            separator: "\n",
            omittingEmptySubsequences: false
        ).map(String.init)

        var blocks: [MarkdownBlock] = []
        var paragraphLines: [String] = []
        var quoteLines: [String] = []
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

        func flushQuote() {
            guard !quoteLines.isEmpty else { return }
            let joined = quoteLines.joined(separator: "\n").trimmingCharacters(in: .newlines)
            if !joined.isEmpty {
                blocks.append(.quote(text: joined))
            }
            quoteLines = []
        }

        var idx = 0
        while idx < lines.count {
            let line = lines[idx]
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
                idx += 1
                continue
            }

            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                flushParagraph()
                flushQuote()
                let marker = trimmed.hasPrefix("```") ? "```" : "~~~"
                inCodeBlock = true
                codeFence = marker
                let lang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                codeLanguage = lang.isEmpty ? nil : lang
                codeLines = []
                idx += 1
                continue
            }

            if trimmed.isEmpty {
                flushParagraph()
                flushQuote()
                idx += 1
                continue
            }

            // 连续引用行合并为一个引用块
            if trimmed.hasPrefix("> ") || trimmed == ">" {
                flushParagraph()
                let body = trimmed == ">" ? "" : String(trimmed.dropFirst(2))
                quoteLines.append(body)
                idx += 1
                continue
            } else {
                flushQuote()
            }

            // 分隔线（--- / *** / ___）
            if isHorizontalRule(trimmed) {
                flushParagraph()
                blocks.append(.divider)
                idx += 1
                continue
            }

            // Markdown 表格（表头行 + 分隔行 + 数据行）
            if idx + 1 < lines.count,
                let headers = parseTableRow(trimmed),
                isTableSeparator(lines[idx + 1].trimmingCharacters(in: .whitespaces), expectedColumns: headers.count)
            {
                flushParagraph()
                var rows: [[String]] = []
                var rowIndex = idx + 2
                while rowIndex < lines.count {
                    let candidate = lines[rowIndex].trimmingCharacters(in: .whitespaces)
                    guard !candidate.isEmpty, let cells = parseTableRow(candidate) else { break }
                    let normalized: [String]
                    if cells.count < headers.count {
                        normalized = cells + Array(repeating: "", count: headers.count - cells.count)
                    } else {
                        normalized = Array(cells.prefix(headers.count))
                    }
                    rows.append(normalized)
                    rowIndex += 1
                }
                blocks.append(.table(headers: headers, rows: rows))
                idx = rowIndex
                continue
            }

            // OCR 转写里的竖线表格没有表头分隔行，按连续竖线行还原（仅记录正文开启）。
            if options.infersOCRTables,
                let table = parseOCRLenientTable(lines: lines, from: idx)
            {
                flushParagraph()
                blocks.append(.table(headers: table.headers, rows: table.rows))
                idx = table.nextIndex
                continue
            }

            if let heading = parseHeading(trimmed) {
                flushParagraph()
                blocks.append(.heading(level: heading.level, text: heading.text))
                idx += 1
                continue
            }

            if let bullet = parseBullet(line) {
                flushParagraph()
                blocks.append(.bullet(level: bullet.level, text: bullet.text))
                idx += 1
                continue
            }

            if let numbered = parseNumbered(line) {
                flushParagraph()
                blocks.append(.numbered(level: numbered.level, prefix: numbered.prefix, text: numbered.text))
                idx += 1
                continue
            }

            paragraphLines.append(line)
            idx += 1
        }

        if inCodeBlock {
            blocks.append(.codeBlock(language: codeLanguage, code: codeLines.joined(separator: "\n")))
        } else {
            flushParagraph()
            flushQuote()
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

    private static func isHorizontalRule(_ trimmed: String) -> Bool {
        let stripped = trimmed.replacingOccurrences(of: " ", with: "")
        guard stripped.count >= 3 else { return false }
        return stripped.allSatisfy { $0 == "-" } || stripped.allSatisfy { $0 == "*" }
            || stripped.allSatisfy { $0 == "_" }
    }

    private static func parseTableRow(_ trimmed: String) -> [String]? {
        guard trimmed.contains("|") else { return nil }
        var body = trimmed
        if body.hasPrefix("|") { body.removeFirst() }
        if body.hasSuffix("|") { body.removeLast() }
        let cells = body.split(separator: "|", omittingEmptySubsequences: false).map {
            $0.trimmingCharacters(in: .whitespaces)
        }
        return cells.count >= 2 ? cells : nil
    }

    private static func isTableSeparator(_ trimmed: String, expectedColumns: Int) -> Bool {
        guard let cells = parseTableRow(trimmed), cells.count == expectedColumns else { return false }
        return cells.allSatisfy { cell in
            let cleaned = cell.trimmingCharacters(in: CharacterSet(charactersIn: ":"))
            return cleaned.count >= 3 && cleaned.allSatisfy { $0 == "-" }
        }
    }

    /// OCR 文本里的竖线行（`字段 | 值 | 说明`）：保留开头的空单元格，去掉行尾竖线。没有竖线时返回 nil。
    private static func parseOCRPipeCells(_ line: String) -> [String]? {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.contains("|") else { return nil }
        var body = trimmed
        if body.hasSuffix("|") { body.removeLast() }
        let cells = body.split(separator: "|", omittingEmptySubsequences: false).map {
            $0.trimmingCharacters(in: .whitespaces)
        }
        return cells.count >= 2 ? cells : nil
    }

    /// 形如 `【图片文字】` 的独立一行作为段落/表格边界。
    private static func isBracketHeading(_ trimmed: String) -> Bool {
        guard trimmed.count >= 3, trimmed.hasPrefix("【"), trimmed.hasSuffix("】") else { return false }
        let inner = trimmed.dropFirst().dropLast()
        return !inner.isEmpty && !inner.contains("【") && !inner.contains("】")
    }

    /// 把一段连续的 OCR 竖线行还原成表格：竖线行是新行，没有竖线的行接到上一行最后一列。
    private static func parseOCRLenientTable(
        lines: [String],
        from start: Int
    ) -> (headers: [String], rows: [[String]], nextIndex: Int)? {
        guard let headers = parseOCRPipeCells(lines[start]) else { return nil }

        // 表格的范围到空行或下一个 Markdown 块为止；范围里至少要有表头 + 一行。
        var end = start + 1
        while end < lines.count {
            let line = lines[end]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty
                || parseHeading(trimmed) != nil
                || trimmed.hasPrefix("```")
                || trimmed.hasPrefix("~~~")
                || trimmed.hasPrefix("> ")
                || trimmed == ">"
                || isHorizontalRule(trimmed)
                || parseBullet(line) != nil
                || parseNumbered(line) != nil
                || isBracketHeading(trimmed)
            {
                break
            }
            end += 1
        }

        let lastPipeIndex = stride(from: end - 1, through: start, by: -1).first {
            parseOCRPipeCells(lines[$0]) != nil
        }
        guard let lastPipeIndex, lastPipeIndex > start else { return nil }

        var headerCells = headers
        var rows: [[String]] = []
        for index in (start + 1)...lastPipeIndex {
            let line = lines[index]
            if let cells = parseOCRPipeCells(line) {
                rows.append(cells)
                continue
            }
            let continuation = line.trimmingCharacters(in: .whitespaces)
            guard !continuation.isEmpty else { continue }
            if var last = rows.popLast() {
                appendOCRContinuation(continuation, to: &last)
                rows.append(last)
            } else {
                appendOCRContinuation(continuation, to: &headerCells)
            }
        }

        let columns = max(headerCells.count, rows.map(\.count).max() ?? 0)
        if headerCells.count < columns {
            headerCells += Array(repeating: "", count: columns - headerCells.count)
        }
        let normalizedRows = rows.map { row in
            row.count < columns ? row + Array(repeating: "", count: columns - row.count) : row
        }
        return (headerCells, normalizedRows, lastPipeIndex + 1)
    }

    private static func appendOCRContinuation(_ text: String, to row: inout [String]) {
        guard let last = row.last else {
            row.append(text)
            return
        }
        row[row.count - 1] = last.isEmpty ? text : last + " " + text
    }

    private static func indentLevel(of line: String) -> (level: Int, trimmed: String) {
        var spaces = 0
        var index = line.startIndex
        while index < line.endIndex {
            if line[index] == " " {
                spaces += 1
            } else if line[index] == "\t" {
                spaces += 2
            } else {
                break
            }
            index = line.index(after: index)
        }
        return (min(spaces / 2, 3), String(line[index...]))
    }

    private static func parseBullet(_ line: String) -> (level: Int, text: String)? {
        let (level, trimmed) = indentLevel(of: line)
        for prefix in ["- ", "* ", "+ "] where trimmed.hasPrefix(prefix) {
            return (level, String(trimmed.dropFirst(prefix.count)))
        }
        return nil
    }

    private static func parseNumbered(_ line: String) -> (level: Int, prefix: String, text: String)? {
        let (level, trimmed) = indentLevel(of: line)
        var index = trimmed.startIndex
        while index < trimmed.endIndex, trimmed[index].isASCII, trimmed[index].isNumber {
            index = trimmed.index(after: index)
        }
        guard index > trimmed.startIndex, index < trimmed.endIndex, trimmed[index] == "." else { return nil }
        let afterDot = trimmed.index(after: index)
        guard afterDot < trimmed.endIndex, trimmed[afterDot] == " " else { return nil }
        let prefix = String(trimmed[...index])
        let text = String(trimmed[trimmed.index(after: afterDot)...])
        return (level, prefix, text)
    }
}
