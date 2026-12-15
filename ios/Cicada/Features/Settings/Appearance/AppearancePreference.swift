import SwiftUI

/// 外观：跟随系统、浅色、深色（和网页版一致）。存在 `UserDefaults`，`RootView` 据此设置整个 App 的配色。
enum AppearancePreference: String, CaseIterable, Identifiable {
    /// 跟随系统。
    case system
    /// 浅色。
    case light
    /// 深色。
    case dark

    /// `@AppStorage` 的键。
    static let storageKey = "settings.appearance"

    var id: Self { self }

    /// 界面上的名字。
    var label: String {
        switch self {
        case .system: "跟随系统"
        case .light: "浅色"
        case .dark: "深色"
        }
    }

    /// 交给 `.preferredColorScheme` 的值；跟随系统时为 nil。
    var colorScheme: ColorScheme? {
        switch self {
        case .system: nil
        case .light: .light
        case .dark: .dark
        }
    }
}

/// 「我」页的外观一节。
struct AppearanceSection: View {
    @AppStorage(AppearancePreference.storageKey) private var appearance = AppearancePreference.system

    var body: some View {
        Section("外观") {
            Picker("外观", selection: $appearance) {
                ForEach(AppearancePreference.allCases) { option in
                    Text(option.label).tag(option)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
        }
    }
}
