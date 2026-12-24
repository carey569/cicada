import CicadaDomain
import SwiftUI

/// 「问」标签的根视图：会话切换、智能贴底流式消息列表、回到底部悬浮按钮、输入框动效与详情跳转。
struct ChatRootView: View {
    @Environment(\.scenePhase) private var scenePhase
    private let feature = ChatFeature.shared

    @State private var path = NavigationPath()
    @State private var isNearBottom = true
    @State private var scrollToBottomTrigger = 0
    @State private var sendHapticCount = 0
    @State private var stopHapticCount = 0
    @State private var selectionHapticCount = 0
    @FocusState private var isInputFocused: Bool

    var body: some View {
        @Bindable var model = feature.session
        NavigationStack(path: $path) {
            VStack(spacing: 0) {
                bodyContent(model)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                composerBar(model)
            }
            .drawerEdgeSwipe()
            .navigationTitle(model.displayTitle)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    DrawerMenuButton()
                }
                ToolbarItem(placement: .topBarTrailing) {
                    if isInputFocused {
                        Button("收起") {
                            isInputFocused = false
                            AppTheme.dismissKeyboard()
                        }
                    } else {
                        Button {
                            selectionHapticCount += 1
                            withAnimation(.snappy(duration: 0.22)) {
                                model.startNewConversation()
                            }
                        } label: {
                            Label("新对话", systemImage: "square.and.pencil")
                        }
                    }
                }
            }
            .navigationDestination(for: RecordRoute.self) { route in
                RecordDetailView(recordId: route.recordId)
            }
            .navigationDestination(for: ReminderRoute.self) { route in
                ReminderDetailView(reminderId: route.reminderId)
            }
            .task(id: pollKey) {
                await pollRunningTurn()
            }
            .onChange(of: feature.askRequestId) { _, _ in
                path = NavigationPath()
                isNearBottom = true
                isInputFocused = true
            }
            .errorAlert($model.errorMessage)
            .sensoryFeedback(.impact(weight: .light), trigger: sendHapticCount)
            .sensoryFeedback(.impact(weight: .medium), trigger: stopHapticCount)
            .sensoryFeedback(.selection, trigger: selectionHapticCount)
        }
    }

    private var pollKey: Bool {
        feature.session.needsRunningPoll && scenePhase == .active
    }

    private func pollRunningTurn() async {
        guard pollKey else { return }
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            await feature.session.refreshSilently()
        }
    }

    @ViewBuilder
    private func bodyContent(_ model: ChatSessionModel) -> some View {
        switch model.phase {
        case .loading where model.displayTurns.isEmpty:
            VStack(spacing: 12) {
                ThinkingPulseView(label: "正在加载对话…")
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let message, let isNotFound) where model.displayTurns.isEmpty:
            ContentUnavailableView {
                Label(isNotFound ? "找不到这个对话" : "加载失败", systemImage: "exclamationmark.triangle")
            } description: {
                Text(message)
            } actions: {
                if isNotFound {
                    Button("开始新对话") { model.startNewConversation() }
                        .buttonStyle(.borderedProminent)
                        .tint(ChatTheme.brandAccent)
                } else {
                    Button("重试") {
                        Task { await model.loadDetail() }
                    }
                }
            }
        default:
            let turns = model.displayTurns
            if turns.isEmpty {
                WelcomeQuestionsView { question in
                    selectionHapticCount += 1
                    model.inputText = question
                    isInputFocused = true
                }
                .onTapGesture {
                    isInputFocused = false
                    AppTheme.dismissKeyboard()
                }
            } else {
                messagesScrollView(model, turns: turns)
            }
        }
    }

    private func messagesScrollView(_ model: ChatSessionModel, turns: [DisplayTurn]) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 24) {
                    if model.hasMoreEarlier {
                        HStack {
                            Spacer()
                            if model.isLoadingEarlier {
                                ProgressView()
                                    .controlSize(.small)
                            } else {
                                Button {
                                    model.loadEarlierTurns()
                                } label: {
                                    Label("加载更早的对话", systemImage: "clock.arrow.circlepath")
                                        .font(.footnote.weight(.medium))
                                }
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                            }
                            Spacer()
                        }
                        .padding(.top, 4)
                    }

                    ForEach(turns) { turn in
                        VStack(alignment: .leading, spacing: 14) {
                            UserMessageBubble(
                                text: turn.userText,
                                canRetry: !model.isStreaming,
                                onRetry: {
                                    sendHapticCount += 1
                                    isNearBottom = true
                                    model.send(turn.userText)
                                }
                            )
                            AssistantTurnView(
                                conversationId: model.conversationId,
                                turn: turn,
                                canRetry: !model.isStreaming,
                                resolvingApprovals: model.resolvingApprovals,
                                approvalErrors: model.approvalErrors,
                                onOpenRecord: { recordId in
                                    path.append(RecordRoute(recordId: recordId))
                                },
                                onOpenReminder: { reminderId in
                                    path.append(ReminderRoute(reminderId: reminderId))
                                },
                                onResolveApproval: { turnId, callId, allow in
                                    model.resolveApproval(turnId: turnId, callId: callId, allow: allow)
                                },
                                onRetry: { text in
                                    sendHapticCount += 1
                                    isNearBottom = true
                                    model.send(text)
                                },
                                onNewConversation: {
                                    selectionHapticCount += 1
                                    model.startNewConversation()
                                }
                            )
                        }
                        .id(turn.id)
                        .transition(
                            .asymmetric(
                                insertion: .move(edge: .bottom).combined(with: .opacity),
                                removal: .opacity
                            )
                        )
                    }

                    Color.clear
                        .frame(height: 8)
                        .id("chat-bottom")
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
            }
            .scrollDismissesKeyboard(.immediately)
            .scrollBounceBehavior(.always)
            .onTapGesture {
                if isInputFocused {
                    isInputFocused = false
                    AppTheme.dismissKeyboard()
                }
            }
            .onScrollGeometryChange(for: Bool.self) { geometry in
                let distanceFromBottom =
                    geometry.contentSize.height - (geometry.contentOffset.y + geometry.visibleRect.height)
                return distanceFromBottom < 80
            } action: { _, nearBottom in
                if isNearBottom != nearBottom {
                    withAnimation(.snappy(duration: 0.2)) {
                        isNearBottom = nearBottom
                    }
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if !isNearBottom {
                    Button {
                        selectionHapticCount += 1
                        isNearBottom = true
                        scrollToBottomTrigger += 1
                    } label: {
                        Image(systemName: "arrow.down")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.primary)
                            .frame(width: 38, height: 38)
                            .background(.ultraThinMaterial, in: .circle)
                            .overlay(
                                Circle()
                                    .strokeBorder(Color(.separator).opacity(0.45), lineWidth: 0.6)
                            )
                            .shadow(color: .black.opacity(0.12), radius: 8, y: 3)
                    }
                    .padding(.trailing, 16)
                    .padding(.bottom, 12)
                    .accessibilityLabel("回到底部")
                    .transition(.scale(scale: 0.7).combined(with: .opacity))
                }
            }
            .onChange(of: turns.count) { _, _ in
                guard isNearBottom else { return }
                withAnimation(.easeOut(duration: 0.22)) {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
            .onChange(of: model.pending?.text.count) { _, _ in
                guard isNearBottom else { return }
                proxy.scrollTo("chat-bottom", anchor: .bottom)
            }
            .onChange(of: model.pending?.approvals.count) { _, _ in
                guard isNearBottom else { return }
                withAnimation(.easeOut(duration: 0.2)) {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
            .onChange(of: scrollToBottomTrigger) { _, _ in
                withAnimation(.snappy(duration: 0.28)) {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
            .onChange(of: model.conversationId) { _, _ in
                isNearBottom = true
                proxy.scrollTo("chat-bottom", anchor: .bottom)
            }
            .onAppear {
                if !turns.isEmpty {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
        }
    }

    private func composerBar(_ model: ChatSessionModel) -> some View {
        @Bindable var bindable = model
        let canSend = !model.inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return HStack(alignment: .bottom, spacing: 6) {
            if isInputFocused {
                Button {
                    isInputFocused = false
                    AppTheme.dismissKeyboard()
                } label: {
                    Image(systemName: "keyboard.chevron.compact.down")
                        .font(.system(size: 19, weight: .medium))
                        .foregroundStyle(.secondary)
                        .frame(width: 32, height: 36)
                }
                .accessibilityLabel("收起键盘")
                .transition(.scale(scale: 0.8).combined(with: .opacity))
            }

            TextField("问点什么…", text: $bindable.inputText, axis: .vertical)
                .lineLimit(1...5)
                .focused($isInputFocused)
                .padding(.horizontal, 10)
                .padding(.vertical, 8)

            Button {
                if model.isStreaming {
                    stopHapticCount += 1
                    model.stop()
                } else {
                    sendHapticCount += 1
                    isInputFocused = false
                    AppTheme.dismissKeyboard()
                    isNearBottom = true
                    withAnimation(.snappy(duration: 0.24)) {
                        model.sendInput()
                    }
                }
            } label: {
                Image(systemName: model.isStreaming ? "stop.circle.fill" : "arrow.up.circle.fill")
                    .font(.system(size: 32))
                    .foregroundStyle(
                        model.isStreaming
                            ? AnyShapeStyle(.red)
                            : (canSend ? AnyShapeStyle(ChatTheme.brandAccent) : AnyShapeStyle(.tertiary))
                    )
                    .contentTransition(.symbolEffect(.replace))
                    .frame(width: 34, height: 36)
            }
            .disabled(!model.isStreaming && !canSend)
            .scaleEffect(model.isStreaming || canSend ? 1 : 0.94)
            .animation(.snappy(duration: 0.2), value: model.isStreaming)
            .animation(.snappy(duration: 0.2), value: canSend)
            .accessibilityLabel(model.isStreaming ? "停止生成" : "发送")
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(.ultraThinMaterial, in: .rect(cornerRadius: 24, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 24, style: .continuous)
                .strokeBorder(
                    isInputFocused ? ChatTheme.brandAccent.opacity(0.5) : Color(.separator).opacity(0.35),
                    lineWidth: isInputFocused ? 1.1 : 0.6
                )
        )
        .shadow(color: .black.opacity(0.08), radius: 10, y: 3)
        .padding(.horizontal, 12)
        .padding(.top, 4)
        .padding(.bottom, 8)
        .animation(.snappy(duration: 0.2), value: isInputFocused)
    }
}

/// 空对话欢迎页：精致徽标 + 带分类图标的快捷问题卡片。
private struct WelcomeQuestionsView: View {
    let onPick: (String) -> Void
    @State private var appeared = false

    private static let prompts: [(icon: String, text: String)] = [
        ("lightbulb", ChatDefaults.suggestedQuestions[0]),
        ("bell.badge", ChatDefaults.suggestedQuestions[1]),
        ("calendar.badge.clock", ChatDefaults.suggestedQuestions[2]),
    ]

    var body: some View {
        ScrollView {
            VStack(spacing: 22) {
                VStack(spacing: 10) {
                    ZStack {
                        Circle()
                            .fill(ChatTheme.brandAccent.opacity(0.14))
                            .frame(width: 58, height: 58)
                        Image(systemName: "sparkles")
                            .font(.system(size: 26, weight: .medium))
                            .foregroundStyle(ChatTheme.brandAccent)
                    }
                    Text("有什么想问我的？")
                        .font(.title3.weight(.semibold))
                    Text("基于你的记录回答并标出处，也可以直接帮你设提醒")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .padding(.top, 44)
                .opacity(appeared ? 1 : 0)
                .offset(y: appeared ? 0 : 8)

                VStack(spacing: 10) {
                    ForEach(Array(Self.prompts.enumerated()), id: \.offset) { index, prompt in
                        Button {
                            onPick(prompt.text)
                        } label: {
                            HStack(spacing: 12) {
                                Image(systemName: prompt.icon)
                                    .font(.subheadline)
                                    .foregroundStyle(ChatTheme.brandAccent)
                                    .frame(width: 24)
                                Text(prompt.text)
                                    .font(.subheadline)
                                    .foregroundStyle(.primary)
                                    .multilineTextAlignment(.leading)
                                Spacer()
                                Image(systemName: "arrow.up.left")
                                    .font(.caption.weight(.medium))
                                    .foregroundStyle(.tertiary)
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 13)
                            .frame(maxWidth: .infinity)
                            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 14))
                            .overlay(
                                RoundedRectangle(cornerRadius: 14)
                                    .strokeBorder(Color(.separator).opacity(0.3), lineWidth: 0.6)
                            )
                        }
                        .buttonStyle(ChatPressableCardStyle())
                        .opacity(appeared ? 1 : 0)
                        .offset(y: appeared ? 0 : 12)
                        .animation(.snappy(duration: 0.32).delay(Double(index) * 0.05), value: appeared)
                    }
                }
            }
            .padding(.horizontal, 20)
        }
        .scrollDismissesKeyboard(.immediately)
        .scrollBounceBehavior(.always)
        .onAppear {
            withAnimation(.snappy(duration: 0.3)) {
                appeared = true
            }
        }
    }
}
