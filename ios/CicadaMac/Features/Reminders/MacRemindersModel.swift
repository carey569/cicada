import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 「提醒」桌面端状态：分组加载、新建/编辑、完成、推迟、删除，并与 macOS 本地通知保持同步。
@MainActor
@Observable
final class MacRemindersModel {
    private(set) var sections = ReminderSections(
        fired: [],
        missed: [],
        upcoming: [],
        recurring: [],
        history: [],
        historyTotal: 0
    )
    private(set) var isLoading = false
    private(set) var errorMessage: String?
    private(set) var toastMessage: String?

    @ObservationIgnored private let env: MacAppEnvironment

    init(env: MacAppEnvironment) {
        self.env = env
    }

    func load() async {
        guard env.session.isSignedIn else { return }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            sections = try await env.reminders.sections()
            env.attentionReminderCount = sections.fired.count + sections.missed.count
            env.menuBarReminders = Array((sections.fired + sections.missed + sections.upcoming).prefix(5))
        } catch is CancellationError {
            return
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func create(from form: ReminderFormState) async -> Bool {
        do {
            let input = try form.toCreateInput(in: env.session.timeZone)
            _ = try await env.reminders.create(input)
            await load()
            await env.notifications.sync(askingPermission: true)
            showToast("已新建提醒")
            return true
        } catch {
            errorMessage = MacErrorText.message(for: error)
            return false
        }
    }

    func update(id: String, form: ReminderFormState, initial: ReminderFormState) async -> Bool {
        do {
            let patch = try form.toUpdatePatch(comparedTo: initial, in: env.session.timeZone)
            if !patch.isEmpty {
                _ = try await env.reminders.update(id: id, patch: patch, timeZone: env.session.timeZone)
            }
            await load()
            await env.notifications.sync(askingPermission: false)
            showToast("已保存修改")
            return true
        } catch {
            errorMessage = MacErrorText.message(for: error)
            return false
        }
    }

    func complete(id: String) async {
        do {
            _ = try await env.reminders.complete(id: id)
            await load()
            await env.notifications.sync(askingPermission: false)
            showToast("已完成")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func snooze(id: String, preset: SnoozePreset) async {
        do {
            _ = try await env.reminders.snooze(id: id, choice: .preset(preset))
            await load()
            await env.notifications.sync(askingPermission: false)
            showToast("已推迟：\(preset.label)")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    func delete(id: String) async {
        do {
            try await env.reminders.cancel(id: id)
            await load()
            await env.notifications.sync(askingPermission: false)
            showToast("已删除提醒")
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    private func showToast(_ text: String) {
        toastMessage = text
        Task {
            try? await Task.sleep(for: .seconds(2))
            if toastMessage == text { toastMessage = nil }
        }
    }
}
