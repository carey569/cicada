import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「提醒」列表页的状态与行内操作（和网页版 `ReminderListPage`、`useReminderList` 一致）。
@MainActor
@Observable
final class RemindersListModel: ReminderEventObserver {
    /// 加载阶段。
    enum Phase: Equatable {
        /// 尚未加载。
        case idle
        /// 首次加载中。
        case loading
        /// 已加载。
        case loaded
        /// 首次加载失败。
        case failed(String)
    }

    private(set) var phase: Phase = .idle
    private(set) var sections: ReminderSections?
    /// 「已完成」分组是否展开（默认折叠）。
    var isHistoryExpanded = false
    /// 正在执行完成 / 推迟 / 删除的提醒 ID。
    private(set) var busyIds: Set<String> = []
    /// 正在打开推迟面板的提醒。
    var snoozingReminder: ReminderItem?
    /// 底部短提示。
    var toast: String?
    /// 错误弹窗。
    var errorMessage: String?

    @ObservationIgnored private let gateway: any RemindersGateway
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var isRefreshing = false
    @ObservationIgnored private var didObserve = false

    init(gateway: any RemindersGateway) {
        self.gateway = gateway
    }

    // MARK: - 加载

    /// 首次进入页面时加载。
    func loadIfNeeded() async {
        if !didObserve {
            didObserve = true
            ReminderEvents.shared.observe(self)
        }
        switch phase {
        case .idle, .failed:
            await reload()
        case .loading, .loaded:
            await refreshSilently()
        }
    }

    /// 重新加载（下拉刷新或重试）。
    func reload() async {
        if !didObserve {
            didObserve = true
            ReminderEvents.shared.observe(self)
        }
        generation += 1
        let current = generation
        if sections == nil { phase = .loading }
        do {
            let loaded = try await gateway.sections()
            guard current == generation else { return }
            sections = loaded
            phase = .loaded
        } catch {
            guard current == generation else { return }
            guard ErrorMessages.shouldPresent(error) else {
                if sections == nil { phase = .idle }
                return
            }
            let text = ErrorMessages.message(for: error)
            if sections == nil {
                phase = .failed(text)
            } else {
                errorMessage = text
            }
        }
    }

    /// 已经加载过时安静刷新（回到前台、其它页面改了提醒）。
    func refreshIfLoaded() async {
        guard phase == .loaded else { return }
        await refreshSilently()
    }

    /// 安静刷新；失败时不打扰用户。
    func refreshSilently() async {
        guard !isRefreshing else { return }
        isRefreshing = true
        defer { isRefreshing = false }
        let current = generation
        guard let loaded = try? await gateway.sections(), current == generation else { return }
        sections = loaded
        phase = .loaded
    }

    /// 退出登录时清空。
    func reset() {
        generation += 1
        phase = .idle
        sections = nil
        isHistoryExpanded = false
        busyIds = []
        snoozingReminder = nil
        toast = nil
        errorMessage = nil
    }

    // MARK: - 操作

    /// 完成一条提醒。
    func complete(_ reminder: ReminderItem) {
        guard busyIds.insert(reminder.id).inserted else { return }
        Task {
            defer { busyIds.remove(reminder.id) }
            do {
                _ = try await gateway.complete(id: reminder.id)
                toast = "已完成：\(reminder.title)"
                await refreshSilently()
                ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
            } catch {
                present(error)
            }
        }
    }

    /// 推迟一条提醒。
    func snooze(_ reminder: ReminderItem, choice: SnoozeChoice) async -> Bool {
        guard busyIds.insert(reminder.id).inserted else { return false }
        defer { busyIds.remove(reminder.id) }
        do {
            _ = try await gateway.snooze(id: reminder.id, choice: choice)
            snoozingReminder = nil
            toast = "已推迟"
            await refreshSilently()
            ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
            return true
        } catch {
            present(error)
            return false
        }
    }

    /// 删除（取消）一条提醒。
    func cancel(_ reminder: ReminderItem) {
        guard busyIds.insert(reminder.id).inserted else { return }
        Task {
            defer { busyIds.remove(reminder.id) }
            do {
                try await gateway.cancel(id: reminder.id)
                toast = "提醒已删除"
                await refreshSilently()
                ReminderEvents.shared.post(.changed(sourceRecordId: reminder.sourceRecordId))
            } catch {
                present(error)
            }
        }
    }

    // MARK: - ReminderEventObserver

    func handle(_ event: ReminderEvent) {
        guard phase == .loaded else { return }
        Task { await refreshSilently() }
    }

    private func present(_ error: any Error) {
        guard ErrorMessages.shouldPresent(error) else { return }
        errorMessage = ErrorMessages.message(for: error)
    }
}
