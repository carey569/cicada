import Foundation

/// RFC 3339 时间（接口里的时间都是这个格式）。
public enum RFC3339 {
    private static let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
    private static let whole = Date.ISO8601FormatStyle()

    /// 解析，带不带小数秒（服务器给的是微秒）、`Z` 或 `+08:00` 都可以；格式不对返回 nil。
    public static func date(from text: String) -> Date? {
        var value = text
        // RFC 3339 允许日期和时间之间用小写 t 或空格。
        if let separator = value.index(value.startIndex, offsetBy: 10, limitedBy: value.endIndex),
            separator < value.endIndex, value[separator] == " " || value[separator] == "t"
        {
            value.replaceSubrange(separator...separator, with: "T")
        }
        return (try? fractional.parse(value)) ?? (try? whole.parse(value))
    }

    /// 格式化成带时区偏移的写法，如 `2026-12-14T16:05:09+08:00`（UTC 写成 `Z`），精确到秒。
    ///
    /// - Parameter timeZone: 偏移按哪个时区写（不影响表示的时刻），默认手机当前时区。
    public static func string(from date: Date, timeZone: TimeZone = .current) -> String {
        date.formatted(Date.ISO8601FormatStyle(timeZoneSeparator: .colon, timeZone: timeZone))
    }
}

/// 接口 JSON 的编解码器：字段已经是 camelCase，时间是 RFC 3339。
public enum APIJSON {
    /// 解码器。
    public static func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .custom { decoder in
            let container = try decoder.singleValueContainer()
            let text = try container.decode(String.self)
            guard let date = RFC3339.date(from: text) else {
                throw DecodingError.dataCorruptedError(in: container, debugDescription: "不是 RFC 3339 时间：\(text)")
            }
            return date
        }
        return decoder
    }

    /// 编码器；时间写成带 `timeZone` 偏移的 RFC 3339。
    public static func makeEncoder(timeZone: TimeZone = .current) -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .custom { date, encoder in
            var container = encoder.singleValueContainer()
            try container.encode(RFC3339.string(from: date, timeZone: timeZone))
        }
        return encoder
    }
}

extension KeyedDecodingContainer {
    /// 宽松地读一个可选字段：没有、是 null、类型不对都返回 nil（用于服务器的自由结构，如记录的 `extras`）。
    func lenient<Value: Decodable>(_ type: Value.Type, forKey key: Key) -> Value? {
        (try? decodeIfPresent(type, forKey: key)) ?? nil
    }
}
