import Foundation

/// 用户输入的标签（和网页版 `parseTags` 一致）。
public enum RecordTagInput {
    /// 一条记录最多几个标签（服务器的上限）。
    public static let maxCount = 10

    /// 除空白外的分隔符：英文逗号、中文逗号、顿号。
    private static let separators: Set<Character> = [",", "，", "、"]
    /// 标签开头要去掉的 `#`（含全角）。
    private static let hashes: Set<Character> = ["#", "＃"]

    /// 拆分：按空白、逗号、顿号拆开，去掉开头的 `#` 和首尾空白，丢掉空的，去重（保持顺序）。
    public static func parse(_ input: String) -> [String] {
        var result: [String] = []
        let pieces = input.split { $0.isWhitespace || separators.contains($0) }
        for piece in pieces {
            let tag = String(piece.drop { hashes.contains($0) }).trimmingCharacters(in: .whitespacesAndNewlines)
            if !tag.isEmpty, !result.contains(tag) {
                result.append(tag)
            }
        }
        return result
    }

    /// 编辑框的初值：`#工作 #会议`。
    public static func editingText(_ tags: [String]) -> String {
        tags.map { "#\($0)" }.joined(separator: " ")
    }

    /// 超过上限时的提示；没超过时为 nil。
    public static func validationMessage(_ tags: [String]) -> String? {
        tags.count > maxCount ? "标签最多 \(maxCount) 个" : nil
    }
}

/// 标题等有字数上限的输入。字数按 Unicode 码点算，和服务器（Python `len`）一致。
public enum TextLimit {
    /// 记录标题最多几个字。
    public static let recordTitle = 200
    /// 相册标题最多几个字。
    public static let albumTitle = 30

    /// 字数（码点）。
    public static func count(_ text: String) -> Int {
        text.unicodeScalars.count
    }

    /// 截到不超过 `limit` 个码点，不把一个字符（如带修饰的表情）截成两半。
    public static func clamp(_ text: String, to limit: Int) -> String {
        guard count(text) > limit else { return text }
        var result = ""
        var used = 0
        for character in text {
            let size = character.unicodeScalars.count
            guard used + size <= limit else { break }
            result.append(character)
            used += size
        }
        return result
    }

    /// 保存前的标题：去掉首尾空白；空的、没变的返回 nil（不用保存）。
    public static func titleToSave(_ draft: String, current: String, limit: Int) -> String? {
        let value = clamp(draft.trimmingCharacters(in: .whitespacesAndNewlines), to: limit)
        guard !value.isEmpty, value != current else { return nil }
        return value
    }
}

/// 长正文的折叠规则（和网页版 `RecordContentView` 一致）：超过 1500 字或 30 行时折叠。
public enum RecordTextCollapse {
    /// 超过这么多字折叠。
    public static let maxCharacters = 1500
    /// 超过这么多行折叠。
    public static let maxLines = 30

    /// 要不要折叠。
    public static func isLong(_ text: String) -> Bool {
        lineCount(text) > maxLines || text.count > maxCharacters
    }

    /// 折叠时显示的开头：前 30 行，最多 1500 字，末尾加「…」。不用折叠时原样返回。
    public static func preview(_ text: String) -> String {
        guard isLong(text) else { return text }
        var end = text.endIndex
        var lines = 0
        var index = text.startIndex
        while index < text.endIndex {
            if text[index].isNewline {
                lines += 1
                if lines == maxLines {
                    end = index
                    break
                }
            }
            index = text.index(after: index)
        }
        let head = text[..<end].prefix(maxCharacters)
        let trimmed = head.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed + "…"
    }

    /// 行数（换行符个数 + 1）。
    static func lineCount(_ text: String) -> Int {
        text.reduce(1) { $1.isNewline ? $0 + 1 : $0 }
    }
}

/// 库里用的数字写法（和网页版一致）。
public enum LibraryFormat {
    /// 文件大小：`512 B`、`471 KB`、`3.2 MB`。
    public static func byteSize(_ bytes: Int) -> String {
        if bytes < 1024 { return "\(max(bytes, 0)) B" }
        if bytes < 1024 * 1024 { return "\(Int((Double(bytes) / 1024).rounded())) KB" }
        return String(format: "%.1f MB", Double(bytes) / 1024 / 1024)
    }

    /// 播放时长：`00:42`、`12:05`、`1:02:03`。
    public static func duration(_ seconds: TimeInterval) -> String {
        let total = seconds.isFinite ? max(0, Int(seconds)) : 0
        let hours = total / 3600
        let minutes = (total % 3600) / 60
        let rest = total % 60
        let tail = "\(pad(minutes)):\(pad(rest))"
        return hours > 0 ? "\(hours):\(tail)" : tail
    }

    private static func pad(_ value: Int) -> String {
        value < 10 ? "0\(value)" : "\(value)"
    }
}
