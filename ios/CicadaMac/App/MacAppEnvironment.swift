import AppKit
import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

/// 主窗口侧边栏导航项。
enum MacSection: String, CaseIterable, Identifiable {
    case capture
    case chat
    case reminders
    case library
    case evolution
    case settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .capture: "记"
        case .chat: "问"
        case .reminders: "提醒"
        case .library: "库"
        case .evolution: "理解与进化"
        case .settings: "设置"
        }
    }

    var systemImage: String {
        switch self {
        case .capture: "square.and.pencil"
        case .chat: "bubble.left.and.bubble.right"
        case .reminders: "bell"
        case .library: "books.vertical"
        case .evolution: "sparkles"
        case .settings: "gearshape"
        }
    }
}

/// macOS 端全局依赖组合根（复用 `CicadaKit` 的全部领域与网络适配器）。
@MainActor
@Observable
final class MacAppEnvironment {
    static let shared = MacAppEnvironment()

    let apiClient: APIClient
    let session: MacSessionStore
    let records: HTTPRecordsGateway
    let albums: HTTPAlbumsGateway
    let chat: HTTPChatGateway
    let reminders: HTTPRemindersGateway
    let evolution: HTTPEvolutionGateway
    let devices: HTTPDevicesGateway
    let usageStats: HTTPUsageStatsGateway
    let dataExporter: HTTPDataExporter
    let textCapture: HTTPCaptureTextSender
    let fileCapture: HTTPShareFileSender
    let reminderUndo: HTTPReminderUndoGateway
    let imageLoader: MacImageLoader
    let notifications: MacNotificationCenter
    let hotkey: GlobalHotkeyManager

    /// 主窗口当前选中的栏目。
    var selectedSection: MacSection = .capture
    /// 待高亮/打开的记录 ID（来自问答引用或提醒来源跳转）。
    var pendingRecordId: String?
    /// 待预填到「问」输入框的问题（来自记录详情「就这条记录提问」或悬浮快速问）。
    var pendingChatPrompt: String?
    /// 待打开的提醒 ID（来自点击系统通知）。
    var pendingReminderId: String?
    /// 外观设置。
    var appearance: MacAppearance {
        didSet {
            UserDefaults.standard.set(appearance.rawValue, forKey: Self.appearanceKey)
        }
    }
    /// 全局提醒数量角标（待处理 + 已错过）。
    var attentionReminderCount: Int = 0
    /// 近期提醒预览（菜单栏展示）。
    var menuBarReminders: [ReminderItem] = []

    /// 跨页面轻量刷新信号。
    var captureRefreshTick: Int = 0
    var remindersRefreshTick: Int = 0

    @ObservationIgnored var onActivateMainWindow: (() -> Void)?
    @ObservationIgnored var onToggleQuickPanel: (() -> Void)?

    private static let appearanceKey = "mac.settings.appearance"

    private init() {
        let savedAppearance =
            UserDefaults.standard.string(forKey: Self.appearanceKey)
            .flatMap(MacAppearance.init(rawValue:)) ?? .system
        appearance = savedAppearance

        let fileStore = LocalFileTokenStore()
        let cachedTokens = CachedTokenStore(backing: fileStore)

        let client = APIClient(
            credentials: cachedTokens,
            onUnauthorized: { credential in
                Task { @MainActor in
                    await MacAppEnvironment.shared.session.handleUnauthorized(token: credential.token)
                }
            }
        )
        let sessionGateway = HTTPSessionGateway(client: client)
        let sessionService = SessionService(gateway: sessionGateway, tokens: cachedTokens)
        let sessionStore = MacSessionStore(service: sessionService)

        apiClient = client
        session = sessionStore
        records = HTTPRecordsGateway(client: client)
        albums = HTTPAlbumsGateway(client: client)
        chat = HTTPChatGateway(client: client)
        reminders = HTTPRemindersGateway(client: client)
        evolution = HTTPEvolutionGateway(client: client)
        devices = HTTPDevicesGateway(client: client)
        usageStats = HTTPUsageStatsGateway(client: client)
        dataExporter = HTTPDataExporter(client: client)
        textCapture = HTTPCaptureTextSender(client: client)
        fileCapture = HTTPShareFileSender(client: client)
        reminderUndo = HTTPReminderUndoGateway(client: client)
        imageLoader = MacImageLoader(client: client)
        notifications = MacNotificationCenter(gateway: reminders)
        hotkey = GlobalHotkeyManager()

        notifications.configure(
            isSignedIn: { [weak sessionStore] in sessionStore?.isSignedIn ?? false },
            timeZone: { [weak sessionStore] in sessionStore?.timeZone ?? .current }
        )
        notifications.onOpenReminder = { [weak self] reminderId in
            guard let self else { return }
            self.pendingReminderId = reminderId
            self.selectedSection = .reminders
            self.activateMainWindow()
        }
        notifications.onRemindersMutated = { [weak self] in
            guard let self else { return }
            self.remindersRefreshTick += 1
            Task { await self.refreshMenuBarReminders() }
        }
        hotkey.onTrigger = { [weak self] in
            self?.onToggleQuickPanel?()
        }

        sessionStore.onSignedIn = { [weak self] in
            guard let self else { return }
            Task {
                await self.notifications.sync(askingPermission: true)
                await self.refreshMenuBarReminders()
            }
        }
        sessionStore.onSignedOut = { [weak self] in
            guard let self else { return }
            self.imageLoader.clear()
            self.attentionReminderCount = 0
            self.menuBarReminders = []
            Task { await self.notifications.clearScheduled() }
        }
    }

    func bootstrap() async {
        await session.restore()
    }

    func activateMainWindow() {
        NSApplication.shared.activate(ignoringOtherApps: true)
        if let window = NSApplication.shared.windows.first(where: { !($0 is NSPanel) && $0.canBecomeMain }) {
            if window.isMiniaturized {
                window.deminiaturize(nil)
            }
            window.makeKeyAndOrderFront(nil)
        } else {
            onActivateMainWindow?()
        }
    }

    func openRecord(id: String) {
        pendingRecordId = id
        selectedSection = .library
        activateMainWindow()
    }

    func askAboutRecord(id: String) {
        pendingChatPrompt = ChatDefaults.prefillForRecord(id: id)
        selectedSection = .chat
        activateMainWindow()
    }

    func askFromQuickPanel(_ prompt: String) {
        pendingChatPrompt = prompt
        selectedSection = .chat
        activateMainWindow()
    }

    func refreshMenuBarReminders() async {
        guard session.isSignedIn else { return }
        if let sections = try? await reminders.sections() {
            attentionReminderCount = sections.fired.count + sections.missed.count
            let combined = sections.fired + sections.missed + sections.upcoming
            menuBarReminders = Array(combined.prefix(5))
        }
    }
}
