import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

extension AppEnvironment {
    /// 提醒接口。
    static let reminders: any RemindersGateway = HTTPRemindersGateway(client: AppEnvironment.shared.api)
}

/// 推到提醒详情页的导航值。
struct ReminderRoute: Hashable {
    let reminderId: String
}

/// 提醒发生的变化（新建、修改、完成、推迟、删除、撤销或从记录采纳建议）。
enum ReminderEvent {
    /// 提醒列表或单条提醒变了；`sourceRecordId` 不为空时关联的记录详情也跟着刷新。
    case changed(sourceRecordId: String? = nil)
}

/// 接收 ``ReminderEvent`` 的页面模型。
@MainActor
protocol ReminderEventObserver: AnyObject {
    func handle(_ event: ReminderEvent)
}

/// ``ReminderEvent`` 的广播（弱引用观察者）。
@MainActor
final class ReminderEvents {
    static let shared = ReminderEvents()

    private struct Entry {
        weak var observer: (any ReminderEventObserver)?
    }

    private var entries: [Entry] = []

    private init() {}

    /// 登记观察者；重复登记无效。
    func observe(_ observer: any ReminderEventObserver) {
        entries.removeAll { $0.observer == nil }
        guard !entries.contains(where: { $0.observer === observer }) else { return }
        entries.append(Entry(observer: observer))
    }

    /// 广播提醒变化，并触发本机提醒通知重排。
    func post(_ event: ReminderEvent = .changed()) {
        entries.removeAll { $0.observer == nil }
        for entry in entries {
            entry.observer?.handle(event)
        }
        Task {
            await RemindersFeature.shared.notifications.sync(askingPermission: false)
        }
    }
}

/// 「提醒」功能的生命周期钩子、列表状态与本地通知调度器。
@MainActor
@Observable
final class RemindersFeature: AppFeature {
    static let shared = RemindersFeature()

    /// 提醒列表状态。
    let list: RemindersListModel
    /// 提醒本地通知调度与权限管理。
    let notifications: ReminderNotificationCenter
    /// 用户点击本地通知后要打开的提醒 ID；标签栏和提醒根视图消费后置回 nil。
    var pendingDeepLinkReminderId: String?

    private init() {
        let gateway = AppEnvironment.reminders
        list = RemindersListModel(gateway: gateway)
        notifications = ReminderNotificationCenter(gateway: gateway)
        notifications.onOpenReminder = { [weak self] reminderId in
            self?.pendingDeepLinkReminderId = reminderId
        }
    }

    func didFinishLaunching() {
        notifications.configureCategoriesAndDelegate()
    }

    func didBecomeActive() async {
        guard AppEnvironment.shared.session.isSignedIn else { return }
        async let listRefresh: Void = list.refreshIfLoaded()
        async let notificationSync: Void = notifications.sync(askingPermission: false)
        _ = await (listRefresh, notificationSync)
    }

    func sessionDidStart(_ credential: Credential) async {
        async let notificationSync: Void = notifications.sync(askingPermission: true)
        async let listLoad: Void = list.loadIfNeeded()
        _ = await (notificationSync, listLoad)
    }

    func sessionDidEnd(_ reason: SessionEndReason) async {
        pendingDeepLinkReminderId = nil
        list.reset()
        await notifications.clearScheduled()
    }
}
