import CicadaDomain
import SwiftUI
import UIKit

/// 回答正文与相关卡片组件（Markdown + 可点击引用、工具状态、隐私确认卡片、引用卡片、提醒卡片）。

/// 用户说的话（右侧气泡）。
struct UserMessageBubble: View {
    let text: String

    var body: some View {
        HStack {
            Spacer(minLength: 48)
            Text(text)
                .font(.body)
                .foregroundStyle(.white)
                .textSelection(.enabled)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(.tint, in: .rect(cornerRadius: 16))
        }
    }
}

/// 助手的一整轮回答区域。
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

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !turn.tools.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(turn.tools) { tool in
                        ToolStatusRow(tool: tool)
                    }
                }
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
                }
                .id(conversationId)
            }

            if turn.status == .streaming, turn.text.isEmpty, turn.isThinking || turn.tools.isEmpty {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text("思考中…")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }

            if turn.status == .running, turn.text.isEmpty {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text("回答生成中…")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }

            if !turn.text.isEmpty {
                MarkdownAnswerView(
                    text: turn.text,
                    knownCitationIds: Set(turn.citations.map(\.recordId)),
                    onOpenRecord: onOpenRecord
                )
            }

            if !turn.citations.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(turn.citations) { citation in
                        CitationCardView(citation: citation) {
                            onOpenRecord(citation.recordId)
                        }
                    }
                }
            }

            if !turn.reminders.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(turn.reminders) { reminder in
                        ChatReminderCardView(reminder: reminder) {
                            onOpenReminder(reminder.reminderId)
                        }
                    }
                }
            }

            if turn.status == .stopped {
                Text("已停止")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }

            if turn.status == .error {
                errorBox
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var errorBox: some View {
        VStack(alignment: .leading, spacing: 8) {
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
            Label(message, systemImage: "exclamationmark.triangle")
                .font(.subheadline)
                .foregroundStyle(.red)
            HStack(spacing: 10) {
                if canRetry {
                    Button("重试") { onRetry(turn.userText) }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                }
                if turn.error?.code == "MODEL_UNAVAILABLE" {
                    Button("新建对话") { onNewConversation() }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.red.opacity(0.08), in: .rect(cornerRadius: 12))
    }
}

/// 工具执行状态行。
struct ToolStatusRow: View {
    let tool: ToolStatus

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "wrench.and.screwdriver")
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(tool.label)
                .font(.subheadline)
                .foregroundStyle(.secondary)
            if let ok = tool.ok {
                Image(systemName: ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                    .font(.caption)
                    .foregroundStyle(ok ? .green : .red)
            } else {
                ProgressView()
                    .controlSize(.mini)
            }
        }
    }
}

/// 联网搜索等操作涉及个人信息时的确认卡片（和网页版 `ApprovalCard` 一致）。
struct ApprovalCardView: View {
    let approval: ApprovalPrompt
    let isResolving: Bool
    let errorMessage: String?
    let onDecide: (Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(approval.question, systemImage: "magnifyingglass")
                .font(.subheadline.weight(.medium))
                .foregroundStyle(.orange)

            highlightedContent
                .font(.subheadline)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color(.systemBackground), in: .rect(cornerRadius: 8))

            if !approval.items.isEmpty {
                LibraryFlowLayout(spacing: 8, lineSpacing: 4) {
                    ForEach(Array(approval.items.enumerated()), id: \.offset) { _, item in
                        Text("\(item.kind)：\(item.text)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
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
                    Button("不允许") { onDecide(false) }
                        .buttonStyle(.bordered)
                        .disabled(isResolving)
                    Button("允许") { onDecide(true) }
                        .buttonStyle(.borderedProminent)
                        .disabled(isResolving)
                    if isResolving {
                        ProgressView()
                            .controlSize(.small)
                    }
                }
                if let errorMessage {
                    Text(errorMessage)
                        .font(.caption)
                        .foregroundStyle(.red)
                } else {
                    Text("超过 \(approval.timeoutMinutes) 分钟不回应按不允许处理")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else if let resultText = approval.outcome.resultText {
                Text(resultText)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.orange.opacity(0.08), in: .rect(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color.orange.opacity(0.35), lineWidth: 1)
        )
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

/// 原生 Markdown 渲染，支持把已知的 `[#id]` 引用渲染成可点击链接跳到记录详情。
struct MarkdownAnswerView: View {
    let text: String
    let knownCitationIds: Set<String>
    let onOpenRecord: (String) -> Void

    @Environment(\.openURL) private var systemOpenURL

    var body: some View {
        let blocks = ChatTextParsing.parseMarkdownBlocks(text)
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                renderBlock(block)
            }
        }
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
                .font(level <= 2 ? .headline : .subheadline.weight(.semibold))
                .padding(.top, 2)
        case .codeBlock(let language, let code):
            CodeBlockView(language: language, code: code)
        case .bullet(let content):
            HStack(alignment: .top, spacing: 6) {
                Text("•")
                    .foregroundStyle(.secondary)
                inlineText(content)
            }
        case .numbered(let prefix, let content):
            HStack(alignment: .top, spacing: 6) {
                Text(prefix)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                inlineText(content)
            }
        case .quote(let content):
            HStack(spacing: 8) {
                Rectangle()
                    .fill(.secondary.opacity(0.4))
                    .frame(width: 3)
                inlineText(content)
                    .foregroundStyle(.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
        case .paragraph(let content):
            inlineText(content)
        }
    }

    private func inlineText(_ raw: String) -> Text {
        let withCitations = ChatTextParsing.inlineMarkdownWithCitationLinks(raw, knownIds: knownCitationIds)
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        if let attributed = try? AttributedString(markdown: withCitations, options: options) {
            return Text(attributed)
        }
        return Text(raw)
    }
}

/// 代码块卡片（带横向滚动和复制按钮）。
private struct CodeBlockView: View {
    let language: String?
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language ?? "代码")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                    copied = true
                    Task {
                        try? await Task.sleep(for: .seconds(1.5))
                        copied = false
                    }
                } label: {
                    Label(copied ? "已复制" : "复制", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.caption)
                }
                .buttonStyle(.borderless)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(Color(.tertiarySystemFill))

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.footnote.monospaced())
                    .padding(10)
            }
        }
        .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 10))
        .clipShape(.rect(cornerRadius: 10))
    }
}

/// 引用记录卡片（点击跳到记录详情）。
struct CitationCardView: View {
    let citation: CitationItem
    let onTap: () -> Void
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        Button(action: onTap) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text("#\(citation.recordId)")
                        .font(.caption.monospacedDigit().weight(.semibold))
                        .foregroundStyle(.tint)
                    Text(citation.title)
                        .font(.subheadline.weight(.medium))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text("\(citation.kind.label) · \(DisplayDate.shortDateTime(citation.createdAt, in: timeZone))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if !citation.snippet.isEmpty {
                    Text(citation.snippet)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                }
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 10))
        }
        .buttonStyle(.plain)
    }
}

/// 对话中创建或修改的提醒卡片（点击跳到提醒详情）。
struct ChatReminderCardView: View {
    let reminder: ChatReminderItem
    let onTap: () -> Void
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        Button(action: onTap) {
            HStack(spacing: 10) {
                Image(systemName: reminder.rrule == nil ? "bell.fill" : "repeat")
                    .foregroundStyle(.tint)
                VStack(alignment: .leading, spacing: 2) {
                    Text(reminder.title)
                        .font(.subheadline.weight(.medium))
                        .lineLimit(1)
                    if let nextFireAt = reminder.nextFireAt {
                        Text(DisplayDate.shortDateTime(nextFireAt, in: timeZone))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 8)
                Image(systemName: "chevron.right")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 10))
        }
        .buttonStyle(.plain)
    }
}
