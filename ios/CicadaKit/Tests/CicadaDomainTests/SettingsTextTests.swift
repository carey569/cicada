import CicadaDomain
import Foundation
import Testing

private let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .gmt

/// 上海时间的某一刻。
private func at(_ year: Int, _ month: Int, _ day: Int, _ hour: Int = 0, _ minute: Int = 0) -> Date {
    let components = DateComponents(
        calendar: DisplayDate.calendar(in: shanghai), timeZone: shanghai, year: year, month: month, day: day,
        hour: hour, minute: minute)
    return components.date ?? Date(timeIntervalSince1970: 0)
}

private func money(_ text: String) -> Decimal {
    Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")) ?? .zero
}

@Suite("用量的写法")
struct UsageTextTests {
    @Test("金额四舍五入到分")
    func cny() {
        #expect(UsageText.cny(money("12.345600")) == "¥12.35")
        #expect(UsageText.cny(money("12.344")) == "¥12.34")
        #expect(UsageText.cny(money("0")) == "¥0.00")
        #expect(UsageText.cny(money("0.004")) == "¥0.00")
        #expect(UsageText.cny(money("0.005")) == "¥0.01")
        #expect(UsageText.cny(money("3.1")) == "¥3.10")
        #expect(UsageText.cny(money("1234.5")) == "¥1234.50")
    }

    @Test("比例、时长、月份")
    func numbers() {
        #expect(UsageText.percent(0.83) == "83%")
        #expect(UsageText.percent(0) == "0%")
        #expect(UsageText.percent(1) == "100%")
        #expect(UsageText.duration(seconds: 0) == "0 分钟")
        #expect(UsageText.duration(seconds: 900) == "15 分钟")
        #expect(UsageText.duration(seconds: 3599) == "60 分钟")
        #expect(UsageText.duration(seconds: 3600) == "1.0 小时")
        #expect(UsageText.duration(seconds: 11_520) == "3.2 小时")
        #expect(UsageText.monthLabel("2026-12") == "12 月")
        #expect(UsageText.monthLabel("2026-03") == "3 月")
        #expect(UsageText.monthLabel("abc") == "abc")
    }

    @Test("一个月的用量：总费用、缓存命中、语音、模型状态")
    func stats() {
        let stats = UsageStats(
            month: "2026-12",
            timeZoneIdentifier: "Asia/Shanghai",
            currency: "CNY",
            totalCost: money("12.3456"),
            cacheHitRate: 0.82,
            byRole: [
                RoleUsage(
                    role: "asr", kind: "asr", calls: 3, errors: 0, inputTokens: 0, cacheHitTokens: 0, outputTokens: 0,
                    reasoningTokens: 0, audioSeconds: 7000, cost: money("0.7")),
                RoleUsage(
                    role: "asr", kind: "asr", calls: 1, errors: 0, inputTokens: 0, cacheHitTokens: 0, outputTokens: 0,
                    reasoningTokens: 0, audioSeconds: 4520, cost: money("0.5")),
            ],
            daily: [],
            modelStatus: [
                ModelStatus(
                    role: "agent", provider: "deepseek", model: "deepseek-chat", status: "ok", checkedAt: nil,
                    detail: nil),
                ModelStatus(
                    role: "vision", provider: "qwen", model: "qwen-vl", status: "unreachable", checkedAt: nil,
                    detail: "timeout"),
            ]
        )
        #expect(stats.totalCostText == "¥12.35")
        #expect(stats.cacheHitText == "82%")
        #expect(stats.monthLabel == "12 月")
        #expect(stats.speech?.text == "3.2 小时 · ¥1.20")
        #expect(stats.modelStatus[0].modelName == "deepseek / deepseek-chat")
        #expect(stats.modelStatus[0].problem == nil)
        #expect(stats.modelStatus[1].problem == "unreachable，配置的模型可能已下线")

        let empty = UsageStats(
            month: "2026-12", timeZoneIdentifier: "Asia/Shanghai", currency: "CNY", totalCost: .zero,
            cacheHitRate: nil, byRole: [], daily: [], modelStatus: [])
        #expect(empty.cacheHitText == nil)
        #expect(empty.speech == nil)
    }
}

@Suite("导出进度")
struct ExportProgressTests {
    @Test("文件大小")
    func bytes() {
        #expect(ByteCountText.format(0) == "0 B")
        #expect(ByteCountText.format(1023) == "1023 B")
        #expect(ByteCountText.format(482_113) == "471 KB")
        #expect(ByteCountText.format(5_400_000) == "5.1 MB")
        #expect(ByteCountText.format(3 * 1024 * 1024 * 1024 / 2) == "1.5 GB")
    }

    @Test("知道和不知道总大小")
    func progress() {
        let unknown = ExportProgress(receivedBytes: 1_258_291, expectedBytes: -1)
        #expect(unknown.expectedBytes == nil)
        #expect(unknown.fraction == nil)
        #expect(unknown.text == "已下载 1.2 MB")

        let known = ExportProgress(receivedBytes: 512 * 1024, expectedBytes: 2 * 1024 * 1024)
        #expect(known.fraction == 0.25)
        #expect(known.text == "已下载 512 KB / 2.0 MB")
        #expect(ExportProgress(receivedBytes: 10, expectedBytes: 5).fraction == 1)
    }
}

@Suite("设备列表的写法")
struct DeviceTextTests {
    private let now = at(2026, 12, 15, 10, 30)

    private func device(
        id: String = "1",
        lastUsedAt: Date? = nil,
        syncEnabled: Bool = false,
        seenAt: Date? = nil,
        current: Bool = false
    ) -> Device {
        Device(
            id: id, name: "iPhone", scope: .app, createdAt: at(2026, 12, 1, 9), lastUsedAt: lastUsedAt,
            photoSyncEnabled: syncEnabled, photoSyncSeenAt: seenAt, isCurrent: current)
    }

    @Test("最近使用")
    func usage() {
        #expect(device(lastUsedAt: at(2026, 12, 15, 9, 5)).usageText(now: now, in: shanghai) == "最近使用 今天 09:05")
        #expect(device().usageText(now: now, in: shanghai) == "12月1日 09:00 登录，还没用过")
    }

    @Test("同步状态")
    func sync() {
        #expect(device().syncText(now: now, in: shanghai) == "没开自动同步")
        #expect(device(syncEnabled: true).syncText(now: now, in: shanghai) == "自动同步开着，还没有同步过")
        #expect(
            device(syncEnabled: true, seenAt: at(2026, 12, 14, 20)).syncText(now: now, in: shanghai)
                == "自动同步开着，最近同步 昨天 20:00")
    }

    @Test("同步停了的提示：只在开着自动同步、超过 3 天时有；本机的说法不一样")
    func idle() {
        #expect(device(syncEnabled: false).idleWarning(now: now) == nil)
        #expect(device(syncEnabled: true, seenAt: at(2026, 12, 13, 10)).idleWarning(now: now) == nil)
        let other = device(syncEnabled: true, seenAt: at(2026, 12, 11, 10))
        #expect(other.idleWarning(now: now)?.hasPrefix("已经 4 天没有同步：可能是签名过期了") == true)
        let mine = device(syncEnabled: true, seenAt: at(2026, 12, 11, 10), current: true)
        #expect(mine.idleWarning(now: now) == "已经 4 天没有同步：连上 Wi-Fi 后打开「相册同步」看看")
        // 没同步过时从登录时间算起。
        #expect(device(syncEnabled: true).idleWarning(now: now)?.hasPrefix("已经 14 天") == true)
    }

    @Test("本机排在最前面")
    func order() {
        let devices = [device(id: "a"), device(id: "b", current: true), device(id: "c")]
        #expect(Device.displayOrder(devices).map(\.id) == ["b", "a", "c"])
    }
}
