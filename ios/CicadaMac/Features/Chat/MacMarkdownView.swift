import AppKit
import CicadaDomain
import SwiftUI

/// macOS 原生 Markdown 渲染器（复用 `ChatTextParsing.parseMarkdownBlocks`，支持可选中复制、代码块一键复制、表格与可点击引用）。
struct MacMarkdownView: View {
    let markdown: String
    var knownCitationIds: Set<String> = []
    var onTapCitation: ((String) -> Void)?

    var body: some View {
        let blocks = ChatTextParsing.parseMarkdownBlocks(markdown)
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                renderBlock(block)
            }
        }
        .textSelection(.enabled)
        .environment(
            \.openURL,
            OpenURLAction { url in
                if let recordId = ChatTextParsing.recordId(from: url) {
                    onTapCitation?(recordId)
                    return .handled
                }
                return .systemAction
            }
        )
    }

    @ViewBuilder
    private func renderBlock(_ block: MarkdownBlock) -> some View {
        switch block {
        case .heading(let level, let text):
            inlineText(text)
                .font(headingFont(level))
                .padding(.top, level <= 2 ? 6 : 2)

        case .codeBlock(let language, let code):
            MacCodeBlockCard(language: language, code: code)

        case .table(let headers, let rows):
            ScrollView(.horizontal, showsIndicators: false) {
                VStack(alignment: .leading, spacing: 0) {
                    HStack(spacing: 0) {
                        ForEach(Array(headers.enumerated()), id: \.offset) { _, header in
                            inlineText(header)
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .frame(minWidth: 100, alignment: .leading)
                        }
                    }
                    .background(Color.primary.opacity(0.06))
                    Divider()
                    ForEach(Array(rows.enumerated()), id: \.offset) { rowIdx, row in
                        HStack(spacing: 0) {
                            ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                inlineText(cell)
                                    .font(.caption)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .frame(minWidth: 100, alignment: .leading)
                            }
                        }
                        if rowIdx < rows.count - 1 {
                            Divider()
                        }
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Color.primary.opacity(0.1), lineWidth: 1))
            }

        case .divider:
            Divider().padding(.vertical, 4)

        case .bullet(let level, let text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("•")
                    .foregroundStyle(MacTheme.accent)
                inlineText(text)
                    .font(.body)
                    .lineSpacing(4)
            }
            .padding(.leading, CGFloat(level) * 16)

        case .numbered(let level, let prefix, let text):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(prefix)
                    .font(.body.monospacedDigit())
                    .foregroundStyle(.secondary)
                inlineText(text)
                    .font(.body)
                    .lineSpacing(4)
            }
            .padding(.leading, CGFloat(level) * 16)

        case .quote(let text):
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(MacTheme.accent.opacity(0.6))
                    .frame(width: 3)
                inlineText(text)
                    .font(.body)
                    .foregroundStyle(.secondary)
                    .lineSpacing(4)
            }
            .padding(.vertical, 2)

        case .paragraph(let text):
            inlineText(text)
                .font(.body)
                .lineSpacing(4.5)
        }
    }

    private func inlineText(_ raw: String) -> Text {
        let linked = ChatTextParsing.inlineMarkdownWithCitationLinks(raw, knownIds: knownCitationIds)
        if let attributed = try? AttributedString(
            markdown: linked,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        ) {
            return Text(attributed)
        }
        return Text(raw)
    }

    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: .title2.weight(.bold)
        case 2: .title3.weight(.semibold)
        case 3: .headline
        default: .subheadline.weight(.semibold)
        }
    }
}

private struct MacCodeBlockCard: View {
    let language: String?
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language?.isEmpty == false ? (language ?? "code") : "code")
                    .font(.caption2.monospaced())
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(code, forType: .string)
                    copied = true
                    Task {
                        try? await Task.sleep(for: .seconds(1.5))
                        copied = false
                    }
                } label: {
                    Label(copied ? "已复制" : "复制", systemImage: copied ? "checkmark" : "doc.on.doc")
                        .font(.caption2)
                }
                .buttonStyle(.borderless)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(Color.primary.opacity(0.05))

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.system(.callout, design: .monospaced))
                    .textSelection(.enabled)
                    .padding(10)
            }
        }
        .background(Color.primary.opacity(0.03), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Color.primary.opacity(0.08), lineWidth: 1))
    }
}
