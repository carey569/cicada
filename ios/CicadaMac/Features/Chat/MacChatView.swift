import CicadaDomain
import SwiftUI

/// 「问」桌面双栏视图：左侧历史会话列表，右侧流式对话、工具进度、引用跳转、隐私确认卡片与 👍/👎 反馈。
struct MacChatView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var model: MacChatModel?
    @State private var dislikeTurnId: String?
    @State private var dislikeComment: String = ""

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task {
            if model == nil {
                let created = MacChatModel(env: env)
                model = created
                await created.loadConversations()
                consumePendingPrompt(in: created)
            }
        }
        .onChange(of: env.pendingChatPrompt) { _, _ in
            if let model {
                consumePendingPrompt(in: model)
            }
        }
    }

    private func consumePendingPrompt(in model: MacChatModel) {
        guard let prompt = env.pendingChatPrompt, !prompt.isEmpty else { return }
        env.pendingChatPrompt = nil
        model.startNewConversation()
        if prompt.hasPrefix("关于这条记录") {
            model.inputText = prompt
        } else {
            Task { await model.send(prompt: prompt) }
        }
    }

    @ViewBuilder
    private func content(_ model: MacChatModel) -> some View {
        HSplitView {
            // 左侧会话列表
            VStack(spacing: 0) {
                HStack {
                    Text("对话")
                        .font(.headline)
                    Spacer()
                    Button {
                        model.startNewConversation()
                    } label: {
                        Label("新对话", systemImage: "plus")
                    }
                    .buttonStyle(.glassProminent)
                    .tint(MacTheme.accent)
                    .controlSize(.small)
                    .keyboardShortcut("n", modifiers: .command)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 12)

                Divider()

                if model.isLoadingConversations && model.conversations.isEmpty {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if model.conversations.isEmpty {
                    ContentUnavailableView("暂无历史对话", systemImage: "bubble.left.and.bubble.right")
                } else {
                    List(
                        selection: Binding(
                            get: { model.selectedConversationId },
                            set: { newId in
                                if let newId {
                                    Task { await model.openConversation(id: newId) }
                                }
                            }
                        )
                    ) {
                        ForEach(model.conversations) { conv in
                            VStack(alignment: .leading, spacing: 3) {
                                Text(conv.title)
                                    .font(.subheadline.weight(.medium))
                                    .lineLimit(1)
                                if let preview = conv.preview, !preview.isEmpty {
                                    Text(preview)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                }
                                if let last = conv.lastTurnAt {
                                    Text(DisplayDate.shortDateTime(last, in: env.session.timeZone))
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                            }
                            .padding(.vertical, 4)
                            .tag(conv.id)
                        }
                    }
                    .listStyle(.inset)
                }
            }
            .frame(minWidth: 230, idealWidth: 260, maxWidth: 320)

            // 右侧对话主区
            Group {
                if model.displayTurns.isEmpty && !model.isLoadingTurns {
                    emptyChatView(model)
                } else {
                    ScrollViewReader { proxy in
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 20) {
                                ForEach(model.displayTurns) { turn in
                                    turnView(turn, model: model)
                                        .id(turn.id)
                                }
                            }
                            .padding(.horizontal, 28)
                            .padding(.vertical, 22)
                            .frame(maxWidth: 860)
                            .frame(maxWidth: .infinity)
                        }
                        .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
                        .onChange(of: model.displayTurns.count) { _, _ in
                            if let lastId = model.displayTurns.last?.id {
                                withAnimation(.easeOut(duration: 0.2)) {
                                    proxy.scrollTo(lastId, anchor: .bottom)
                                }
                            }
                        }
                        .onChange(of: model.pendingTurn?.text.count) { _, _ in
                            if let lastId = model.displayTurns.last?.id {
                                proxy.scrollTo(lastId, anchor: .bottom)
                            }
                        }
                    }
                }
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                inputBar(model)
            }
            .frame(minWidth: 460, maxWidth: .infinity, maxHeight: .infinity)
        }
        .sheet(isPresented: Binding(get: { dislikeTurnId != nil }, set: { if !$0 { dislikeTurnId = nil } })) {
            VStack(alignment: .leading, spacing: 12) {
                Text("告诉 Cicada 哪里不好（可选）")
                    .font(.headline)
                Text("你的反馈会帮助它自动改进回答方式或行为准则。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                TextField("例如：回答太长、事实有误、不需要过度总结…", text: $dislikeComment, axis: .vertical)
                    .lineLimit(3...6)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Spacer()
                    Button("取消") {
                        dislikeTurnId = nil
                        dislikeComment = ""
                    }
                    Button("提交反馈") {
                        let id = dislikeTurnId
                        let note = dislikeComment.trimmingCharacters(in: .whitespacesAndNewlines)
                        dislikeTurnId = nil
                        dislikeComment = ""
                        if let id {
                            Task {
                                await model.submitFeedback(turnId: id, value: -1, comment: note.isEmpty ? nil : note)
                            }
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                }
            }
            .padding(20)
            .frame(width: 420)
        }
    }

    private func emptyChatView(_ model: MacChatModel) -> some View {
        GlassEffectContainer(spacing: 10) {
            VStack(spacing: 18) {
                Spacer()
                ZStack {
                    Image(systemName: "sparkles")
                        .font(.system(size: 26, weight: .medium))
                        .foregroundStyle(MacTheme.accent)
                }
                .frame(width: 58, height: 58)
                .glassEffect(.regular.tint(MacTheme.accent.opacity(0.18)), in: .circle)

                Text("随时向 Cicada 提问")
                    .font(.title2.weight(.semibold))
                Text("它会结合你的历史记录、长期记忆和画像来回答，也可以帮你设提醒或记住新偏好。")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 420)

                VStack(spacing: 10) {
                    ForEach(ChatDefaults.suggestedQuestions, id: \.self) { question in
                        Button {
                            Task { await model.send(prompt: question) }
                        } label: {
                            HStack {
                                Text(question)
                                    .font(.subheadline)
                                Spacer()
                                Image(systemName: "arrow.up.right")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            .padding(.horizontal, 16)
                            .padding(.vertical, 11)
                            .frame(maxWidth: 400)
                            .glassEffect(.regular.interactive(), in: .rect(cornerRadius: 14, style: .continuous))
                        }
                        .buttonStyle(.plain)
                    }
                }
                Spacer()
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder
    private func turnView(_ turn: DisplayTurn, model: MacChatModel) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            // 用户气泡
            HStack {
                Spacer(minLength: 80)
                Text(turn.userText)
                    .font(.body)
                    .foregroundStyle(.white)
                    .textSelection(.enabled)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(MacTheme.brandFill, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            }

            // 助手回答
            VStack(alignment: .leading, spacing: 10) {
                if !turn.tools.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(turn.tools) { tool in
                            HStack(spacing: 6) {
                                if tool.ok == nil {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: tool.ok == true ? "checkmark.circle.fill" : "xmark.circle.fill")
                                        .foregroundStyle(tool.ok == true ? MacTheme.accent : .red)
                                        .font(.caption)
                                }
                                Text(tool.label)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }

                // 敏感词审批卡片
                ForEach(turn.approvals) { approval in
                    approvalCard(approval, turnId: turn.turnId, model: model)
                }

                if turn.isThinking && turn.text.isEmpty {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在思考…")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }

                if !turn.text.isEmpty {
                    MacMarkdownView(
                        markdown: turn.text,
                        knownCitationIds: Set(turn.citations.map(\.recordId)),
                        onTapCitation: { recordId in
                            env.openRecord(id: recordId)
                        }
                    )
                }

                if let error = turn.error {
                    Label(error.message, systemImage: "exclamationmark.triangle.fill")
                        .font(.subheadline)
                        .foregroundStyle(.red)
                }

                // 创建的提醒卡片
                ForEach(turn.reminders) { reminder in
                    HStack(spacing: 8) {
                        Image(systemName: "alarm.fill")
                            .foregroundStyle(.orange)
                        Text("已设提醒：\(reminder.title)")
                            .font(.caption.weight(.medium))
                        if let next = reminder.nextFireAt {
                            Text(DisplayDate.shortDateTime(next, in: env.session.timeZone))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("查看") {
                            env.pendingReminderId = reminder.reminderId
                            env.selectedSection = .reminders
                        }
                        .buttonStyle(.borderless)
                        .font(.caption)
                    }
                    .padding(10)
                    .background(Color.orange.opacity(0.09), in: RoundedRectangle(cornerRadius: 8))
                }

                // 引用列表
                if !turn.citations.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("引用出处")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.secondary)
                        ForEach(turn.citations) { citation in
                            Button {
                                env.openRecord(id: citation.recordId)
                            } label: {
                                HStack(spacing: 8) {
                                    Text("#\(citation.recordId)")
                                        .font(.caption2.monospaced())
                                        .foregroundStyle(MacTheme.accent)
                                    Text(citation.title)
                                        .font(.caption.weight(.medium))
                                        .lineLimit(1)
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                        .font(.caption2)
                                        .foregroundStyle(.tertiary)
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 8))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.top, 4)
                }

                // 完成后显示复制 + 👍/👎 反馈
                if turn.status == .done, let turnId = turn.turnId {
                    HStack(spacing: 12) {
                        Button {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(turn.text, forType: .string)
                        } label: {
                            Label("复制", systemImage: "doc.on.doc")
                                .font(.caption)
                        }
                        .buttonStyle(.borderless)
                        .foregroundStyle(.secondary)

                        let currentVote = model.feedbackByTurnId[turnId]
                        Button {
                            Task { await model.submitFeedback(turnId: turnId, value: 1) }
                        } label: {
                            Image(systemName: currentVote == 1 ? "hand.thumbsup.fill" : "hand.thumbsup")
                                .foregroundStyle(currentVote == 1 ? MacTheme.accent : .secondary)
                        }
                        .buttonStyle(.borderless)
                        .help("回答不错")

                        Button {
                            dislikeTurnId = turnId
                            dislikeComment = ""
                        } label: {
                            Image(systemName: currentVote == -1 ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                                .foregroundStyle(currentVote == -1 ? .orange : .secondary)
                        }
                        .buttonStyle(.borderless)
                        .help("回答不好，给出改进建议")
                    }
                    .padding(.top, 2)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        }
    }

    private func approvalCard(_ approval: ApprovalPrompt, turnId: String?, model: MacChatModel) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(approval.question, systemImage: "shield.lefthalf.filled")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.orange)
            Text(approval.content)
                .font(.caption)
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 6))
            if approval.outcome == .pending, let turnId {
                HStack(spacing: 8) {
                    Button("允许发送") {
                        Task { await model.resolveApproval(turnId: turnId, callId: approval.callId, allow: true) }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                    .controlSize(.small)

                    Button("拒绝") {
                        Task { await model.resolveApproval(turnId: turnId, callId: approval.callId, allow: false) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            } else if let result = approval.outcome.resultText {
                Text(result)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(12)
        .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }

    @ViewBuilder
    private func inputBar(_ model: MacChatModel) -> some View {
        @Bindable var bindable = model
        let canSend = !model.inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        GlassEffectContainer(spacing: 10) {
            VStack(alignment: .leading, spacing: 6) {
                if let error = model.errorMessage {
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(.red)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 4)
                        .glassEffect(.regular.tint(.red.opacity(0.14)), in: .capsule)
                }
                HStack(alignment: .bottom, spacing: 10) {
                    TextField("向 Cicada 提问、查记录，或说「记住……」", text: $bindable.inputText, axis: .vertical)
                        .lineLimit(1...5)
                        .textFieldStyle(.plain)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .onSubmit {
                            Task { await model.sendCurrentInput() }
                        }

                    if model.isStreaming {
                        Button {
                            Task { await model.stopGenerating() }
                        } label: {
                            Label("停止", systemImage: "stop.fill")
                        }
                        .buttonStyle(.glassProminent)
                        .tint(.red)
                    } else {
                        Button {
                            Task { await model.sendCurrentInput() }
                        } label: {
                            Label("发送", systemImage: "arrow.up")
                        }
                        .buttonStyle(.glassProminent)
                        .tint(MacTheme.accent)
                        .disabled(!canSend)
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .glassEffect(.regular.interactive(), in: .rect(cornerRadius: 20, style: .continuous))
            }
            .frame(maxWidth: 860)
            .frame(maxWidth: .infinity)
            .padding(.horizontal, 24)
            .padding(.top, 6)
            .padding(.bottom, 14)
        }
    }
}
