import CicadaDomain
import Foundation
import Observation
import UserNotifications
import os

/// 签名到期提醒：到期前一天用本地通知提醒重新安装。
///
/// 每次重新安装到期时间都会变，所以启动、回到前台、登录时都重新排一次（同一个标识符，排新的会替换旧的）。
/// 第一次排的时候申请通知权限（只在登录后申请，不在登录页上弹）。
@MainActor
@Observable
final class SigningReminder {
    /// 通知的标识符。
    static let identifier = "signing.expiry"
    private static let enabledKey = "settings.signingReminder"

    /// 签名到期时间；App 包里没有描述文件（模拟器、App Store 版）时为 nil，不显示签名一节。
    let expiry: SigningExpiry?
    /// 「到期前一天提醒我」（默认开）。
    private(set) var isEnabled: Bool
    /// 通知权限被关掉了（提醒发不出来）。
    private(set) var notificationsDenied = false

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "signing")
    /// 上一次重排（启动时回到前台和恢复登录几乎同时触发，一个接一个地排，免得同时弹两次权限请求）。
    @ObservationIgnored private var lastRun: Task<Void, Never>?

    init(expiry: SigningExpiry?, defaults: UserDefaults = .standard) {
        self.expiry = expiry
        self.defaults = defaults
        isEnabled = defaults.object(forKey: Self.enabledKey) as? Bool ?? true
    }

    /// 打开或关闭提醒，并按新的设置重排。
    func setEnabled(_ enabled: Bool, timeZone: TimeZone) {
        isEnabled = enabled
        defaults.set(enabled, forKey: Self.enabledKey)
        Task { await reschedule(timeZone: timeZone, askingPermission: enabled) }
    }

    /// 按当前的到期时间重排提醒（排在上一次重排之后）。
    ///
    /// - Parameters:
    ///   - timeZone: 正文里的到期时刻按这个时区写（用户时区）。
    ///   - askingPermission: 还没问过通知权限时问一次。
    func reschedule(timeZone: TimeZone, askingPermission: Bool) async {
        let previous = lastRun
        let run = Task {
            await previous?.value
            await schedule(timeZone: timeZone, askingPermission: askingPermission)
        }
        lastRun = run
        await run.value
    }

    private func schedule(timeZone: TimeZone, askingPermission: Bool) async {
        let center = UNUserNotificationCenter.current()
        guard isEnabled, let expiry, let fireDate = expiry.reminderDate(now: Date()) else {
            center.removePendingNotificationRequests(withIdentifiers: [Self.identifier])
            return
        }
        var status = await center.notificationSettings().authorizationStatus
        if status == .notDetermined, askingPermission {
            do {
                _ = try await center.requestAuthorization(options: [.alert, .sound])
            } catch {
                logger.error("申请通知权限失败：\(String(describing: error), privacy: .public)")
            }
            status = await center.notificationSettings().authorizationStatus
        }
        notificationsDenied = status == .denied
        guard status == .authorized || status == .provisional || status == .ephemeral else {
            center.removePendingNotificationRequests(withIdentifiers: [Self.identifier])
            return
        }

        let content = UNMutableNotificationContent()
        content.title = SigningExpiry.reminderTitle
        content.body = expiry.reminderBody(in: timeZone)
        content.sound = .default
        let components = Calendar.current.dateComponents(
            [.year, .month, .day, .hour, .minute, .second], from: fireDate)
        let trigger = UNCalendarNotificationTrigger(dateMatching: components, repeats: false)
        let request = UNNotificationRequest(identifier: Self.identifier, content: content, trigger: trigger)
        do {
            try await center.add(request)
            logger.info("签名到期提醒排在 \(fireDate, privacy: .public)")
        } catch {
            logger.error("排签名到期提醒失败：\(String(describing: error), privacy: .public)")
        }
    }
}
