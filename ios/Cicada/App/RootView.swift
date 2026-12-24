import SwiftUI

/// 根视图：没登录时是登录页，登录后是标签页。
///
/// 登录后往下传的环境：`SessionStore`（`@Environment(SessionStore.self)`）和用户时区
/// （`@Environment(\.timeZone)`，SwiftUI 的日期控件和 `Text(date, format:)` 也按它显示）。
struct RootView: View {
    @Environment(SessionStore.self) private var session
    /// 「我」→ 外观。
    @AppStorage(AppearancePreference.storageKey) private var appearance = AppearancePreference.system

    var body: some View {
        Group {
            switch session.phase {
            case .restoring:
                // 读钥匙串只要几毫秒，不显示任何东西，免得闪一下登录页。
                Color(.systemBackground)
            case .signedOut:
                LoginView()
            case .signedIn:
                MainTabView()
                    .environment(\.timeZone, session.timeZone)
            }
        }
        .preferredColorScheme(appearance.colorScheme)
    }
}

/// 标签栏上的标签。顺序和网页版一致：记、问、提醒、库、我。
enum AppTab: Hashable {
    /// 记。
    case capture
    /// 问。
    case chat
    /// 提醒。
    case reminders
    /// 库。
    case library
    /// 我。
    case settings
}

/// 登录后的标签页。每个标签的根视图自己带 `NavigationStack`。
struct MainTabView: View {
    @State private var selection: AppTab = .capture
    private let chat = ChatFeature.shared
    private let reminders = RemindersFeature.shared

    var body: some View {
        TabView(selection: $selection) {
            Tab("记", systemImage: "square.and.pencil", value: AppTab.capture) {
                CaptureRootView()
            }
            Tab("问", systemImage: "bubble.left.and.bubble.right", value: AppTab.chat) {
                ChatRootView()
            }
            Tab("提醒", systemImage: "bell", value: AppTab.reminders) {
                RemindersRootView()
            }
            Tab("库", systemImage: "books.vertical", value: AppTab.library) {
                LibraryRootView()
            }
            Tab("我", systemImage: "person.crop.circle", value: AppTab.settings) {
                SettingsRootView()
            }
        }
        .onAppear {
            if reminders.pendingDeepLinkReminderId != nil {
                selection = .reminders
            }
        }
        .onChange(of: reminders.pendingDeepLinkReminderId) { _, reminderId in
            if reminderId != nil {
                selection = .reminders
            }
        }
        .onChange(of: chat.askRequestId) { _, _ in
            selection = .chat
        }
    }
}
