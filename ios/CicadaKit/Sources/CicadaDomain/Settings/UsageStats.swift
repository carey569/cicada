import Foundation

/// 一个月的模型调用量和花费（`GET /usage-stats`）。
public struct UsageStats: Sendable, Equatable {
    /// 月份 `YYYY-MM`。
    public let month: String
    /// 月份和日期按这个时区划分（用户时区）。
    public let timeZoneIdentifier: String
    /// 币种（如 `CNY`）。
    public let currency: String
    /// 本月总花费（元）。
    public let totalCost: Decimal
    /// 对话类调用的缓存命中率（0–1）；没有数据时为 nil。
    public let cacheHitRate: Double?
    /// 各角色的用量。
    public let byRole: [RoleUsage]
    /// 每天的花费。
    public let daily: [DailyCost]
    /// 各角色的模型状态。
    public let modelStatus: [ModelStatus]

    /// 创建。
    public init(
        month: String,
        timeZoneIdentifier: String,
        currency: String,
        totalCost: Decimal,
        cacheHitRate: Double?,
        byRole: [RoleUsage],
        daily: [DailyCost],
        modelStatus: [ModelStatus]
    ) {
        self.month = month
        self.timeZoneIdentifier = timeZoneIdentifier
        self.currency = currency
        self.totalCost = totalCost
        self.cacheHitRate = cacheHitRate
        self.byRole = byRole
        self.daily = daily
        self.modelStatus = modelStatus
    }

    /// 语音识别的时长和花费（`asr` 角色合计）；本月没有语音时为 nil。
    public var speech: SpeechUsage? {
        let rows = byRole.filter { $0.role == "asr" }
        guard !rows.isEmpty else { return nil }
        return SpeechUsage(
            seconds: rows.reduce(0) { $0 + $1.audioSeconds },
            cost: rows.reduce(Decimal.zero) { $0 + $1.cost }
        )
    }
}

/// 语音识别的用量。
public struct SpeechUsage: Sendable, Equatable {
    /// 时长（秒）。
    public let seconds: Int
    /// 花费（元）。
    public let cost: Decimal

    /// 创建。
    public init(seconds: Int, cost: Decimal) {
        self.seconds = seconds
        self.cost = cost
    }
}

/// 一个角色（+ 调用类型）本月的用量。
public struct RoleUsage: Sendable, Equatable {
    /// 角色：agent、fast、vision、reflect、embedding、asr。
    public let role: String
    /// 调用类型：chat、embedding、asr。
    public let kind: String
    /// 调用次数。
    public let calls: Int
    /// 失败次数。
    public let errors: Int
    /// 输入 token。
    public let inputTokens: Int
    /// 命中缓存的输入 token。
    public let cacheHitTokens: Int
    /// 输出 token（含思考）。
    public let outputTokens: Int
    /// 思考 token。
    public let reasoningTokens: Int
    /// 语音时长（秒）。
    public let audioSeconds: Int
    /// 花费（元）。
    public let cost: Decimal

    /// 创建。
    public init(
        role: String,
        kind: String,
        calls: Int,
        errors: Int,
        inputTokens: Int,
        cacheHitTokens: Int,
        outputTokens: Int,
        reasoningTokens: Int,
        audioSeconds: Int,
        cost: Decimal
    ) {
        self.role = role
        self.kind = kind
        self.calls = calls
        self.errors = errors
        self.inputTokens = inputTokens
        self.cacheHitTokens = cacheHitTokens
        self.outputTokens = outputTokens
        self.reasoningTokens = reasoningTokens
        self.audioSeconds = audioSeconds
        self.cost = cost
    }
}

/// 一天的花费。
public struct DailyCost: Sendable, Equatable {
    /// 日期 `YYYY-MM-DD`（用户时区）。
    public let date: String
    /// 花费（元）。
    public let cost: Decimal

    /// 创建。
    public init(date: String, cost: Decimal) {
        self.date = date
        self.cost = cost
    }
}

/// 一个角色的模型状态。
public struct ModelStatus: Sendable, Equatable {
    /// 角色。
    public let role: String
    /// 服务商。
    public let provider: String
    /// 模型名。
    public let model: String
    /// 状态：ok、unchecked、model_missing、unreachable、auth_failed、dimension_mismatch。
    public let status: String
    /// 最近一次更新状态的时间。
    public let checkedAt: Date?
    /// 出错时的说明。
    public let detail: String?

    /// 创建。
    public init(role: String, provider: String, model: String, status: String, checkedAt: Date?, detail: String?) {
        self.role = role
        self.provider = provider
        self.model = model
        self.status = status
        self.checkedAt = checkedAt
        self.detail = detail
    }

    /// 正常。
    public var isOK: Bool { status == "ok" }
}
