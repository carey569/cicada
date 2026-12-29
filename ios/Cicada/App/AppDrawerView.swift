import CicadaDomain
import SwiftUI

/// App 顶层功能分区。
enum AppSection: Hashable, CaseIterable {
    /// 记。
    case capture
    /// 问。
    case chat
    /// 提醒。
    case reminders
    /// 库。
    case library
    /// 我（设置）。
    case settings

    var title: String {
        switch self {
        case .capture: "记"
        case .chat: "问"
        case .reminders: "提醒"
        case .library: "库"
        case .settings: "我"
        }
    }

    var symbolName: String {
        switch self {
        case .capture: "square.and.pencil"
        case .chat: "bubble.left.and.bubble.right"
        case .reminders: "bell"
        case .library: "books.vertical"
        case .settings: "person.crop.circle"
        }
    }

    var accentColor: Color {
        switch self {
        case .capture: AppTheme.accent
        case .chat: .teal
        case .reminders: .orange
        case .library: .indigo
        case .settings: .secondary
        }
    }
}

/// 全局侧边抽屉导航状态（通过 `@Environment(AppNavigation.self)` 传递给各主页面）。
@MainActor
@Observable
final class AppNavigation {
    /// 当前所在分区。
    var selectedSection: AppSection = .capture
    /// 左侧抽屉是否展开。
    var isDrawerOpen = false
    /// 触觉反馈计数。
    var hapticCount = 0

    func openDrawer() {
        AppTheme.dismissKeyboard()
        hapticCount += 1
        withAnimation(.interactiveSpring(response: 0.32, dampingFraction: 0.86)) {
            isDrawerOpen = true
        }
    }

    func closeDrawer() {
        withAnimation(.interactiveSpring(response: 0.28, dampingFraction: 0.88)) {
            isDrawerOpen = false
        }
    }

    func select(_ section: AppSection) {
        AppTheme.dismissKeyboard()
        if selectedSection != section {
            selectedSection = section
        }
        hapticCount += 1
        closeDrawer()
    }
}

/// 各主页面左上角的统一抽屉菜单按钮；有待处理/错过提醒时右上角显示柔和红点提醒。
struct DrawerMenuButton: View {
    @Environment(AppNavigation.self) private var navigation
    private let reminders = RemindersFeature.shared

    private var hasAttentionReminders: Bool {
        guard let sections = reminders.list.sections else { return false }
        return !sections.fired.isEmpty || !sections.missed.isEmpty
    }

    var body: some View {
        Button {
            navigation.openDrawer()
        } label: {
            Image(systemName: "line.3.horizontal")
                .font(.body.weight(.medium))
                .overlay(alignment: .topTrailing) {
                    if hasAttentionReminders {
                        Circle()
                            .fill(.red)
                            .frame(width: 7, height: 7)
                            .offset(x: 3, y: -2)
                    }
                }
        }
        .accessibilityLabel(hasAttentionReminders ? "打开菜单，有待处理提醒" : "打开菜单")
    }
}

/// 登录后主容器：全屏纯净内容区 + 左侧可滑动抽屉（含各功能切换、最近对话与底部「我」入口）。
struct MainDrawerShell: View {
    @Environment(SessionStore.self) private var session
    @State private var navigation = AppNavigation()
    @State private var dragOffset: CGFloat = 0
    @State private var showingAllConversations = false

    private let chat = ChatFeature.shared
    private let reminders = RemindersFeature.shared

    var body: some View {
        GeometryReader { proxy in
            let drawerInset: CGFloat = 10
            let drawerWidth = min(proxy.size.width * 0.82, 316)
            let progress = drawerProgress(width: drawerWidth)

            ZStack(alignment: .leading) {
                activeContent
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .scaleEffect(1 - 0.025 * progress, anchor: .trailing)
                    .offset(x: drawerWidth * 0.16 * progress)
                    .disabled(navigation.isDrawerOpen)

                if progress > 0.001 {
                    Color.black
                        .opacity(0.24 * progress)
                        .ignoresSafeArea()
                        .onTapGesture {
                            navigation.closeDrawer()
                        }
                        .gesture(closeDrawerGesture(width: drawerWidth))
                        .transition(.opacity)
                }

                SideDrawerPanel(
                    width: drawerWidth,
                    navigation: navigation,
                    session: session,
                    onShowAllConversations: {
                        navigation.closeDrawer()
                        showingAllConversations = true
                    }
                )
                .frame(width: drawerWidth)
                .padding(.vertical, 6)
                .padding(.leading, drawerInset)
                .offset(x: -(drawerWidth + drawerInset * 2) + (drawerWidth + drawerInset * 2) * progress)
                .shadow(color: .black.opacity(0.16 * progress), radius: 22, x: 6, y: 4)
                .gesture(closeDrawerGesture(width: drawerWidth))
                .allowsHitTesting(navigation.isDrawerOpen)
            }
        }
        .environment(navigation)
        .sheet(isPresented: $showingAllConversations) {
            ConversationListSheet(
                model: chat.history,
                currentId: chat.session.conversationId,
                onSelect: { id in
                    navigation.selectedSection = .chat
                    chat.session.openConversation(id: id)
                },
                onNewConversation: {
                    navigation.selectedSection = .chat
                    chat.session.startNewConversation()
                }
            )
        }
        .onAppear {
            if reminders.pendingDeepLinkReminderId != nil {
                navigation.selectedSection = .reminders
            }
        }
        .onChange(of: reminders.pendingDeepLinkReminderId) { _, reminderId in
            if reminderId != nil {
                navigation.select(.reminders)
            }
        }
        .onChange(of: chat.askRequestId) { _, _ in
            navigation.select(.chat)
        }
        .onChange(of: navigation.isDrawerOpen) { _, isOpen in
            if isOpen {
                Task { await chat.history.loadIfNeeded() }
            }
        }
        .sensoryFeedback(.selection, trigger: navigation.hapticCount)
    }

    @ViewBuilder
    private var activeContent: some View {
        switch navigation.selectedSection {
        case .capture:
            CaptureRootView()
        case .chat:
            ChatRootView()
        case .reminders:
            RemindersRootView()
        case .library:
            LibraryRootView()
        case .settings:
            SettingsRootView()
        }
    }

    private func drawerProgress(width: CGFloat) -> CGFloat {
        guard width > 0 else { return 0 }
        let base: CGFloat = navigation.isDrawerOpen ? width : 0
        let clamped = min(max(base + dragOffset, 0), width)
        return clamped / width
    }

    private func closeDrawerGesture(width: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 12)
            .onChanged { value in
                guard navigation.isDrawerOpen else { return }
                dragOffset = min(0, value.translation.width)
            }
            .onEnded { value in
                guard navigation.isDrawerOpen else { return }
                let shouldClose = value.translation.width < -width * 0.25 || value.predictedEndTranslation.width < -140
                withAnimation(.interactiveSpring(response: 0.28, dampingFraction: 0.88)) {
                    dragOffset = 0
                    if shouldClose {
                        navigation.isDrawerOpen = false
                    }
                }
            }
    }
}

/// 左侧抽屉内容：品牌头、四大功能切换、最近对话列表、底部固定的「我」入口。
private struct SideDrawerPanel: View {
    let width: CGFloat
    let navigation: AppNavigation
    let session: SessionStore
    let onShowAllConversations: () -> Void

    @Environment(\.timeZone) private var timeZone
    private let capture = CaptureFeature.shared
    private let chat = ChatFeature.shared
    private let reminders = RemindersFeature.shared

    private var attentionCount: Int {
        guard let sections = reminders.list.sections else { return 0 }
        return sections.fired.count + sections.missed.count
    }

    var body: some View {
        GlassEffectContainer(spacing: 12) {
            VStack(alignment: .leading, spacing: 0) {
                brandHeader
                    .padding(.horizontal, 16)
                    .padding(.top, 14)
                    .padding(.bottom, 12)

                ScrollView(showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 18) {
                        primaryNavSection
                        recentChatsSection
                    }
                    .padding(.horizontal, 12)
                    .padding(.bottom, 16)
                }
                .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])

                settingsFooter
                    .padding(.horizontal, 12)
                    .padding(.vertical, 12)
            }
            .frame(maxHeight: .infinity, alignment: .top)
            .glassEffect(.regular, in: .rect(cornerRadius: 28, style: .continuous))
        }
    }

    private var brandHeader: some View {
        HStack(spacing: 10) {
            ZStack {
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .fill(AppTheme.brandFill.gradient)
                    .frame(width: 36, height: 36)
                Image(systemName: "sparkles")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(.white)
            }
            .glassEffect(
                .regular.tint(AppTheme.brandFill.opacity(0.35)), in: .rect(cornerRadius: 11, style: .continuous))
            VStack(alignment: .leading, spacing: 1) {
                Text("Cicada")
                    .font(.headline)
                if let host = session.credential?.server.host() {
                    Text(host)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            Spacer()
            Button {
                navigation.closeDrawer()
            } label: {
                Image(systemName: "sidebar.left")
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(.secondary)
                    .frame(width: 32, height: 32)
            }
            .glassEffect(.regular.interactive(), in: .circle)
            .buttonStyle(.plain)
            .accessibilityLabel("关闭菜单")
        }
    }

    private var primaryNavSection: some View {
        VStack(spacing: 4) {
            navRow(
                .capture, badge: capture.pendingCount > 0 ? "\(capture.pendingCount)" : nil, badgeTint: AppTheme.accent)
            navRow(.chat, badge: nil, badgeTint: .teal)
            navRow(.reminders, badge: attentionCount > 0 ? "\(attentionCount)" : nil, badgeTint: .red)
            navRow(.library, badge: nil, badgeTint: .indigo)
        }
    }

    private func navRow(_ section: AppSection, badge: String?, badgeTint: Color) -> some View {
        let isSelected = navigation.selectedSection == section
        return Button {
            navigation.select(section)
        } label: {
            HStack(spacing: 12) {
                AppIconBadge(
                    systemName: section.symbolName,
                    color: isSelected ? AppTheme.accent : section.accentColor,
                    size: 30,
                    cornerRadius: 8
                )
                Text(section.title)
                    .font(.body.weight(isSelected ? .semibold : .regular))
                    .foregroundStyle(isSelected ? AppTheme.accent : .primary)
                Spacer()
                if let badge {
                    Text(badge)
                        .font(.caption2.monospacedDigit().weight(.semibold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .glassEffect(.regular.tint(badgeTint), in: .capsule)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background {
                if isSelected {
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(AppTheme.accent.opacity(0.14))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .strokeBorder(AppTheme.accent.opacity(0.25), lineWidth: 0.6)
                        )
                }
            }
            .contentShape(.rect(cornerRadius: 14, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private var recentChatsSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("最近对话")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .padding(.leading, 8)
                Spacer()
                Button {
                    chat.session.startNewConversation()
                    navigation.select(.chat)
                } label: {
                    Label("新对话", systemImage: "plus")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(AppTheme.accent)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                }
                .glassEffect(.regular.tint(AppTheme.accent.opacity(0.16)).interactive(), in: .capsule)
                .buttonStyle(.plain)
            }

            if chat.history.phase == .loading, chat.history.items.isEmpty {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.mini)
                    Text("加载对话中…")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
            } else if chat.history.items.isEmpty {
                Text("还没有历史对话")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
            } else {
                VStack(spacing: 2) {
                    ForEach(chat.history.items.prefix(12)) { item in
                        let isCurrent =
                            navigation.selectedSection == .chat && chat.session.conversationId == item.id
                        Button {
                            chat.session.openConversation(id: item.id)
                            navigation.select(.chat)
                        } label: {
                            HStack(spacing: 8) {
                                Text(item.title)
                                    .font(.subheadline.weight(isCurrent ? .semibold : .regular))
                                    .foregroundStyle(isCurrent ? AppTheme.accent : .primary)
                                    .lineLimit(1)
                                Spacer(minLength: 4)
                                if let lastTurnAt = item.lastTurnAt {
                                    Text(DisplayDate.date(lastTurnAt, in: timeZone))
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                            }
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                            .background(
                                isCurrent ? AppTheme.accent.opacity(0.1) : Color.clear,
                                in: .rect(cornerRadius: 10, style: .continuous)
                            )
                            .contentShape(.rect(cornerRadius: 10, style: .continuous))
                        }
                        .buttonStyle(.plain)
                    }

                    if chat.history.hasMore || chat.history.items.count > 12 {
                        Button(action: onShowAllConversations) {
                            HStack {
                                Text("查看全部对话")
                                    .font(.caption.weight(.medium))
                                Spacer()
                                Image(systemName: "chevron.right")
                                    .font(.caption2)
                            }
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    private var settingsFooter: some View {
        let isSelected = navigation.selectedSection == .settings
        return Button {
            navigation.select(.settings)
        } label: {
            HStack(spacing: 11) {
                AppIconBadge(
                    systemName: "person.crop.circle.fill",
                    color: isSelected ? AppTheme.accent : .secondary,
                    size: 34,
                    cornerRadius: 10
                )
                VStack(alignment: .leading, spacing: 1) {
                    Text(session.credential?.deviceName ?? "我")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(isSelected ? AppTheme.accent : .primary)
                        .lineLimit(1)
                    Text("设置、同步与用量")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.tertiary)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .glassEffect(
                isSelected ? .regular.tint(AppTheme.accent.opacity(0.18)).interactive() : .regular.interactive(),
                in: .rect(cornerRadius: 16, style: .continuous)
            )
            .contentShape(.rect(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

/// 仅挂在五个主页面的根视图上：从屏幕左边缘向右滑动即可呼出侧边抽屉，不影响详情页的系统右滑返回。
private struct DrawerEdgeSwipeModifier: ViewModifier {
    @Environment(AppNavigation.self) private var navigation

    func body(content: Content) -> some View {
        content.simultaneousGesture(
            DragGesture(minimumDistance: 20, coordinateSpace: .global)
                .onEnded { value in
                    guard !navigation.isDrawerOpen,
                        value.startLocation.x < 36,
                        value.translation.width > 48,
                        abs(value.translation.width) > abs(value.translation.height) * 1.4
                    else { return }
                    navigation.openDrawer()
                }
        )
    }
}

extension View {
    /// 左边缘右滑呼出侧边抽屉。
    func drawerEdgeSwipe() -> some View {
        modifier(DrawerEdgeSwipeModifier())
    }
}
