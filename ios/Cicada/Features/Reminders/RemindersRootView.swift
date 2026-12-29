import CicadaDomain
import SwiftUI
import UIKit

/// 「提醒」标签的根视图：待处理 → 已错过 → 即将到来 → 重复 → 已完成（默认折叠）。
struct RemindersRootView: View {
    @Environment(\.timeZone) private var timeZone
    @Environment(\.openURL) private var openURL
    private let feature = RemindersFeature.shared
    @State private var path = NavigationPath()
    @State private var showingCreate = false
    @State private var completeHapticCount = 0
    @State private var selectionHapticCount = 0

    var body: some View {
        @Bindable var list = feature.list
        NavigationStack(path: $path) {
            content
                .drawerEdgeSwipe()
                .navigationTitle("提醒")
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        DrawerMenuButton()
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            showingCreate = true
                        } label: {
                            Label("新建", systemImage: "plus")
                        }
                    }
                }
                .navigationDestination(for: ReminderRoute.self) { route in
                    ReminderDetailView(reminderId: route.reminderId)
                }
                .navigationDestination(for: RecordRoute.self) { route in
                    RecordDetailView(recordId: route.recordId)
                }
                .sheet(isPresented: $showingCreate) {
                    ReminderEditorSheet(existing: nil) { created in
                        list.toast = "提醒已创建"
                        path.append(ReminderRoute(reminderId: created.id))
                    }
                }
                .sheet(item: $list.snoozingReminder) { target in
                    SnoozeReminderSheet(
                        reminder: target,
                        fallbackTimeZone: timeZone,
                        isBusy: list.busyIds.contains(target.id)
                    ) { choice in
                        await list.snooze(target, choice: choice)
                    }
                }
                .task {
                    consumeDeepLink()
                    await list.loadIfNeeded()
                }
                .onChange(of: feature.pendingDeepLinkReminderId) { _, _ in
                    consumeDeepLink()
                }
                .errorAlert($list.errorMessage)
                .libraryToast($list.toast)
                .sensoryFeedback(.success, trigger: completeHapticCount)
                .sensoryFeedback(.selection, trigger: selectionHapticCount)
        }
    }

    @ViewBuilder
    private var content: some View {
        let list = feature.list
        switch list.phase {
        case .idle, .loading:
            ProgressView()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message):
            ContentUnavailableView {
                Label("加载失败", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                Button("重试") {
                    Task { await list.reload() }
                }
            }
        case .loaded:
            if let sections = list.sections {
                if sections.isEmpty {
                    emptyView
                } else {
                    sectionsList(sections)
                }
            }
        }
    }

    private var emptyView: some View {
        ScrollView {
            VStack(spacing: 16) {
                permissionBanner
                ContentUnavailableView {
                    Label("没有提醒", systemImage: "bell")
                } description: {
                    Text("在「记」里写一句「明天 9 点提醒我……」，或点右上角「新建」就能创建。")
                } actions: {
                    Button("新建提醒") { showingCreate = true }
                        .buttonStyle(.glassProminent)
                        .tint(AppTheme.accent)
                }
                .padding(.top, 48)
            }
            .padding(.horizontal)
        }
        .refreshable { await feature.list.reload() }
    }

    private func sectionsList(_ sections: ReminderSections) -> some View {
        let list = feature.list
        return List {
            if feature.notifications.isEnabled, feature.notifications.notificationsDenied {
                Section {
                    Button {
                        if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                            openURL(url)
                        }
                    } label: {
                        Label("通知权限已关闭，点此去系统设置开启提醒通知", systemImage: "bell.slash")
                            .font(.subheadline)
                            .foregroundStyle(.orange)
                    }
                }
            }

            if !sections.fired.isEmpty {
                Section("待处理") {
                    ForEach(sections.fired) { item in
                        reminderRow(item, showInlineActions: true)
                    }
                }
            }

            if !sections.missed.isEmpty {
                Section("已错过") {
                    ForEach(sections.missed) { item in
                        reminderRow(item, showInlineActions: true)
                    }
                }
            }

            if !sections.upcoming.isEmpty {
                Section("即将到来") {
                    ForEach(sections.upcoming) { item in
                        reminderRow(item, showInlineActions: false)
                    }
                }
            }

            if !sections.recurring.isEmpty {
                Section("重复") {
                    ForEach(sections.recurring) { item in
                        reminderRow(item, showInlineActions: false)
                    }
                }
            }

            if sections.historyTotal > 0 {
                Section {
                    Button {
                        withAnimation {
                            list.isHistoryExpanded.toggle()
                        }
                    } label: {
                        HStack {
                            Image(systemName: list.isHistoryExpanded ? "chevron.down" : "chevron.right")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            Text("已完成（\(sections.historyTotal)）")
                                .foregroundStyle(.primary)
                            Spacer()
                        }
                    }
                    .accessibilityHint(list.isHistoryExpanded ? "点按折叠" : "点按展开")

                    if list.isHistoryExpanded {
                        ForEach(sections.history) { item in
                            reminderRow(item, showInlineActions: false)
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(.compact)
        .scrollDismissesKeyboard(.immediately)
        .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
        .refreshable { await list.reload() }
    }

    @ViewBuilder
    private var permissionBanner: some View {
        if feature.notifications.isEnabled, feature.notifications.notificationsDenied {
            Button {
                if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                    openURL(url)
                }
            } label: {
                Label("通知权限已关闭，去「设置」里打开", systemImage: "bell.slash")
                    .font(.subheadline)
                    .foregroundStyle(.orange)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(14)
                    .glassEffect(
                        .regular.tint(.orange.opacity(0.16)).interactive(),
                        in: .rect(cornerRadius: 16, style: .continuous)
                    )
            }
        }
    }

    @ViewBuilder
    private func reminderRow(_ item: ReminderItem, showInlineActions: Bool) -> some View {
        let list = feature.list
        let isBusy = list.busyIds.contains(item.id)
        HStack(spacing: 10) {
            NavigationLink(value: ReminderRoute(reminderId: item.id)) {
                HStack(spacing: 12) {
                    AppIconBadge(
                        systemName: item.symbolName,
                        color: iconColor(for: item),
                        size: 34,
                        cornerRadius: 9
                    )
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.title)
                            .font(.body)
                            .lineLimit(1)
                            .strikethrough(item.isEnded)
                            .foregroundStyle(item.isEnded ? .secondary : .primary)
                        Text(item.rowSubtitle(fallbackTimeZone: timeZone))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
            }

            if showInlineActions {
                Button {
                    completeHapticCount += 1
                    list.complete(item)
                } label: {
                    Image(systemName: "checkmark")
                        .font(.subheadline.weight(.semibold))
                }
                .buttonStyle(.glassProminent)
                .tint(AppTheme.accent)
                .controlSize(.small)
                .disabled(isBusy)
                .accessibilityLabel("完成：\(item.title)")

                Button("推迟") {
                    selectionHapticCount += 1
                    list.snoozingReminder = item
                }
                .buttonStyle(.glass)
                .controlSize(.small)
                .disabled(isBusy)
            }
        }
        .padding(.vertical, 2)
        .swipeActions(edge: .leading, allowsFullSwipe: item.isOpen) {
            if item.isOpen {
                Button {
                    completeHapticCount += 1
                    list.complete(item)
                } label: {
                    Label("完成", systemImage: "checkmark")
                }
                .tint(AppTheme.accent)
            }
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            if item.isOpen, item.rrule == nil {
                Button(role: .destructive) {
                    list.cancel(item)
                } label: {
                    Label("删除", systemImage: "trash")
                }
            }
            if item.canSnooze() {
                Button {
                    list.snoozingReminder = item
                } label: {
                    Label("推迟", systemImage: "clock")
                }
                .tint(.orange)
            }
        }
    }

    private func iconColor(for item: ReminderItem) -> Color {
        switch item.status {
        case .fired: AppTheme.accent
        case .missed: .orange
        case .active: item.rrule == nil ? AppTheme.accent : .blue
        case .done, .cancelled: .secondary
        }
    }

    private func consumeDeepLink() {
        guard let reminderId = feature.pendingDeepLinkReminderId else { return }
        feature.pendingDeepLinkReminderId = nil
        path = NavigationPath()
        path.append(ReminderRoute(reminderId: reminderId))
    }
}
