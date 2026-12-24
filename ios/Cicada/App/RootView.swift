import SwiftUI

/// 根视图：没登录时是登录页，登录后是左侧抽屉主容器。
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
                MainDrawerShell()
                    .environment(\.timeZone, session.timeZone)
            }
        }
        .tint(AppTheme.accent)
        .preferredColorScheme(appearance.colorScheme)
    }
}
