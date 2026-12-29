import CicadaDomain
import SwiftUI
import UIKit

/// 「记」：上面是时间线（本机待上传的在最上面，下面按天分组），底部是输入栏。
struct CaptureRootView: View {
    @Environment(\.timeZone) private var timeZone
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @FocusState private var isInputFocused: Bool
    private let feature = CaptureFeature.shared

    var body: some View {
        @Bindable var timeline = feature.timeline
        @Bindable var bindable = feature
        NavigationStack {
            CaptureTimelineList(feature: feature, timeZone: timeZone)
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    CaptureInputBar(feature: feature, isFocused: $isInputFocused)
                }
                .drawerEdgeSwipe()
                .navigationTitle("记")
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        DrawerMenuButton()
                    }
                    if isInputFocused {
                        ToolbarItem(placement: .topBarTrailing) {
                            Button("收起") {
                                isInputFocused = false
                                AppTheme.dismissKeyboard()
                            }
                        }
                    } else if feature.pendingCount > 0 {
                        ToolbarItem(placement: .topBarTrailing) {
                            Label("待上传 \(feature.pendingCount)", systemImage: "icloud.and.arrow.up")
                                .labelStyle(.titleAndIcon)
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .navigationDestination(for: RecordRoute.self) { route in
                    RecordDetailView(recordId: route.recordId)
                }
                .overlay(alignment: .top) {
                    CaptureToastView(toast: feature.toast)
                }
                .refreshable { await feature.timeline.reload() }
                .task { await feature.timeline.loadIfNeeded() }
                .task(id: pollKey) { await poll() }
                .errorAlert($timeline.message)
                .alert("没有麦克风权限", isPresented: $bindable.showsMicrophoneDenied) {
                    Button("去设置") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
                    }
                    Button("好", role: .cancel) {}
                } message: {
                    Text("请在系统设置里允许 Cicada 使用麦克风。")
                }
                .sheet(
                    isPresented: Binding(
                        get: { feature.attachments.isPresented },
                        set: { if !$0 { feature.attachments.cancel() } }
                    )
                ) {
                    AttachmentSheet(feature: feature)
                }
        }
    }

    /// 有记录在识别中、App 在前台、页面可见（`.task` 随页面消失取消）时每 3 秒刷新。
    private var pollKey: Bool {
        feature.timeline.hasProcessing && scenePhase == .active
    }

    private func poll() async {
        guard pollKey else { return }
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            await feature.timeline.refreshLoadedPages()
        }
    }
}

/// 时间线列表。
private struct CaptureTimelineList: View {
    let feature: CaptureFeature
    let timeZone: TimeZone

    var body: some View {
        let timeline = feature.timeline
        List {
            if !feature.pendingItems.isEmpty {
                Section("本机待上传") {
                    ForEach(feature.pendingItems) { item in
                        PendingCaptureRow(
                            item: item,
                            progress: feature.uploadProgress[item.id],
                            isQueuePaused: feature.isQueuePaused,
                            timeZone: timeZone,
                            onRetry: { feature.retryPending(item.id) },
                            onRemove: { feature.removePending(item.id) }
                        )
                    }
                }
            }
            serverPart(timeline)
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(.compact)
        .scrollDismissesKeyboard(.immediately)
        .scrollBounceBehavior(.always)
        .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
    }

    @ViewBuilder
    private func serverPart(_ timeline: CaptureTimelineModel) -> some View {
        switch timeline.phase {
        case .idle, .loading:
            HStack {
                Spacer()
                ProgressView("正在加载最近的记录")
                Spacer()
            }
            .padding(.vertical, 40)
            .listRowSeparator(.hidden)
        case .failed(let message):
            ContentUnavailableView {
                Label("没加载出来", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                Button("重试") { Task { await timeline.reload() } }
            }
            .listRowSeparator(.hidden)
        case .loaded:
            if timeline.records.isEmpty && feature.pendingItems.isEmpty {
                ContentUnavailableView(
                    "还没有记录",
                    systemImage: "square.and.pencil",
                    description: Text("写点什么，或者点麦克风说几句。")
                )
                .listRowSeparator(.hidden)
            }
            ForEach(TimelineDay.group(timeline.records, timeZone: timeZone)) { day in
                Section(day.title) {
                    ForEach(day.records) { record in
                        CaptureRecordRow(record: record, timeline: timeline, timeZone: timeZone)
                    }
                }
            }
            if timeline.hasMore {
                HStack {
                    Spacer()
                    ProgressView()
                    Spacer()
                }
                .listRowSeparator(.hidden)
                .task(id: timeline.records.count) { await timeline.loadMore() }
            }
        }
    }
}

/// 顶部的轻提示。
private struct CaptureToastView: View {
    let toast: CaptureToast

    var body: some View {
        if let message = toast.message {
            Text(message)
                .font(.subheadline.weight(.medium))
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .glassEffect(.regular, in: .capsule)
                .padding(.top, 8)
                .transition(.move(edge: .top).combined(with: .opacity))
                .accessibilityAddTraits(.isStaticText)
                .onAppear { UIAccessibility.post(notification: .announcement, argument: message) }
                .id(message)
        }
    }
}
