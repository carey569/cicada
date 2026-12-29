import AppKit
import CicadaDomain
import SwiftUI

/// macOS 原生 Markdown 渲染器（复用 `ChatTextParsing.parseMarkdownBlocks`，支持可选中复制、代码块一键复制、表格与可点击引用）。
struct MacMarkdownView: View {
    let markdown: String
    var knownCitationIds: Set<String> = []
    var onTapCitation: ((String) -> Void)?
    /// OCR 转写里用 ` | ` 分隔单元格的文本不是标准 Markdown，记录正文按需开启表格识别。
    var infersOCRTables = false

    var body: some View {
        let blocks = ChatTextParsing.parseMarkdownBlocks(
            markdown,
            options: MarkdownParseOptions(infersOCRTables: infersOCRTables)
        )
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
            MacMarkdownTable(headers: headers, rows: rows, renderCell: inlineText)

        case .divider:
            Divider().padding(.vertical, 4)

        case .bullet(let level, let text):
            if let task = taskMarker(text) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Image(systemName: task.checked ? "checkmark.square.fill" : "square")
                        .font(.subheadline)
                        .foregroundStyle(task.checked ? MacTheme.accent : .secondary)
                    inlineText(task.text)
                        .font(.body)
                        .lineSpacing(4)
                }
                .padding(.leading, CGFloat(level) * 16)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(bulletSymbol(level))
                        .foregroundStyle(MacTheme.accent)
                    inlineText(text)
                        .font(.body)
                        .lineSpacing(4)
                }
                .padding(.leading, CGFloat(level) * 16)
            }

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
        if var attributed = try? AttributedString(
            markdown: linked,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        ) {
            // 给可点击的记录引用加微底色和加粗，和聊天、iOS 端保持一致。
            for run in attributed.runs {
                if let link = run.link, ChatTextParsing.recordId(from: link) != nil {
                    attributed[run.range].foregroundColor = MacTheme.accent
                    attributed[run.range].backgroundColor = MacTheme.accent.opacity(0.14)
                    attributed[run.range].inlinePresentationIntent = .stronglyEmphasized
                }
            }
            return Text(attributed)
        }
        return Text(raw)
    }

    private func taskMarker(_ text: String) -> (checked: Bool, text: String)? {
        guard text.hasPrefix("[ ] ") || text.hasPrefix("[x] ") || text.hasPrefix("[X] ") else {
            return nil
        }
        return (text.hasPrefix("[ ] ") == false, String(text.dropFirst(4)))
    }

    private func bulletSymbol(_ level: Int) -> String {
        switch level {
        case 0: "•"
        case 1: "◦"
        default: "▪"
        }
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

/// 原生 Markdown 表格（支持横向滚动、表头底色、隔行底色、细分隔线和不等列数的 OCR 表格）。
private struct MacMarkdownTable: View {
    let headers: [String]
    let rows: [[String]]
    let renderCell: (String) -> Text

    private var columns: Int {
        max(headers.count, rows.map(\.count).max() ?? 0)
    }

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                GridRow {
                    ForEach(0..<columns, id: \.self) { column in
                        cell(headers, column)
                            .font(.caption.weight(.semibold))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .frame(minWidth: 100, alignment: .leading)
                    }
                }
                .background(Color.primary.opacity(0.06))

                ForEach(Array(rows.enumerated()), id: \.offset) { rowIndex, row in
                    Divider().gridCellUnsizedAxes(.horizontal)
                    GridRow {
                        ForEach(0..<columns, id: \.self) { column in
                            cell(row, column)
                                .font(.callout)
                                .lineSpacing(3)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 8)
                                .frame(minWidth: 100, alignment: .leading)
                        }
                    }
                    .background(
                        rowIndex.isMultiple(of: 2) ? Color.clear : Color.primary.opacity(0.03)
                    )
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(Color.primary.opacity(0.1), lineWidth: 1)
            )
        }
    }

    private func cell(_ row: [String], _ column: Int) -> Text {
        renderCell(column < row.count ? row[column] : "")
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
