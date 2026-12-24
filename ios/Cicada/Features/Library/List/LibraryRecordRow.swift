import CicadaDomain
import SwiftUI

/// 库列表的一行：左侧缩略图或类型图标徽章，右侧标题、日期、命中片段/摘要、状态与标签胶囊。
struct LibraryRecordRow: View {
    let item: RecordItem
    let onTag: (String) -> Void

    @Environment(\.timeZone) private var timeZone

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            leadingVisual
            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(item.displayTitle)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 6)
                    Text(DisplayDate.date(item.capturedAt, in: timeZone))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
                if let match = item.match {
                    Text(LibraryHighlight.attributed(match))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                } else if let summary = item.summary, !summary.isEmpty {
                    Text(summary)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
                if let status = item.listStatusText {
                    Text(status)
                        .font(.caption)
                        .foregroundStyle(item.status == .failed ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
                }
                if !item.tags.isEmpty {
                    LibraryFlowLayout(spacing: 6, lineSpacing: 4) {
                        ForEach(item.tags, id: \.self) { tag in
                            // 无边框按钮在列表行里单独响应点击，不会推到详情。
                            Button {
                                onTag(tag)
                            } label: {
                                Text("#\(tag)")
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(AppTheme.accent)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(AppTheme.accent.opacity(0.1), in: .capsule)
                            }
                            .buttonStyle(.borderless)
                            .accessibilityLabel("按标签 \(tag) 筛选")
                        }
                    }
                    .padding(.top, 1)
                }
            }
        }
        .padding(.vertical, 4)
    }

    @ViewBuilder
    private var leadingVisual: some View {
        if item.kind == .image, let thumbnail = item.file?.thumbnailPath {
            RemoteImage(thumbnail)
                .frame(width: 48, height: 48)
                .clipShape(.rect(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(Color(.separator).opacity(0.3), lineWidth: 0.5)
                )
        } else {
            AppIconBadge(
                systemName: item.kind.symbolName,
                color: item.status == .failed ? .red : AppTheme.color(for: item.kind),
                size: 36,
                cornerRadius: 9
            )
            .accessibilityLabel(item.kind.label)
        }
    }
}
