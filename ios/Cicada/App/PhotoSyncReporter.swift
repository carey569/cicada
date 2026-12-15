import CicadaApplication
import Foundation
import os

/// 把「自动同步」开关报告给服务器（`PATCH /devices/current`），服务器据此判断「同步停了」要不要提醒。
///
/// 记下每台设备最后报告成功的值，和当前开关不一样时才报告：登录后、开关变化时、回到前台时各调用一次，
/// 上次没报告成功（比如没网）的会在下次补上。
@MainActor
final class PhotoSyncReporter {
    private let engine: SyncEngine
    private let devices: any DevicesGateway
    private let defaults: UserDefaults
    private let logger = Logger(subsystem: "ai.cicada", category: "sync")
    private var isRunning = false
    private var needsRerun = false

    init(engine: SyncEngine, devices: any DevicesGateway, defaults: UserDefaults = .standard) {
        self.engine = engine
        self.devices = devices
        self.defaults = defaults
    }

    /// 需要时报告当前开关（同一时间只有一个在跑，跑的时候又被调用就再跑一轮）。
    func reportIfNeeded() async {
        guard !isRunning else {
            needsRerun = true
            return
        }
        isRunning = true
        defer { isRunning = false }
        repeat {
            needsRerun = false
            await reportOnce()
        } while needsRerun
    }

    private func reportOnce() async {
        guard let credential = try? await engine.credential(),
            let enabled = try? await engine.settings().enabled
        else { return }
        let key = "photoSync.reported.\(credential.server.host() ?? "")#\(credential.deviceId)"
        if defaults.object(forKey: key) as? Bool == enabled { return }
        do {
            try await devices.setPhotoSyncEnabled(enabled)
            defaults.set(enabled, forKey: key)
            logger.info("已向服务器报告自动同步：\(enabled)")
        } catch {
            logger.notice("报告自动同步开关失败，下次再试：\(String(describing: error), privacy: .public)")
        }
    }
}
