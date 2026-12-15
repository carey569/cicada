import CicadaDomain
import Foundation

/// 用量统计接口。
public protocol UsageStatsGateway: Sendable {
    /// 某个月的用量和模型状态（`GET /usage-stats?month=YYYY-MM`）。
    ///
    /// - Parameter month: `YYYY-MM`；nil 表示当月（服务器按用户时区算）。
    func usageStats(month: String?) async throws -> UsageStats
}
