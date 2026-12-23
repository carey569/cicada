import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import UserNotifications
import os

/// 提醒的 iOS 本地通知中心：权限检查、排程同步、测试通知、通知点击跳转与通知按钮（完成 / 推迟）。
///
/// 免费 Apple ID 签名不能用远程推送（APNs），因此把即将到期的正式提醒和提前提醒排成本地通知。
/// 只管理标识符以 `reminder.` 开头的通知，不触碰签名到期提醒 `signing.expiry`。
@MainActor
@Observable
final class ReminderNotificationCenter {
    nonisolated static let dueCategoryIdentifier = "reminder.due"
    nonisolated static let advanceCategoryIdentifier = "reminder.advance"
    nonisolated static let completeActionIdentifier = "reminder.action.complete"
    nonisolated static let snooze10mActionIdentifier = "reminder.action.snooze10m"
    nonisolated static let snooze1hActionIdentifier = "reminder.action.snooze1h"
    nonisolated static let reminderIdUserInfoKey = "reminderId"

    private static let enabledKey = "settings.reminderLocalNotifications"

    /// 「在这台手机发提醒通知」开关（默认开）。
    private(set) var isEnabled: Bool
    /// 系统通知权限是否被拒绝。
    private(set) var notificationsDenied = false
    /// 当前已排进本机的待响提醒通知条数。
    private(set) var scheduledCount = 0
    /// 是否正在发送测试通知。
    private(set) var isSendingTest = false

    /// 点击通知横幅后要打开的提醒 ID。
    @ObservationIgnored var onOpenReminder: ((String) -> Void)?

    @ObservationIgnored private let gateway: any RemindersGateway
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada", category: "reminder-notifications")
    @ObservationIgnored private let delegateProxy = NotificationDelegateProxy()
    @ObservationIgnored private var lastRun: Task<Void, Never>?

    init(gateway: any RemindersGateway, defaults: UserDefaults = .standard) {
        self.gateway = gateway
        self.defaults = defaults
        isEnabled = defaults.object(forKey: Self.enabledKey) as? Bool ?? true
        delegateProxy.owner = self
    }

    /// 启动时注册通知类别（正式提醒带「完成 / 10 分钟后 / 1 小时后」，提前提醒不带按钮）并挂载代理。
    func configureCategoriesAndDelegate() {
        let center = UNUserNotificationCenter.current()
        let complete = UNNotificationAction(
            identifier: Self.completeActionIdentifier,
            title: "完成",
            options: []
        )
        let snooze10m = UNNotificationAction(
            identifier: Self.snooze10mActionIdentifier,
            title: "10 分钟后",
            options: []
        )
        let snooze1h = UNNotificationAction(
            identifier: Self.snooze1hActionIdentifier,
            title: "1 小时后",
            options: []
        )
        let dueCategory = UNNotificationCategory(
            identifier: Self.dueCategoryIdentifier,
            actions: [complete, snooze10m, snooze1h],
            intentIdentifiers: [],
            options: []
        )
        let advanceCategory = UNNotificationCategory(
            identifier: Self.advanceCategoryIdentifier,
            actions: [],
            intentIdentifiers: [],
            options: []
        )
        center.setNotificationCategories([dueCategory, advanceCategory])
        center.delegate = delegateProxy
    }

    /// 切换「在这台手机发提醒通知」开关，并立即重排或清空。
    func setEnabled(_ enabled: Bool) {
        isEnabled = enabled
        defaults.set(enabled, forKey: Self.enabledKey)
        Task {
            await sync(askingPermission: enabled)
            if enabled {
                await AppEnvironment.shared.background.scheduleAll()
            }
        }
    }

    /// 从服务器拉取即将到期的提醒，重排本机本地通知（串行排队，避免并发重排互相覆盖）。
    func sync(askingPermission: Bool) async {
        let previous = lastRun
        let run = Task {
            await previous?.value
            await performSync(askingPermission: askingPermission)
        }
        lastRun = run
        await run.value
    }

    /// 清空所有已排程的提醒通知（退出登录或关闭开关时）。
    func clearScheduled() async {
        let center = UNUserNotificationCenter.current()
        let pending = await center.pendingNotificationRequests()
        let ids = pending.map(\.identifier).filter {
            ReminderNotificationPlanner.isScheduledReminderIdentifier($0)
                || $0 == ReminderNotificationPlanner.testIdentifier
        }
        if !ids.isEmpty {
            center.removePendingNotificationRequests(withIdentifiers: ids)
        }
        scheduledCount = 0
    }

    /// 发一条 1 秒后弹出的测试通知；返回失败提示（成功返回 nil）。
    func sendTestNotification() async -> String? {
        guard !isSendingTest else { return nil }
        isSendingTest = true
        defer { isSendingTest = false }

        let center = UNUserNotificationCenter.current()
        let granted = await ensureAuthorization(center: center, askingPermission: true)
        guard granted else {
            return "通知权限已关闭，请先到系统「设置」里允许 Cicada 发送通知"
        }

        let content = UNMutableNotificationContent()
        content.title = "Cicada 测试通知"
        content.body = "如果你看到这条通知，说明这台手机可以正常收到提醒。"
        content.sound = .default
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 1, repeats: false)
        let request = UNNotificationRequest(
            identifier: ReminderNotificationPlanner.testIdentifier,
            content: content,
            trigger: trigger
        )
        do {
            try await center.add(request)
            return nil
        } catch {
            logger.error("发送测试通知失败：\(String(describing: error), privacy: .public)")
            return "测试通知发送失败，请稍后重试"
        }
    }

    // MARK: - 内部排程

    private func performSync(askingPermission: Bool) async {
        let center = UNUserNotificationCenter.current()
        guard isEnabled, AppEnvironment.shared.session.isSignedIn else {
            await removeScheduledReminderRequests(in: center)
            scheduledCount = 0
            return
        }

        let granted = await ensureAuthorization(center: center, askingPermission: askingPermission)
        guard granted else {
            await removeScheduledReminderRequests(in: center)
            scheduledCount = 0
            return
        }

        let upcomingPage: ReminderPage
        let recurringPage: ReminderPage
        do {
            async let upcoming = gateway.reminders(group: .upcoming, page: 1, pageSize: 100)
            async let recurring = gateway.reminders(group: .recurring, page: 1, pageSize: 100)
            (upcomingPage, recurringPage) = try await (upcoming, recurring)
        } catch {
            // 没网或请求暂时失败时保留本机已排好的通知，不清空。
            let existing = await center.pendingNotificationRequests()
            scheduledCount =
                existing.filter {
                    ReminderNotificationPlanner.isScheduledReminderIdentifier($0.identifier)
                }.count
            logger.notice("拉取提醒排本地通知失败，保留现有排程：\(String(describing: error), privacy: .public)")
            return
        }

        let fallbackTZ = AppEnvironment.shared.session.timeZone
        let planned = ReminderNotificationPlanner.plan(
            upcoming: upcomingPage.items,
            recurring: recurringPage.items,
            now: Date(),
            limit: ReminderNotificationPlanner.defaultLimit,
            fallbackTimeZone: fallbackTZ
        )

        await removeScheduledReminderRequests(in: center)
        var added = 0
        for item in planned {
            let content = UNMutableNotificationContent()
            content.title = item.title
            content.body = item.body
            content.sound = .default
            content.categoryIdentifier =
                item.kind == .fire ? Self.dueCategoryIdentifier : Self.advanceCategoryIdentifier
            content.userInfo = [Self.reminderIdUserInfoKey: item.reminderId]
            content.threadIdentifier = "reminder.\(item.reminderId)"

            let components = Calendar.current.dateComponents(
                [.year, .month, .day, .hour, .minute, .second],
                from: item.fireDate
            )
            let trigger = UNCalendarNotificationTrigger(dateMatching: components, repeats: false)
            let request = UNNotificationRequest(identifier: item.identifier, content: content, trigger: trigger)
            do {
                try await center.add(request)
                added += 1
            } catch {
                logger.error(
                    "排提醒通知 \(item.identifier, privacy: .public) 失败：\(String(describing: error), privacy: .public)")
            }
        }
        scheduledCount = added
        logger.info("已同步本机提醒通知：\(added) 条")
    }

    private func ensureAuthorization(center: UNUserNotificationCenter, askingPermission: Bool) async -> Bool {
        var status = await center.notificationSettings().authorizationStatus
        if status == .notDetermined, askingPermission {
            do {
                _ = try await center.requestAuthorization(options: [.alert, .sound, .badge])
            } catch {
                logger.error("申请通知权限失败：\(String(describing: error), privacy: .public)")
            }
            status = await center.notificationSettings().authorizationStatus
        }
        notificationsDenied = status == .denied
        return status == .authorized || status == .provisional || status == .ephemeral
    }

    private func removeScheduledReminderRequests(in center: UNUserNotificationCenter) async {
        let pending = await center.pendingNotificationRequests()
        let ids = pending.map(\.identifier).filter(ReminderNotificationPlanner.isScheduledReminderIdentifier)
        if !ids.isEmpty {
            center.removePendingNotificationRequests(withIdentifiers: ids)
        }
    }

    // MARK: - 通知响应处理

    fileprivate func handleNotificationAction(actionIdentifier: String, reminderId: String?) async {
        guard let reminderId, !reminderId.isEmpty else { return }
        switch actionIdentifier {
        case UNNotificationDefaultActionIdentifier:
            onOpenReminder?(reminderId)
        case Self.completeActionIdentifier:
            do {
                _ = try await gateway.complete(id: reminderId)
                ReminderEvents.shared.post(.changed())
            } catch {
                logger.error(
                    "从通知完成提醒 \(reminderId, privacy: .public) 失败：\(String(describing: error), privacy: .public)")
            }
        case Self.snooze10mActionIdentifier:
            await performNotificationSnooze(reminderId: reminderId, preset: .tenMinutes)
        case Self.snooze1hActionIdentifier:
            await performNotificationSnooze(reminderId: reminderId, preset: .oneHour)
        default:
            break
        }
    }

    private func performNotificationSnooze(reminderId: String, preset: SnoozePreset) async {
        do {
            _ = try await gateway.snooze(id: reminderId, choice: .preset(preset))
            ReminderEvents.shared.post(.changed())
        } catch let apiError as APIError where apiError.code == "REMINDER_NOT_ACTIVE" {
            // 手机时钟若比服务器快一两秒，worker 还没把单次提醒推进到 fired；等 2 秒再试一次。
            try? await Task.sleep(for: .seconds(2))
            do {
                _ = try await gateway.snooze(id: reminderId, choice: .preset(preset))
                ReminderEvents.shared.post(.changed())
            } catch {
                logger.error(
                    "重试从通知推迟提醒 \(reminderId, privacy: .public) 失败：\(String(describing: error), privacy: .public)")
            }
        } catch {
            logger.error("从通知推迟提醒 \(reminderId, privacy: .public) 失败：\(String(describing: error), privacy: .public)")
        }
    }
}

/// `UNUserNotificationCenterDelegate` 桥接对象：前台也弹出横幅和声音，点击与快捷按钮转回 `@MainActor` 处理。
private final class NotificationDelegateProxy: NSObject, UNUserNotificationCenterDelegate, @unchecked Sendable {
    weak var owner: ReminderNotificationCenter?

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .list, .sound])
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let actionIdentifier = response.actionIdentifier
        let reminderId =
            response.notification.request.content.userInfo[ReminderNotificationCenter.reminderIdUserInfoKey] as? String
        let done = NotificationCompletionBox(completionHandler)
        Task { @MainActor [weak self] in
            defer { done.finish() }
            await self?.owner?.handleNotificationAction(actionIdentifier: actionIdentifier, reminderId: reminderId)
        }
    }
}

/// 包装系统回调以便在 `@MainActor` 任务结束时调用。
private final class NotificationCompletionBox: @unchecked Sendable {
    private let handler: () -> Void

    init(_ handler: @escaping () -> Void) {
        self.handler = handler
    }

    func finish() {
        handler()
    }
}
