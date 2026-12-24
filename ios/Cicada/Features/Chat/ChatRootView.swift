import CicadaDomain
import SwiftUI

/// 「问」标签的根视图：会话切换、流式消息列表、输入框与详情跳转。
struct ChatRootView: View {
    @Environment(\.scenePhase) private var scenePhase
    private let feature = ChatFeature.shared

    @State private var path = NavigationPath()
    @State private var showingHistory = false
    @FocusState private var isInputFocused: Bool

    var body: some View {
        @Bindable var model = feature.session
        NavigationStack(path: $path) {
            bodyContent(model)
                .navigationTitle(model.displayTitle)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button {
                            showingHistory = true
                        } label: {
                            Label("历史对话", systemImage: "line.3.horizontal")
                        }
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            model.startNewConversation()
                        } label: {
                            Label("新对话", systemImage: "square.and.pencil")
                        }
                    }
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    composerBar(model)
                }
                .navigationDestination(for: RecordRoute.self) { route in
                    RecordDetailView(recordId: route.recordId)
                }
                .navigationDestination(for: ReminderRoute.self) { route in
                    ReminderDetailView(reminderId: route.reminderId)
                }
                .sheet(isPresented: $showingHistory) {
                    ConversationListSheet(
                        model: feature.history,
                        currentId: model.conversationId,
                        onSelect: { id in model.openConversation(id: id) },
                        onNewConversation: { model.startNewConversation() }
                    )
                }
                .task(id: pollKey) {
                    await pollRunningTurn()
                }
                .onChange(of: feature.askRequestId) { _, _ in
                    path = NavigationPath()
                    isInputFocused = true
                }
                .errorAlert($model.errorMessage)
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
            ProgressView()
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
                } else {
                    Button("重试") {
                        Task { await model.loadDetail() }
                    }
                }
            }
        default:
            let turns = model.displayTurns
            if turns.isEmpty {
                suggestedQuestionsView(model)
            } else {
                messagesScrollView(model, turns: turns)
            }
        }
    }

    private func suggestedQuestionsView(_ model: ChatSessionModel) -> some View {
        ScrollView {
            VStack(spacing: 12) {
                Text("问点什么吧，比如：")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .padding(.top, 48)
                    .padding(.bottom, 4)

                ForEach(ChatDefaults.suggestedQuestions, id: \.self) { question in
                    Button {
                        model.inputText = question
                        isInputFocused = true
                    } label: {
                        HStack {
                            Text(question)
                                .font(.body)
                                .multilineTextAlignment(.leading)
                            Spacer()
                            Image(systemName: "arrow.up.left")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity)
                        .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 12))
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 20)
        }
        .scrollDismissesKeyboard(.interactively)
    }

    private func messagesScrollView(_ model: ChatSessionModel, turns: [DisplayTurn]) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 20) {
                    if model.hasMoreEarlier {
                        HStack {
                            Spacer()
                            if model.isLoadingEarlier {
                                ProgressView()
                            } else {
                                Button("加载更早的对话") {
                                    model.loadEarlierTurns()
                                }
                                .font(.subheadline)
                                .buttonStyle(.bordered)
                            }
                            Spacer()
                        }
                        .padding(.top, 4)
                    }

                    ForEach(turns) { turn in
                        VStack(alignment: .leading, spacing: 12) {
                            UserMessageBubble(text: turn.userText)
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
                                    model.send(text)
                                },
                                onNewConversation: {
                                    model.startNewConversation()
                                }
                            )
                        }
                        .id(turn.id)
                    }

                    Color.clear
                        .frame(height: 1)
                        .id("chat-bottom")
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 12)
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: turns.count) { _, _ in
                withAnimation(.easeOut(duration: 0.2)) {
                    proxy.scrollTo("chat-bottom", anchor: .bottom)
                }
            }
            .onChange(of: model.pending?.text.count) { _, _ in
                proxy.scrollTo("chat-bottom", anchor: .bottom)
            }
        }
    }

    private func composerBar(_ model: ChatSessionModel) -> some View {
        @Bindable var bindable = model
        let canSend = !model.inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return VStack(spacing: 0) {
            Divider()
            HStack(alignment: .bottom, spacing: 8) {
                TextField("问点什么…", text: $bindable.inputText, axis: .vertical)
                    .lineLimit(1...5)
                    .focused($isInputFocused)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 18))

                if model.isStreaming {
                    Button {
                        model.stop()
                    } label: {
                        Image(systemName: "stop.circle.fill")
                            .font(.system(size: 32))
                            .foregroundStyle(.red)
                    }
                    .accessibilityLabel("停止生成")
                } else {
                    Button {
                        isInputFocused = false
                        model.sendInput()
                    } label: {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.system(size: 32))
                            .foregroundStyle(canSend ? AnyShapeStyle(.tint) : AnyShapeStyle(.tertiary))
                    }
                    .disabled(!canSend)
                    .accessibilityLabel("发送")
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(.bar)
        }
    }
}
