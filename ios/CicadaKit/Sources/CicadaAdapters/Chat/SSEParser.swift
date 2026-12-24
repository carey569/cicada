import Foundation

/// 一条完整的 SSE 消息（事件名 + 原始 data 文本）。
public struct SSEMessage: Sendable, Equatable {
    /// 事件名；没有 `event:` 行时按规范为 `"message"`。
    public let event: String
    /// `data:` 行用 `\n` 拼接后的文本。
    public let data: String

    /// 创建。
    public init(event: String, data: String) {
        self.event = event
        self.data = data
    }
}

/// 增量 SSE（Server-Sent Events）逐行解析器（与网页版 `SseParser` 规则一致）。
///
/// - 兼容 `\n` 与 `\r\n` 换行；
/// - 空行派发一条消息；`:` 开头的注释（如 `: ping` 心跳）忽略；
/// - `event:` 设置事件名；多个 `data:` 行用 `\n` 拼接；冒号后最多去掉一个空格。
public struct SSEParser: Sendable {
    private var eventName = ""
    private var dataLines: [String] = []

    /// 创建。
    public init() {}

    /// 喂入一行（不含 `\n`，可选带尾部的 `\r`）；遇到空行且有 `data:` 时返回完整消息。
    public mutating func pushLine(_ rawLine: String) -> SSEMessage? {
        let line = rawLine.hasSuffix("\r") ? String(rawLine.dropLast()) : rawLine
        if line.isEmpty {
            return dispatch()
        }
        if line.hasPrefix(":") {
            return nil
        }
        let field: String
        var value: String
        if let colon = line.firstIndex(of: ":") {
            field = String(line[..<colon])
            value = String(line[line.index(after: colon)...])
            if value.hasPrefix(" ") {
                value.removeFirst()
            }
        } else {
            field = line
            value = ""
        }
        if field == "event" {
            eventName = value
        } else if field == "data" {
            dataLines.append(value)
        }
        return nil
    }

    /// 喂入一段可能包含多行的文本，返回其中所有完整消息（测试和分块解码用）。
    public mutating func pushChunk(_ chunk: String, buffer: inout String) -> [SSEMessage] {
        buffer += chunk
        var messages: [SSEMessage] = []
        while let newline = buffer.utf8.firstIndex(of: 0x0A) {
            let line = String(decoding: buffer.utf8[..<newline], as: UTF8.self)
            let afterNewline = buffer.utf8.index(after: newline)
            buffer = String(decoding: buffer.utf8[afterNewline...], as: UTF8.self)
            if let message = pushLine(line) {
                messages.append(message)
            }
        }
        return messages
    }

    /// 流结束时派发尚未遇到空行的最后一条消息。
    public mutating func finish(remainingLine: String = "") -> [SSEMessage] {
        var messages: [SSEMessage] = []
        if !remainingLine.isEmpty, let msg = pushLine(remainingLine) {
            messages.append(msg)
        }
        if let last = dispatch() {
            messages.append(last)
        }
        return messages
    }

    private mutating func dispatch() -> SSEMessage? {
        guard !dataLines.isEmpty else {
            eventName = ""
            return nil
        }
        let event = eventName.isEmpty ? "message" : eventName
        let data = dataLines.joined(separator: "\n")
        eventName = ""
        dataLines = []
        return SSEMessage(event: event, data: data)
    }
}
