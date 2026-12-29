import CicadaDomain
import SwiftUI

extension View {
    /// 底部的短提示（「已改名」「提醒已创建」之类），2 秒后自己消失；关掉后把 `message` 置回 nil。
    func libraryToast(_ message: Binding<String?>) -> some View {
        overlay(alignment: .bottom) {
            if let text = message.wrappedValue {
                Text(text)
                    .font(.subheadline.weight(.medium))
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .glassEffect(.regular, in: .capsule)
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                    .onTapGesture { message.wrappedValue = nil }
                    .task(id: text) {
                        AccessibilityNotification.Announcement(text).post()
                        do {
                            try await Task.sleep(for: .seconds(2))
                        } catch {
                            // 换了新提示（或页面切走）：由新的提示接手，不清掉。
                            return
                        }
                        message.wrappedValue = nil
                    }
            }
        }
        .animation(.default, value: message.wrappedValue)
    }
}

/// 筛选条上的小按钮：选中时实心。
struct LibraryChipStyle: ButtonStyle {
    let isSelected: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .libraryChip(isSelected: isSelected)
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

extension View {
    /// 筛选条上小按钮的样子（液态玻璃胶囊：选中时翡翠绿着色玻璃，未选中为通透可交互玻璃）。
    func libraryChip(isSelected: Bool) -> some View {
        font(.subheadline.weight(isSelected ? .semibold : .regular))
            .lineLimit(1)
            .padding(.horizontal, 13)
            .padding(.vertical, 7)
            .foregroundStyle(isSelected ? AnyShapeStyle(.white) : AnyShapeStyle(.primary))
            .glassEffect(
                isSelected ? .regular.tint(AppTheme.accent).interactive() : .regular.interactive(),
                in: .capsule
            )
            .contentShape(.capsule)
    }
}

/// 从左到右排、排满换行的布局（标签）。
struct LibraryFlowLayout: Layout {
    var spacing: CGFloat = 6
    var lineSpacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = arrange(subviews: subviews, maxWidth: proposal.width ?? .infinity)
        let width = rows.map(\.width).max() ?? 0
        let height = rows.map(\.height).reduce(0, +) + lineSpacing * CGFloat(max(rows.count - 1, 0))
        return CGSize(width: width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in arrange(subviews: subviews, maxWidth: bounds.width) {
            var x = bounds.minX
            for (index, size) in zip(row.indices, row.sizes) {
                subviews[index].place(
                    at: CGPoint(x: x, y: y + (row.height - size.height) / 2),
                    proposal: ProposedViewSize(size)
                )
                x += size.width + spacing
            }
            y += row.height + lineSpacing
        }
    }

    private struct Row {
        var indices: [Int] = []
        var sizes: [CGSize] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    private func arrange(subviews: Subviews, maxWidth: CGFloat) -> [Row] {
        var rows: [Row] = []
        var current = Row()
        for index in subviews.indices {
            var size = subviews[index].sizeThatFits(.unspecified)
            size.width = min(size.width, maxWidth)
            let needed = current.indices.isEmpty ? size.width : current.width + spacing + size.width
            if !current.indices.isEmpty, needed > maxWidth {
                rows.append(current)
                current = Row()
            }
            current.width = current.indices.isEmpty ? size.width : current.width + spacing + size.width
            current.height = max(current.height, size.height)
            current.indices.append(index)
            current.sizes.append(size)
        }
        if !current.indices.isEmpty {
            rows.append(current)
        }
        return rows
    }
}

/// 搜索片段：命中的词加底色。
enum LibraryHighlight {
    /// 片段 → 带高亮的文字。
    static func attributed(_ match: SearchMatch) -> AttributedString {
        var result = AttributedString()
        for segment in match.segments {
            var part = AttributedString(segment.text)
            if segment.isHighlighted {
                part.foregroundColor = .primary
                part.backgroundColor = .yellow.opacity(0.35)
            }
            result += part
        }
        return result
    }
}

/// 改一段文字的弹出页（记录标题、标签、相册标题）。
struct LibraryTextEditSheet: View {
    /// 页面标题，如「改标题」。
    let title: String
    /// 输入框的占位文字。
    let prompt: String
    /// 最多几个字（码点）；nil 不限。
    let limit: Int?
    /// 输入框下面的说明。
    let footer: String?
    /// 保存前检查，返回要提示的问题；没问题返回 nil。
    let validate: (String) -> String?
    /// 保存。
    let onSave: (String) -> Void

    @State private var text: String
    @State private var problem: String?
    @FocusState private var isFocused: Bool
    @Environment(\.dismiss) private var dismiss

    init(
        title: String,
        prompt: String,
        initialText: String,
        limit: Int? = nil,
        footer: String? = nil,
        validate: @escaping (String) -> String? = { _ in nil },
        onSave: @escaping (String) -> Void
    ) {
        self.title = title
        self.prompt = prompt
        self.limit = limit
        self.footer = footer
        self.validate = validate
        self.onSave = onSave
        _text = State(initialValue: initialText)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField(prompt, text: $text, axis: .vertical)
                        .lineLimit(1...6)
                        .focused($isFocused)
                        .submitLabel(.done)
                } footer: {
                    VStack(alignment: .leading, spacing: 4) {
                        if let problem {
                            Text(problem).foregroundStyle(.red)
                        }
                        if let footer {
                            Text(footer)
                        }
                        if let limit {
                            Text("\(TextLimit.count(text))/\(limit)").monospacedDigit()
                        }
                    }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") { save() }
                }
            }
            .onChange(of: text) { _, newValue in
                problem = nil
                // 一行的输入：回车就是保存。
                if newValue.contains(where: \.isNewline) {
                    text = newValue.filter { !$0.isNewline }
                    save()
                    return
                }
                if let limit, TextLimit.count(newValue) > limit {
                    text = TextLimit.clamp(newValue, to: limit)
                }
            }
            .onAppear { isFocused = true }
        }
        .presentationDetents([.medium, .large])
    }

    private func save() {
        if let message = validate(text) {
            problem = message
            return
        }
        onSave(text)
        dismiss()
    }
}
