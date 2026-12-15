import CicadaDomain
import SwiftUI

/// 库列表的一行：类型图标、标题、日期；搜索命中片段（高亮）或摘要；状态；标签（点了按标签筛选）。
struct LibraryRecordRow: View {
    let item: RecordItem
    let onTag: (String) -> Void

    @Environment(\.timeZone) private var timeZone

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Image(systemName: item.kind.symbolName)
                    .foregroundStyle(.secondary)
                    .frame(width: 20)
                    .accessibilityLabel(item.kind.label)
                Text(item.displayTitle)
                    .font(.headline)
                    .lineLimit(1)
                Spacer(minLength: 8)
                Text(DisplayDate.date(item.capturedAt, in: timeZone))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let match = item.match {
                Text(LibraryHighlight.attributed(match))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            } else if let summary = item.summary, !summary.isEmpty {
                Text(summary)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            if let status = item.listStatusText {
                Text(status)
                    .font(.caption)
                    .foregroundStyle(item.status == .failed ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
            }
            if !item.tags.isEmpty {
                LibraryFlowLayout(spacing: 4, lineSpacing: 2) {
                    ForEach(item.tags, id: \.self) { tag in
                        // 无边框按钮在列表行里单独响应点击，不会推到详情。
                        Button("#\(tag)") { onTag(tag) }
                            .buttonStyle(.borderless)
                            .font(.caption)
                            .accessibilityLabel("按标签 \(tag) 筛选")
                    }
                }
            }
        }
        .padding(.vertical, 2)
    }
}
