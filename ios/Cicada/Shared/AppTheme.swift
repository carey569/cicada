import CicadaDomain
import SwiftUI
import UIKit

/// 全 App 统一的视觉主题、类型图标徽章与按压动效（呼应深翡翠玉蝉图标，自适应浅色与深色模式）。
enum AppTheme {
    /// 全局主题色：浅色深润翡翠绿，深色通透玉绿。
    static let accent = Color(
        UIColor { traits in
            if traits.userInterfaceStyle == .dark {
                return UIColor(red: 0.28, green: 0.72, blue: 0.54, alpha: 1)
            }
            return UIColor(red: 0.15, green: 0.47, blue: 0.34, alpha: 1)
        }
    )

    /// 强调底色（气泡渐变、徽标底色等浅深一致的高辨识翡翠绿）。
    static let brandFill = Color(red: 0.16, green: 0.50, blue: 0.36)

    /// 不同记录类型的柔和主题色（统一用于「记」与「库」的图标徽章）。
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

    /// 可靠地收起当前任意页面的系统键盘。
    @MainActor
    static func dismissKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }
}

/// 统一的柔和圆角图标徽章（用于列表项、设置行、提醒行）。
struct AppIconBadge: View {
    let systemName: String
    let color: Color
    var size: CGFloat = 34
    var cornerRadius: CGFloat = 9

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .fill(color.opacity(0.14))
                .frame(width: size, height: size)
            Image(systemName: systemName)
                .font(.system(size: size * 0.46, weight: .semibold))
                .foregroundStyle(color)
        }
    }
}

/// 卡片按压时的轻微弹性缩放反馈。
struct PressableCardStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.975 : 1)
            .opacity(configuration.isPressed ? 0.9 : 1)
            .animation(.snappy(duration: 0.18), value: configuration.isPressed)
    }
}
