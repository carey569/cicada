import CicadaDomain
import SwiftUI

/// 列表上方的筛选条：类型（全部、文字、语音、链接、图片、文件）、时间（不限、7 天、30 天、自定义）、标签。
struct LibraryFilterBar: View {
    let model: LibraryListModel

    @State private var customDraft: LibraryDateDraft?
    @State private var filterHapticCount = 0
    @Environment(\.timeZone) private var timeZone

    var body: some View {
        VStack(spacing: 0) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    kindChip(nil, title: "全部")
                    ForEach(RecordKind.libraryFilterOrder, id: \.self) { kind in
                        kindChip(kind, title: kind.label)
                    }
                    Divider()
                        .frame(height: 20)
                    dateMenu
                    if let tag = model.filters.tag {
                        Button {
                            filterHapticCount += 1
                            model.setTag(nil)
                        } label: {
                            HStack(spacing: 4) {
                                Text("#\(tag)")
                                Image(systemName: "xmark")
                                    .font(.caption2.bold())
                            }
                        }
                        .buttonStyle(LibraryChipStyle(isSelected: true))
                        .accessibilityLabel("标签：\(tag)")
                        .accessibilityHint("去掉标签筛选")
                    }
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
            }
            Divider()
                .opacity(0.6)
        }
        .background(.bar)
        .animation(.snappy(duration: 0.2), value: model.filters.kind)
        .animation(.snappy(duration: 0.2), value: model.filters.tag)
        .sensoryFeedback(.selection, trigger: filterHapticCount)
        .sheet(item: $customDraft) { draft in
            LibraryDateRangeSheet(draft: draft) { model.setDateRange($0) }
        }
    }

    private func kindChip(_ kind: RecordKind?, title: String) -> some View {
        let isSelected = model.filters.kind == kind
        return Button(title) {
            filterHapticCount += 1
            model.setKind(kind)
        }
        .buttonStyle(LibraryChipStyle(isSelected: isSelected))
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }

    private var dateMenu: some View {
        let range = model.filters.dateRange
        return Menu {
            presetButton(.all)
            presetButton(.last7Days)
            presetButton(.last30Days)
            Button {
                customDraft = LibraryDateDraft(range: range, timeZone: timeZone)
            } label: {
                if case .custom = range {
                    Label("自定义…", systemImage: "checkmark")
                } else {
                    Text("自定义…")
                }
            }
        } label: {
            HStack(spacing: 4) {
                Text(range.isAll ? "时间" : range.title(in: timeZone))
                Image(systemName: "chevron.down")
                    .font(.caption2.bold())
            }
            .libraryChip(isSelected: !range.isAll)
        }
        .accessibilityLabel("时间：\(range.title(in: timeZone))")
    }

    private func presetButton(_ preset: RecordDateRange) -> some View {
        Button {
            model.setDateRange(preset)
        } label: {
            if model.filters.dateRange == preset {
                Label(preset.title(in: timeZone), systemImage: "checkmark")
            } else {
                Text(preset.title(in: timeZone))
            }
        }
    }
}

/// 自定义时间范围的草稿（`sheet(item:)` 用）。
struct LibraryDateDraft: Identifiable {
    let id = UUID()
    var start: Date
    var end: Date

    /// 现在是自定义时沿用；否则用最近 7 天（和网页版一致）。
    init(range: RecordDateRange, timeZone: TimeZone) {
        let initial: RecordDateRange
        if case .custom = range {
            initial = range
        } else {
            initial = .defaultCustom(in: timeZone)
        }
        if case .custom(let start, let end) = initial {
            self.start = start
            self.end = end
        } else {
            start = Date()
            end = Date()
        }
    }
}

/// 选自定义时间范围：开始、结束两个日期（按用户时区）。
struct LibraryDateRangeSheet: View {
    let onApply: (RecordDateRange) -> Void

    @State private var start: Date
    @State private var end: Date
    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var timeZone

    init(draft: LibraryDateDraft, onApply: @escaping (RecordDateRange) -> Void) {
        self.onApply = onApply
        _start = State(initialValue: draft.start)
        _end = State(initialValue: draft.end)
    }

    var body: some View {
        NavigationStack {
            Form {
                DatePicker("开始", selection: $start, in: ...Date.now, displayedComponents: .date)
                DatePicker("结束", selection: $end, in: ...Date.now, displayedComponents: .date)
            }
            .environment(\.calendar, DisplayDate.calendar(in: timeZone))
            .navigationTitle("自定义时间")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("确定") {
                        onApply(.custom(start: start, end: end))
                        dismiss()
                    }
                }
            }
        }
        .presentationDetents([.medium])
    }
}
