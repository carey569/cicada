import CicadaDomain
import SwiftUI
import UIKit

/// 回答页视觉主题色（复用全局翡翠绿主题，兼顾浅色与深色模式）。
enum ChatTheme {
    static let brandAccent = AppTheme.accent
}

/// 卡片按压时的轻微弹性缩放效果。
typealias ChatPressableCardStyle = PressableCardStyle

/// 精致的三点呼吸脉冲动效（思考中 / 流式生成中）。
struct ThinkingPulseView: View {
    let label: String

    var body: some View {
        TimelineView(.animation(minimumInterval: 0.05)) { context in
            let phase = context.date.timeIntervalSinceReferenceDate * 3.2
            HStack(spacing: 8) {
                HStack(spacing: 4) {
                    ForEach(0..<3, id: \.self) { index in
                        let wave = (sin(phase - Double(index) * 0.85) + 1) / 2
                        Circle()
                            .fill(ChatTheme.brandAccent)
                            .frame(width: 6, height: 6)
                            .scaleEffect(0.75 + 0.35 * wave)
                            .opacity(0.35 + 0.65 * wave)
                    }
                }
                Text(label)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(Color(.secondarySystemBackground), in: .capsule)
        }
    }
}

/// 流式输出正文末尾的细腻脉动点（提示仍在持续生成）。
private struct StreamingTailDot: View {
    var body: some View {
        TimelineView(.animation(minimumInterval: 0.08)) { context in
            let wave = (sin(context.date.timeIntervalSinceReferenceDate * 4.5) + 1) / 2
            HStack(spacing: 6) {
                Circle()
                    .fill(ChatTheme.brandAccent)
                    .frame(width: 7, height: 7)
                    .scaleEffect(0.8 + 0.35 * wave)
                    .opacity(0.4 + 0.6 * wave)
                Text("生成中")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
            .padding(.top, 2)
        }
    }
}

/// 用户说的话（右侧不对称圆角气泡，支持长按复制或重新提问）。
struct UserMessageBubble: View {
    let text: String
    let canRetry: Bool
    let onRetry: () -> Void

    private var bubbleShape: UnevenRoundedRectangle {
        UnevenRoundedRectangle(
            topLeadingRadius: 18,
            bottomLeadingRadius: 18,
            bottomTrailingRadius: 5,
            topTrailingRadius: 18,
            style: .continuous
        )
    }

    var body: some View {
        HStack {
            Spacer(minLength: 48)
            Text(text)
                .font(.body)
                .lineSpacing(3.5)
                .foregroundStyle(.white)
                .textSelection(.enabled)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(ChatTheme.brandAccent.gradient, in: bubbleShape)
                .shadow(color: ChatTheme.brandAccent.opacity(0.18), radius: 6, y: 2)
                .contextMenu {
                    Button {
                        UIPasteboard.general.string = text
                    } label: {
                        Label("复制", systemImage: "doc.on.doc")
                    }
                    if canRetry {
                        Button(action: onRetry) {
                            Label("重新发送", systemImage: "arrow.clockwise")
                        }
                    }
                }
        }
    }
}

/// 助手的一整轮回答区域（品牌微标、工具胶囊、隐私确认、思考/流式状态、Markdown 正文、引用横滑卡、提醒卡、底部复制栏）。
struct AssistantTurnView: View {
    let conversationId: String?
    let turn: DisplayTurn
    let canRetry: Bool
    let resolvingApprovals: Set<String>
    let approvalErrors: [String: String]
    let onOpenRecord: (String) -> Void
    let onOpenReminder: (String) -> Void
    let onResolveApproval: (String, String, Bool) -> Void
    let onRetry: (String) -> Void
    let onNewConversation: () -> Void

    @State private var copiedAnswer = false
    @State private var copyFeedbackCount = 0
    @State private var feedbackValue: Int?
    @State private var askingDislikeReason = false
    @State private var dislikeReason = ""
    @State private var isSubmittingFeedback = false

    private var isGenerating: Bool {
        turn.status == .streaming || turn.status == .running
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            assistantHeader

            if !turn.tools.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(turn.tools) { tool in
                        ToolStatusRow(tool: tool)
                            .transition(.opacity.combined(with: .move(edge: .top)))
                    }
                }
                .animation(.snappy(duration: 0.25), value: turn.tools)
            }

            if let conversationId, let turnId = turn.turnId, !turn.approvals.isEmpty {
                ForEach(turn.approvals) { approval in
                    ApprovalCardView(
                        approval: approval,
                        isResolving: resolvingApprovals.contains(approval.callId),
                        errorMessage: approvalErrors[approval.callId],
                        onDecide: { allow in
                            onResolveApproval(turnId, approval.callId, allow)
                        }
                    )
                    .transition(.scale(scale: 0.96).combined(with: .opacity))
                }
                .id(conversationId)
                .animation(.snappy(duration: 0.25), value: turn.approvals)
            }

            if turn.status == .streaming, turn.text.isEmpty, turn.isThinking || turn.tools.isEmpty {
                ThinkingPulseView(label: "正在思考…")
                    .transition(.opacity)
            }

            if turn.status == .running, turn.text.isEmpty {
                ThinkingPulseView(label: "回答生成中…")
                    .transition(.opacity)
            }

            if !turn.text.isEmpty {
                MarkdownAnswerView(
                    text: turn.text,
                    knownCitationIds: Set(turn.citations.map(\.recordId)),
                    onOpenRecord: onOpenRecord
                )
                .contextMenu {
                    Button {
                        copyAnswer()
                    } label: {
                        Label("复制整段回答", systemImage: "doc.on.doc")
                    }
                }
            }

            if turn.status == .streaming, !turn.text.isEmpty {
                StreamingTailDot()
            }

            if !turn.citations.isEmpty {
                CitationsShelfView(citations: turn.citations, onOpenRecord: onOpenRecord)
                    .padding(.top, 2)
                    .transition(.opacity.combined(with: .move(edge: .bottom)))
            }

            if !turn.reminders.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(turn.reminders) { reminder in
                        ChatReminderCardView(reminder: reminder) {
                            onOpenReminder(reminder.reminderId)
                        }
                    }
                }
                .padding(.top, 2)
                .transition(.opacity.combined(with: .move(edge: .bottom)))
            }

            if turn.status == .error {
                errorBox
                    .transition(.opacity.combined(with: .scale(scale: 0.98)))
            } else if !isGenerating, !turn.text.isEmpty || turn.status == .stopped {
                footerActionBar
                    .transition(.opacity)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .animation(.snappy(duration: 0.24), value: turn.status)
        .sensoryFeedback(.success, trigger: copyFeedbackCount)
    }

    private var assistantHeader: some View {
        HStack(spacing: 7) {
            ZStack {
                Circle()
                    .fill(ChatTheme.brandAccent.opacity(0.14))
                    .frame(width: 22, height: 22)
                Image(systemName: "sparkles")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(ChatTheme.brandAccent)
                    .symbolEffect(.pulse, isActive: isGenerating)
            }
            Text("Cicada")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
        }
    }

    private var footerActionBar: some View {
        HStack(spacing: 14) {
            if !turn.text.isEmpty {
                Button {
                    copyAnswer()
                } label: {
                    Label(copiedAnswer ? "已复制" : "复制", systemImage: copiedAnswer ? "checkmark" : "doc.on.doc")
                        .font(.caption)
                        .foregroundStyle(copiedAnswer ? ChatTheme.brandAccent : .secondary)
                        .contentTransition(.symbolEffect(.replace))
                }
                .buttonStyle(.plain)
            }
            if turn.status == .done, let turnId = turn.turnId, !turn.text.isEmpty {
                Button {
                    submitFeedback(turnId: turnId, value: 1, comment: nil)
                } label: {
                    Image(systemName: feedbackValue == 1 ? "hand.thumbsup.fill" : "hand.thumbsup")
                        .font(.caption)
                        .foregroundStyle(feedbackValue == 1 ? ChatTheme.brandAccent : .secondary)
                }
                .buttonStyle(.plain)
                .disabled(isSubmittingFeedback)
                .accessibilityLabel("有帮助")

                Button {
                    askingDislikeReason = true
                } label: {
                    Image(systemName: feedbackValue == -1 ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                        .font(.caption)
                        .foregroundStyle(feedbackValue == -1 ? .red : .secondary)
                }
                .buttonStyle(.plain)
                .disabled(isSubmittingFeedback)
                .accessibilityLabel("不够好")
            }
            if turn.status == .stopped {
                Label("已停止生成", systemImage: "stop.circle")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }
            Spacer()
        }
        .padding(.top, 2)
        .alert("说说哪里不够好（可选）", isPresented: $askingDislikeReason) {
            TextField("例如：没引用我上周的记录", text: $dislikeReason)
            Button("取消", role: .cancel) { dislikeReason = "" }
            Button("提交反馈") {
                if let turnId = turn.turnId {
                    let note = dislikeReason.trimmingCharacters(in: .whitespacesAndNewlines)
                    dislikeReason = ""
                    submitFeedback(turnId: turnId, value: -1, comment: note.isEmpty ? nil : note)
                }
            }
        }
    }

    private func submitFeedback(turnId: String, value: Int, comment: String?) {
        guard !isSubmittingFeedback else { return }
        isSubmittingFeedback = true
        Task {
            defer { isSubmittingFeedback = false }
            try? await AppEnvironment.shared.evolution.submitFeedback(
                targetType: "message",
                targetId: turnId,
                value: value,
                comment: comment
            )
            feedbackValue = value
        }
    }

    private func copyAnswer() {
        UIPasteboard.general.string = turn.text
        copyFeedbackCount += 1
        withAnimation(.snappy(duration: 0.2)) {
            copiedAnswer = true
        }
        Task {
            try? await Task.sleep(for: .seconds(1.6))
            withAnimation(.easeOut(duration: 0.2)) {
                copiedAnswer = false
            }
        }
    }

    private var errorBox: some View {
        VStack(alignment: .leading, spacing: 10) {
            let message: String =
                if let err = turn.error {
                    if let reqId = err.requestId, !reqId.isEmpty {
                        "\(err.message)（请求编号：\(reqId)）"
                    } else {
                        err.message
                    }
                } else {
                    "回答失败"
                }
            Label(message, systemImage: "exclamationmark.triangle.fill")
                .font(.subheadline)
                .foregroundStyle(.red)
            HStack(spacing: 10) {
                if canRetry {
                    Button {
                        onRetry(turn.userText)
                    } label: {
                        Label("重试", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
                if turn.error?.code == "MODEL_UNAVAILABLE" {
                    Button("新建对话") { onNewConversation() }
                        .buttonStyle(.borderedProminent)
                        .tint(ChatTheme.brandAccent)
                        .controlSize(.small)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.red.opacity(0.08), in: .rect(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color.red.opacity(0.22), lineWidth: 0.8)
        )
    }
}

/// 工具执行状态胶囊行。
struct ToolStatusRow: View {
    let tool: ToolStatus

    var body: some View {
        HStack(spacing: 7) {
            if let ok = tool.ok {
                Image(systemName: ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                    .font(.caption)
                    .foregroundStyle(ok ? ChatTheme.brandAccent : .red)
                    .contentTransition(.symbolEffect(.replace))
            } else {
                ProgressView()
                    .controlSize(.mini)
            }
            Text(tool.label)
                .font(.caption)
                .foregroundStyle(tool.ok == nil ? .primary : .secondary)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            tool.ok == nil ? ChatTheme.brandAccent.opacity(0.08) : Color(.secondarySystemBackground),
            in: .capsule
        )
    }
}

/// 联网搜索等操作涉及个人信息时的确认卡片（高亮标出敏感片段，支持允许 / 不允许）。
struct ApprovalCardView: View {
    let approval: ApprovalPrompt
    let isResolving: Bool
    let errorMessage: String?
    let onDecide: (Bool) -> Void

    @State private var feedbackCount = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: "shield.lefthalf.filled.badge.checkmark")
                    .font(.subheadline)
                    .foregroundStyle(.orange)
                    .padding(.top, 1)
                Text(approval.question)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
            }

            highlightedContent
                .font(.subheadline)
                .lineSpacing(3)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color(.systemBackground), in: .rect(cornerRadius: 10))
                .overlay(
                    RoundedRectangle(cornerRadius: 10)
                        .strokeBorder(Color.orange.opacity(0.2), lineWidth: 0.8)
                )

            if !approval.items.isEmpty {
                LibraryFlowLayout(spacing: 6, lineSpacing: 6) {
                    ForEach(Array(approval.items.enumerated()), id: \.offset) { _, item in
                        Text("\(item.kind)：\(item.text)")
                            .font(.caption)
                            .foregroundStyle(.orange)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(Color.orange.opacity(0.12), in: .capsule)
                    }
                }
            }

            if !approval.note.isEmpty {
                Text(approval.note)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            if approval.outcome == .pending {
                HStack(spacing: 10) {
                    Button {
                        feedbackCount += 1
                        onDecide(false)
                    } label: {
                        Text("不允许")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .disabled(isResolving)

                    Button {
                        feedbackCount += 1
                        onDecide(true)
                    } label: {
                        HStack(spacing: 6) {
                            Text("允许")
                            if isResolving {
                                ProgressView()
                                    .controlSize(.mini)
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.orange)
                    .disabled(isResolving)
                }

                if let errorMessage {
                    Text(errorMessage)
                        .font(.caption)
                        .foregroundStyle(.red)
                } else {
                    Text("超过 \(approval.timeoutMinutes) 分钟不回应将按不允许处理")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else if let resultText = approval.outcome.resultText {
                HStack(spacing: 6) {
                    Image(
                        systemName: approval.outcome == .allowed
                            ? "checkmark.circle.fill" : "slash.circle.fill"
                    )
                    .foregroundStyle(approval.outcome == .allowed ? ChatTheme.brandAccent : .secondary)
                    Text(resultText)
                        .foregroundStyle(.secondary)
                }
                .font(.caption)
                .transition(.opacity)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.08), in: .rect(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(Color.orange.opacity(0.32), lineWidth: 1)
        )
        .animation(.snappy(duration: 0.22), value: approval.outcome)
        .sensoryFeedback(.selection, trigger: feedbackCount)
    }

    private var highlightedContent: Text {
        let segments = ChatTextParsing.highlightSensitive(content: approval.content, items: approval.items)
        var combined = AttributedString()
        for segment in segments {
            var attr = AttributedString(segment.text)
            if segment.kind != nil {
                attr.foregroundColor = .orange
                attr.backgroundColor = Color.orange.opacity(0.18)
                attr.inlinePresentationIntent = .stronglyEmphasized
            }
            combined.append(attr)
        }
        return Text(combined)
    }
}

/// 原生 Markdown 渲染（标题、表格、分隔线、代码块、多级列表、多行引用、段落与可点击内联引用 `[#id]`）。
struct MarkdownAnswerView: View {
    let text: String
    let knownCitationIds: Set<String>
    let onOpenRecord: (String) -> Void

    @Environment(\.openURL) private var systemOpenURL

    var body: some View {
        let blocks = ChatTextParsing.parseMarkdownBlocks(text)
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                renderBlock(block)
            }
        }
        .tint(ChatTheme.brandAccent)
        .textSelection(.enabled)
        .environment(
            \.openURL,
            OpenURLAction { url in
                if let recordId = ChatTextParsing.recordId(from: url) {
                    onOpenRecord(recordId)
                    return .handled
                }
                systemOpenURL(url)
                return .handled
            }
        )
    }

    @ViewBuilder
    private func renderBlock(_ block: MarkdownBlock) -> some View {
        switch block {
        case .heading(let level, let content):
            inlineText(content)
                .font(headingFont(for: level))
                .padding(.top, level <= 2 ? 6 : 3)
        case .codeBlock(let language, let code):
            CodeBlockView(language: language, code: code)
        case .table(let headers, let rows):
            MarkdownTableView(headers: headers, rows: rows, renderCell: { inlineText($0) })
        case .divider:
            Divider()
                .padding(.vertical, 4)
        case .bullet(let level, let content):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(bulletMarker(for: level))
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(ChatTheme.brandAccent.opacity(0.85))
                inlineText(content)
                    .lineSpacing(4.5)
            }
            .padding(.leading, CGFloat(level) * 16)
        case .numbered(let level, let prefix, let content):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(prefix)
                    .font(.subheadline.monospacedDigit().weight(.medium))
                    .foregroundStyle(.secondary)
                inlineText(content)
                    .lineSpacing(4.5)
            }
            .padding(.leading, CGFloat(level) * 16)
        case .quote(let content):
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(ChatTheme.brandAccent.opacity(0.5))
                    .frame(width: 3)
                inlineText(content)
                    .font(.subheadline)
                    .lineSpacing(4)
                    .foregroundStyle(.secondary)
            }
            .padding(.vertical, 8)
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemBackground).opacity(0.7), in: .rect(cornerRadius: 10))
            .fixedSize(horizontal: false, vertical: true)
        case .paragraph(let content):
            inlineText(content)
                .lineSpacing(5)
        }
    }

    private func headingFont(for level: Int) -> Font {
        switch level {
        case 1: .title3.bold()
        case 2: .headline.weight(.semibold)
        default: .subheadline.weight(.semibold)
        }
    }

    private func bulletMarker(for level: Int) -> String {
        switch level {
        case 0: "•"
        case 1: "◦"
        default: "▪"
        }
    }

    private func inlineText(_ raw: String) -> Text {
        let withCitations = ChatTextParsing.inlineMarkdownWithCitationLinks(raw, knownIds: knownCitationIds)
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        guard var attributed = try? AttributedString(markdown: withCitations, options: options) else {
            return Text(raw)
        }
        // 给内联记录引用加上微底色和加粗，方便一眼识别可点出处
        for run in attributed.runs {
            if let link = run.link, ChatTextParsing.recordId(from: link) != nil {
                attributed[run.range].foregroundColor = ChatTheme.brandAccent
                attributed[run.range].backgroundColor = ChatTheme.brandAccent.opacity(0.12)
                attributed[run.range].inlinePresentationIntent = .stronglyEmphasized
            }
        }
        return Text(attributed)
    }
}

/// 原生 Markdown 表格卡片（支持横向滑动、表头高亮与细分隔线）。
private struct MarkdownTableView: View {
    let headers: [String]
    let rows: [[String]]
    let renderCell: (String) -> Text

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                GridRow {
                    ForEach(Array(headers.enumerated()), id: \.offset) { _, header in
                        renderCell(header)
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.primary)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .frame(minWidth: 72, alignment: .leading)
                    }
                }
                .background(Color(.tertiarySystemFill))

                ForEach(Array(rows.enumerated()), id: \.offset) { rowIndex, row in
                    Divider()
                        .gridCellUnsizedAxes(.horizontal)
                    GridRow {
                        ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                            renderCell(cell)
                                .font(.footnote)
                                .lineSpacing(2)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 8)
                                .frame(minWidth: 72, alignment: .leading)
                        }
                    }
                    .background(
                        rowIndex.isMultiple(of: 2) ? Color.clear : Color(.secondarySystemBackground).opacity(0.45))
                }
            }
        }
        .background(Color(.secondarySystemBackground).opacity(0.55), in: .rect(cornerRadius: 10))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .strokeBorder(Color(.separator).opacity(0.45), lineWidth: 0.7)
        )
        .clipShape(.rect(cornerRadius: 10))
    }
}

/// 代码块卡片（带横向滚动和复制动效）。
private struct CodeBlockView: View {
    let language: String?
    let code: String
    @State private var copied = false
    @State private var copyCount = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language?.lowercased() ?? "code")
                    .font(.caption2.monospaced().weight(.medium))
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                    copyCount += 1
                    withAnimation(.snappy(duration: 0.2)) {
                        copied = true
                    }
                    Task {
                        try? await Task.sleep(for: .seconds(1.5))
                        withAnimation(.easeOut(duration: 0.2)) {
                            copied = false
                        }
                    }
                } label: {
                    Label(copied ? "已复制" : "复制", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.caption)
                        .foregroundStyle(copied ? ChatTheme.brandAccent : .secondary)
                        .contentTransition(.symbolEffect(.replace))
                }
                .buttonStyle(.borderless)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(Color(.tertiarySystemFill))

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.footnote.monospaced())
                    .lineSpacing(3)
                    .padding(12)
            }
        }
        .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color(.separator).opacity(0.4), lineWidth: 0.6)
        )
        .clipShape(.rect(cornerRadius: 12))
        .sensoryFeedback(.success, trigger: copyCount)
    }
}

/// 引用记录区域：单条全宽卡片，多条精致横向滑动卡片栏，避免把长对话撑得过长。
struct CitationsShelfView: View {
    let citations: [CitationItem]
    let onOpenRecord: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("引用了 \(citations.count) 条记录", systemImage: "doc.text.magnifyingglass")
                .font(.caption.weight(.medium))
                .foregroundStyle(.secondary)

            if citations.count == 1, let single = citations.first {
                CitationCardView(citation: single) {
                    onOpenRecord(single.recordId)
                }
            } else {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                        ForEach(citations) { citation in
                            CitationCardView(citation: citation) {
                                onOpenRecord(citation.recordId)
                            }
                            .frame(width: 248)
                        }
                    }
                    .scrollTargetLayout()
                    .padding(.vertical, 1)
                }
                .scrollTargetBehavior(.viewAligned)
            }
        }
    }
}

/// 引用记录卡片（点击跳到记录详情）。
struct CitationCardView: View {
    let citation: CitationItem
    let onTap: () -> Void
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        Button(action: onTap) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text("#\(citation.recordId)")
                        .font(.caption2.monospacedDigit().weight(.semibold))
                        .foregroundStyle(ChatTheme.brandAccent)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(ChatTheme.brandAccent.opacity(0.12), in: .capsule)
                    Text(citation.title)
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Image(systemName: "chevron.right")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(.tertiary)
                }

                if !citation.snippet.isEmpty {
                    Text(citation.snippet)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                }

                HStack(spacing: 4) {
                    Image(systemName: citation.kind.symbolName)
                        .font(.caption2)
                    Text("\(citation.kind.label) · \(DisplayDate.shortDateTime(citation.createdAt, in: timeZone))")
                        .font(.caption2)
                }
                .foregroundStyle(.tertiary)
            }
            .padding(11)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Color(.separator).opacity(0.35), lineWidth: 0.6)
            )
        }
        .buttonStyle(ChatPressableCardStyle())
    }
}

/// 对话中创建或修改的提醒卡片（点击跳到提醒详情）。
struct ChatReminderCardView: View {
    let reminder: ChatReminderItem
    let onTap: () -> Void
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        Button(action: onTap) {
            HStack(spacing: 12) {
                ZStack {
                    Circle()
                        .fill(ChatTheme.brandAccent.opacity(0.14))
                        .frame(width: 34, height: 34)
                    Image(systemName: reminder.rrule == nil ? "bell.badge.fill" : "repeat")
                        .font(.subheadline)
                        .foregroundStyle(ChatTheme.brandAccent)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(reminder.title)
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    if let nextFireAt = reminder.nextFireAt {
                        Text("已设提醒 · \(DisplayDate.shortDateTime(nextFireAt, in: timeZone))")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else {
                        Text("已更新提醒")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 8)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.tertiary)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(ChatTheme.brandAccent.opacity(0.25), lineWidth: 0.8)
            )
        }
        .buttonStyle(ChatPressableCardStyle())
    }
}
