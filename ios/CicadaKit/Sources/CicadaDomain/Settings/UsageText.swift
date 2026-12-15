import Foundation

/// 「我」页上数字的写法（和网页版 `format-number.ts`、`format-date.ts` 一致）。
public enum UsageText {
    /// 金额，四舍五入到分：`12.3456` → `¥12.35`。
    public static func cny(_ amount: Decimal) -> String {
        var value = amount
        var rounded = Decimal()
        NSDecimalRound(&rounded, &value, 2, .plain)
        let cents = NSDecimalNumber(decimal: rounded * 100).int64Value
        let sign = cents < 0 ? "-" : ""
        let magnitude = cents.magnitude
        let fraction = magnitude % 100
        return "¥\(sign)\(magnitude / 100).\(fraction < 10 ? "0" : "")\(fraction)"
    }

    /// 比例：`0.83` → `83%`。
    public static func percent(_ ratio: Double) -> String {
        "\(Int((ratio * 100).rounded()))%"
    }

    /// 时长：不到 1 小时写分钟（`900` → `15 分钟`），否则写小时、保留 1 位小数（`11520` → `3.2 小时`）。
    public static func duration(seconds: Int) -> String {
        if seconds < 3600 {
            return "\(Int((Double(seconds) / 60).rounded())) 分钟"
        }
        let tenths = Int((Double(seconds) / 360).rounded())
        return "\(tenths / 10).\(tenths % 10) 小时"
    }

    /// 月份：`2026-12` → `12 月`；格式不对时原样返回。
    public static func monthLabel(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let value = Int(parts[1]) else { return month }
        return "\(value) 月"
    }
}

/// 文件大小的写法（和网页版 `formatBytes` 一致，另外超过 1 GB 时写 GB）。
public enum ByteCountText {
    /// `482113` → `471 KB`，`5_400_000` → `5.1 MB`。
    public static func format(_ bytes: Int64) -> String {
        let kilo: Int64 = 1024
        if bytes < kilo { return "\(bytes) B" }
        if bytes < kilo * kilo { return "\(Int((Double(bytes) / Double(kilo)).rounded())) KB" }
        if bytes < kilo * kilo * kilo { return "\(oneDecimal(Double(bytes) / Double(kilo * kilo))) MB" }
        return "\(oneDecimal(Double(bytes) / Double(kilo * kilo * kilo))) GB"
    }

    private static func oneDecimal(_ value: Double) -> String {
        let tenths = Int((value * 10).rounded())
        return "\(tenths / 10).\(tenths % 10)"
    }
}

extension UsageStats {
    /// 本月模型费用：`¥12.35`。
    public var totalCostText: String { UsageText.cny(totalCost) }

    /// 缓存命中率：`82%`；没有数据时为 nil。
    public var cacheHitText: String? { cacheHitRate.map(UsageText.percent) }

    /// 小标题里的月份：`12 月`。
    public var monthLabel: String { UsageText.monthLabel(month) }
}

extension SpeechUsage {
    /// 语音转写的时长和费用：`3.2 小时 · ¥1.20`。
    public var text: String { "\(UsageText.duration(seconds: seconds)) · \(UsageText.cny(cost))" }
}

extension ModelStatus {
    /// 服务商和模型：`deepseek / deepseek-chat`。
    public var modelName: String { "\(provider) / \(model)" }

    /// 不正常时的说明：`unreachable，配置的模型可能已下线`；正常时为 nil。
    public var problem: String? { isOK ? nil : "\(status)，配置的模型可能已下线" }
}
