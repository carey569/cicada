import CicadaApplication
import CicadaDomain
import Foundation
import Observation
import UserNotifications
import os

/// macOS 本地提醒通知中心：权限检查、定时从服务端同步即将到期的提醒、快捷按钮（完成 / 推迟）与测试通知。
@MainActor
@Observable
final class MacNotificationCenter {
    nonisolated static let dueCategoryIdentifier = "mac.reminder.due"
    nonisolated static let advanceCategoryIdentifier = "mac.reminder.advance"
    nonisolated static let completeActionIdentifier = "mac.reminder.action.complete"
    nonisolated static let snooze10mActionIdentifier = "mac.reminder.action.snooze10m"
    nonisolated static let snooze1hActionIdentifier = "mac.reminder.action.snooze1h"
    nonisolated static let reminderIdUserInfoKey = "reminderId"

    private static let enabledKey = "mac.settings.reminderLocalNotifications"

    private(set) var isEnabled: Bool
    private(set) var notificationsDenied = false
    private(set) var scheduledCount = 0
    private(set) var isSendingTest = false

    @ObservationIgnored var onOpenReminder: ((String) -> Void)?
    @ObservationIgnored var onRemindersMutated: (() -> Void)?

    @ObservationIgnored private let gateway: any RemindersGateway
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let logger = Logger(subsystem: "ai.cicada.mac", category: "notifications")
    @ObservationIgnored private let delegateProxy = MacNotificationDelegateProxy()
    @ObservationIgnored private var syncTask: Task<Void, Never>?
    @ObservationIgnored private var periodicTask: Task<Void, Never>?
    @ObservationIgnored private var isSignedInProvider: () -> Bool = { false }
    @ObservationIgnored private var timeZoneProvider: () -> TimeZone = { .current }

    init(gateway: any RemindersGateway, defaults: UserDefaults = .standard) {
        self.gateway = gateway
        self.defaults = defaults
        isEnabled = defaults.object(forKey: Self.enabledKey) as? Bool ?? true
        delegateProxy.owner = self
    }

    func configure(isSignedIn: @escaping () -> Bool, timeZone: @escaping () -> TimeZone) {
        isSignedInProvider = isSignedIn
        timeZoneProvider = timeZone

        let center = UNUserNotificationCenter.current()
        let complete = UNNotificationAction(identifier: Self.completeActionIdentifier, title: "完成", options: [])
        let snooze10m = UNNotificationAction(identifier: Self.snooze10mActionIdentifier, title: "10 分钟后", options: [])
        let snooze1h = UNNotificationAction(identifier: Self.snooze1hActionIdentifier, title: "1 小时后", options: [])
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
        startPeriodicSync()
    }

    func setEnabled(_ enabled: Bool) {
        isEnabled = enabled
        defaults.set(enabled, forKey: Self.enabledKey)
        Task { await sync(askingPermission: enabled) }
    }

    func sync(askingPermission: Bool) async {
        let previous = syncTask
        let run = Task {
            await previous?.value
            await performSync(askingPermission: askingPermission)
        }
        syncTask = run
        await run.value
    }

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

    func sendTestNotification() async -> String? {
        guard !isSendingTest else { return nil }
        isSendingTest = true
        defer { isSendingTest = false }

        let center = UNUserNotificationCenter.current()
        let granted = await ensureAuthorization(center: center, askingPermission: true)
        guard granted else {
            return "通知权限已关闭，请在「系统设置 › 通知 › Cicada」中允许通知"
        }

        let content = UNMutableNotificationContent()
        content.title = "Cicada 测试通知"
        content.body = "看到这条通知，说明这台 Mac 可以正常收到 Cicada 到点提醒。"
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

    private func startPeriodicSync() {
        periodicTask?.cancel()
        periodicTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(900))
                guard !Task.isCancelled, let self else { break }
                if self.isSignedInProvider(), self.isEnabled {
                    await self.sync(askingPermission: false)
                }
            }
        }
    }

    private func performSync(askingPermission: Bool) async {
        let center = UNUserNotificationCenter.current()
        guard isEnabled, isSignedInProvider() else {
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
            let existing = await center.pendingNotificationRequests()
            scheduledCount =
                existing.filter { ReminderNotificationPlanner.isScheduledReminderIdentifier($0.identifier) }.count
            return
        }

        let planned = ReminderNotificationPlanner.plan(
            upcoming: upcomingPage.items,
            recurring: recurringPage.items,
            now: Date(),
            limit: ReminderNotificationPlanner.defaultLimit,
            fallbackTimeZone: timeZoneProvider()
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
                logger.error("排程 macOS 提醒通知失败：\(String(describing: error), privacy: .public)")
            }
        }
        scheduledCount = added
    }

    private func ensureAuthorization(center: UNUserNotificationCenter, askingPermission: Bool) async -> Bool {
        var status = await center.notificationSettings().authorizationStatus
        if status == .notDetermined, askingPermission {
            _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
            status = await center.notificationSettings().authorizationStatus
        }
        notificationsDenied = status == .denied
        return status == .authorized || status == .provisional
    }

    private func removeScheduledReminderRequests(in center: UNUserNotificationCenter) async {
        let pending = await center.pendingNotificationRequests()
        let ids = pending.map(\.identifier).filter(ReminderNotificationPlanner.isScheduledReminderIdentifier)
        if !ids.isEmpty {
            center.removePendingNotificationRequests(withIdentifiers: ids)
        }
    }

    fileprivate func handleNotificationAction(actionIdentifier: String, reminderId: String?) async {
        guard let reminderId, !reminderId.isEmpty else { return }
        switch actionIdentifier {
        case UNNotificationDefaultActionIdentifier:
            onOpenReminder?(reminderId)
        case Self.completeActionIdentifier:
            _ = try? await gateway.complete(id: reminderId)
            onRemindersMutated?()
            await sync(askingPermission: false)
        case Self.snooze10mActionIdentifier:
            await performSnooze(reminderId: reminderId, preset: .tenMinutes)
        case Self.snooze1hActionIdentifier:
            await performSnooze(reminderId: reminderId, preset: .oneHour)
        default:
            break
        }
    }

    private func performSnooze(reminderId: String, preset: SnoozePreset) async {
        do {
            _ = try await gateway.snooze(id: reminderId, choice: .preset(preset))
        } catch let apiError as APIError where apiError.code == "REMINDER_NOT_ACTIVE" {
            try? await Task.sleep(for: .seconds(2))
            _ = try? await gateway.snooze(id: reminderId, choice: .preset(preset))
        } catch {
            logger.error("从 macOS 通知推迟提醒失败：\(String(describing: error), privacy: .public)")
        }
        onRemindersMutated?()
        await sync(askingPermission: false)
    }
}

private final class MacNotificationDelegateProxy: NSObject, UNUserNotificationCenterDelegate, @unchecked Sendable {
    weak var owner: MacNotificationCenter?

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
            response.notification.request.content.userInfo[MacNotificationCenter.reminderIdUserInfoKey] as? String
        let box = MacCompletionBox(completionHandler)
        Task { @MainActor [weak self] in
            defer { box.finish() }
            await self?.owner?.handleNotificationAction(actionIdentifier: actionIdentifier, reminderId: reminderId)
        }
    }
}

private final class MacCompletionBox: @unchecked Sendable {
    private let handler: () -> Void
    init(_ handler: @escaping () -> Void) { self.handler = handler }
    func finish() { handler() }
}
