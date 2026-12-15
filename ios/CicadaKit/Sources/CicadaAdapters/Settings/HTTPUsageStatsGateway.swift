import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP 实现的用量统计接口。
public struct HTTPUsageStatsGateway: UsageStatsGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func usageStats(month: String?) async throws -> UsageStats {
        var query = APIQuery()
        query.add("month", month)
        return try await client.send(.get("/api/v1/usage-stats", query: query), as: UsageStatsDTO.self).toDomain()
    }
}

/// 用量统计（`UsageStatsOut`）。金额是 Decimal 字符串。
struct UsageStatsDTO: Decodable {
    let month: String
    let timezone: String
    let currency: String
    let totalCost: String
    let cacheHitRate: Double?
    let byRole: [RoleDTO]
    let daily: [DailyDTO]
    let modelStatus: [ModelStatusDTO]

    struct RoleDTO: Decodable {
        let role: String
        let kind: String
        let calls: Int
        let errors: Int
        let inputTokens: Int
        let cacheHitTokens: Int
        let outputTokens: Int
        let reasoningTokens: Int
        let audioSeconds: Int
        let cost: String
    }

    struct DailyDTO: Decodable {
        let date: String
        let cost: String
    }

    struct ModelStatusDTO: Decodable {
        let role: String
        let provider: String
        let model: String
        let status: String
        let checkedAt: Date?
        let detail: String?
    }

    func toDomain() -> UsageStats {
        UsageStats(
            month: month,
            timeZoneIdentifier: timezone,
            currency: currency,
            totalCost: Self.money(totalCost),
            cacheHitRate: cacheHitRate,
            byRole: byRole.map {
                RoleUsage(
                    role: $0.role,
                    kind: $0.kind,
                    calls: $0.calls,
                    errors: $0.errors,
                    inputTokens: $0.inputTokens,
                    cacheHitTokens: $0.cacheHitTokens,
                    outputTokens: $0.outputTokens,
                    reasoningTokens: $0.reasoningTokens,
                    audioSeconds: $0.audioSeconds,
                    cost: Self.money($0.cost)
                )
            },
            daily: daily.map { DailyCost(date: $0.date, cost: Self.money($0.cost)) },
            modelStatus: modelStatus.map {
                ModelStatus(
                    role: $0.role,
                    provider: $0.provider,
                    model: $0.model,
                    status: $0.status,
                    checkedAt: $0.checkedAt,
                    detail: $0.detail
                )
            }
        )
    }

    /// Decimal 字符串（总是用 `.` 作小数点）→ Decimal；格式不对时为 0。
    static func money(_ text: String) -> Decimal {
        Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")) ?? .zero
    }
}
