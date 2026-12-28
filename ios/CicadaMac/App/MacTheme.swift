import AppKit
import CicadaAdapters
import CicadaApplication
import CicadaDomain
import SwiftUI

/// macOS 端统一视觉主题（呼应深翡翠玉蝉图标，自适应浅色与深色模式）。
enum MacTheme {
    /// 全局主题色：浅色深润翡翠绿，深色通透玉绿。
    static let accent = Color(
        nsColor: NSColor(name: nil) { appearance in
            if appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua {
                return NSColor(red: 0.28, green: 0.72, blue: 0.54, alpha: 1)
            }
            return NSColor(red: 0.15, green: 0.47, blue: 0.34, alpha: 1)
        }
    )

    /// 强调底色（用户气泡、徽标底色）。
    static let brandFill = Color(red: 0.16, green: 0.50, blue: 0.36)

    /// 记录类型配色。
    static func color(for kind: RecordKind) -> Color {
        switch kind {
        case .text: accent
        case .audio: .indigo
        case .link: .blue
        case .image: .teal
        case .file: .orange
        case .insight: .purple
        }
    }

    /// 记录类型 SF Symbol。
    static func symbol(for kind: RecordKind) -> String {
        switch kind {
        case .text: "text.alignleft"
        case .link: "link"
        case .audio: "waveform"
        case .image: "photo"
        case .file: "doc.text"
        case .insight: "sparkles"
        }
    }
}

/// 统一的柔和圆角图标徽章（微带玻璃高光边）。
struct MacIconBadge: View {
    let systemName: String
    let color: Color
    var size: CGFloat = 30
    var cornerRadius: CGFloat = 8

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .fill(color.opacity(0.14))
                .overlay(
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .strokeBorder(color.opacity(0.22), lineWidth: 0.5)
                )
                .frame(width: size, height: size)
            Image(systemName: systemName)
                .font(.system(size: size * 0.45, weight: .semibold))
                .foregroundStyle(color)
        }
    }
}

/// 桌面端柔和的翡翠玉色氛围底景（用于登录页与空状态，为 Liquid Glass 提供通透折光层次）。
struct MacAmbientBackground: View {
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        ZStack {
            Color(nsColor: .windowBackgroundColor)

            RadialGradient(
                colors: [
                    MacTheme.accent.opacity(colorScheme == .dark ? 0.24 : 0.16),
                    Color.teal.opacity(colorScheme == .dark ? 0.08 : 0.05),
                    .clear,
                ],
                center: .topLeading,
                startRadius: 30,
                endRadius: 520
            )

            RadialGradient(
                colors: [
                    Color.indigo.opacity(colorScheme == .dark ? 0.14 : 0.07),
                    MacTheme.accent.opacity(colorScheme == .dark ? 0.08 : 0.04),
                    .clear,
                ],
                center: .bottomTrailing,
                startRadius: 40,
                endRadius: 480
            )
        }
        .ignoresSafeArea()
    }
}

/// 外观模式（跟随系统 / 浅色 / 深色）。
enum MacAppearance: String, CaseIterable, Identifiable {
    case system
    case light
    case dark

    var id: String { rawValue }

    var label: String {
        switch self {
        case .system: "跟随系统"
        case .light: "浅色"
        case .dark: "深色"
        }
    }

    var colorScheme: ColorScheme? {
        switch self {
        case .system: nil
        case .light: .light
        case .dark: .dark
        }
    }
}

/// 将任意错误转为面向用户的中文提示。
enum MacErrorText {
    static func message(for error: any Error) -> String {
        if let apiError = error as? APIError {
            return ErrorMessages.message(for: apiError)
        }
        if let formError = error as? ReminderFormError {
            return formError.message
        }
        if let sessionError = error as? SessionError {
            switch sessionError {
            case .invalidServer:
                return "服务器地址格式不对，请填写 https:// 开头的域名"
            }
        }
        return error.localizedDescription
    }
}
