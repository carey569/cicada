import CicadaAdapters
import CicadaDomain
import SwiftUI

extension RecordKind {
    /// 列表里的图标。
    var symbolName: String {
        switch self {
        case .text: "text.alignleft"
        case .link: "link"
        case .audio: "waveform"
        case .image: "photo"
        case .file: "doc"
        }
    }
}

/// 时间线上的一条本机记录：待上传 / 上传中 37% / 上传失败：原因 [重试] [删除]。
struct PendingCaptureRow: View {
    let item: PendingCapture
    let progress: Double?
    let isQueuePaused: Bool
    let timeZone: TimeZone
    let onRetry: () -> Void
    let onRemove: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "icloud.and.arrow.up")
                .foregroundStyle(.secondary)
                .frame(width: 24)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(DisplayDate.time(item.capturedAt, in: timeZone))
                    Label(item.displayKind.label, systemImage: item.displayKind.symbolName)
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
                Text(item.displayTitle)
                    .lineLimit(1)
                Text(statusText)
                    .font(.footnote)
                    .foregroundStyle(item.status == .failed ? Color.red : Color.secondary)
                if item.status == .uploading, let progress {
                    ProgressView(value: progress)
                        .accessibilityLabel("上传进度")
                }
            }
            Spacer(minLength: 0)
            if item.status != .uploading, item.status == .failed || item.attempts > 0 {
                VStack(alignment: .trailing, spacing: 6) {
                    Button("重试", action: onRetry)
                    Button("删除", role: .destructive, action: onRemove)
                }
                .buttonStyle(.borderless)
                .font(.subheadline)
            }
        }
        .padding(.vertical, 2)
        .swipeActions(edge: .trailing) {
            Button("删除", systemImage: "trash", role: .destructive, action: onRemove)
        }
    }

    private var statusText: String {
        switch item.status {
        case .uploading:
            guard let progress else { return "上传中" }
            return "上传中 \(Int((progress * 100).rounded()))%"
        case .failed:
            guard let reason = CaptureMessages.reason(for: item.lastErrorCode) else { return "上传失败" }
            return "上传失败：\(reason)"
        case .pending:
            if item.isWaitingForLogin && isQueuePaused { return "待上传（登录后继续）" }
            return item.attempts > 0 ? "待上传（稍后自动重试）" : "待上传"
        case .done:
            return "已上传"
        }
    }
}

/// 时间线上的一条服务器记录：图标、时间、类型、标题、状态，以及识别出的提醒和提醒建议。
struct CaptureRecordRow: View {
    let record: RecordItem
    let timeline: CaptureTimelineModel
    let timeZone: TimeZone

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            NavigationLink(value: RecordRoute(recordId: record.id)) {
                HStack(alignment: .top, spacing: 12) {
                    leading
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(DisplayDate.time(record.capturedAt, in: timeZone))
                            Text(record.kind.label)
                        }
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        Text(record.displayTitle)
                            .lineLimit(2)
                        if record.isProcessing {
                            Text("处理中…")
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                        if record.status == .failed {
                            Text(CaptureMessages.failureText(record.failure))
                                .font(.footnote)
                                .foregroundStyle(.red)
                        }
                    }
                }
            }
            if record.status == .failed, record.isRetryable {
                Button("重试") { Task { await timeline.retry(record) } }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(timeline.retrying.contains(record.id))
                    .padding(.leading, 36)
            }
            ForEach(record.reminders) { reminder in
                DetectedReminderCard(reminder: reminder, timeline: timeline, timeZone: timeZone)
            }
            ForEach(record.pendingSuggestions) { suggestion in
                ReminderSuggestionCard(suggestion: suggestion, record: record, timeline: timeline, timeZone: timeZone)
            }
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private var leading: some View {
        if record.status == .failed {
            Image(systemName: "exclamationmark.triangle")
                .foregroundStyle(.red)
                .frame(width: 24)
        } else if record.kind == .image, let thumbnail = record.file?.thumbnailPath {
            RemoteImage(thumbnail)
                .frame(width: 44, height: 44)
                .clipShape(.rect(cornerRadius: 6))
        } else {
            Image(systemName: record.kind.symbolName)
                .foregroundStyle(.secondary)
                .frame(width: 24)
        }
    }
}

/// 加工时识别出并创建的提醒：「已设提醒 明天 09:00 开会 [撤销]」。
struct DetectedReminderCard: View {
    let reminder: LinkedReminder
    let timeline: CaptureTimelineModel
    let timeZone: TimeZone

    var body: some View {
        let cancelled = timeline.isCancelled(reminder)
        HStack(spacing: 8) {
            Image(systemName: cancelled ? "bell.slash" : "alarm")
                .foregroundStyle(cancelled ? Color.secondary : Color.orange)
            VStack(alignment: .leading, spacing: 1) {
                Text(cancelled ? "提醒已撤销" : "已设提醒 \(DisplayDate.shortDateTime(reminder.displayTime, in: timeZone))")
                    .font(.subheadline)
                Text(reminder.title)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .strikethrough(cancelled)
            }
            Spacer(minLength: 0)
            if !cancelled {
                Button("撤销") { Task { await timeline.undo(reminder) } }
                    .buttonStyle(.borderless)
                    .font(.subheadline)
                    .disabled(timeline.undoing.contains(reminder.id))
            }
        }
        .padding(10)
        .background(.fill.tertiary, in: .rect(cornerRadius: 10))
        .padding(.leading, 36)
    }
}

/// 只给建议的提醒（链接、文档、图片里识别出的时间，或置信度不够高的）：用户点「设为提醒」才创建。
struct ReminderSuggestionCard: View {
    let suggestion: ReminderSuggestion
    let record: RecordItem
    let timeline: CaptureTimelineModel
    let timeZone: TimeZone

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "clock")
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 1) {
                Text("要设个提醒吗？")
                    .font(.subheadline)
                Text("\(suggestion.title) · \(DisplayDate.shortDateTime(suggestion.displayTime, in: timeZone))")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            Button("设为提醒") { Task { await timeline.accept(suggestion, of: record) } }
                .buttonStyle(.borderless)
                .font(.subheadline)
                .disabled(timeline.accepting.contains(suggestion.id))
        }
        .padding(10)
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.secondary.opacity(0.4), style: .init(dash: [4, 3])))
        .padding(.leading, 36)
    }
}

/// 「记」里的错误说明。
enum CaptureMessages {
    /// 待上传失败的原因；没有对应说明时为 nil。
    static func reason(for code: String?) -> String? {
        guard let code else { return nil }
        switch code {
        case CaptureErrorCode.localFileMissing: return "本机的文件不见了"
        case CaptureErrorCode.localError: return "本机出错"
        default: return ErrorMessages.table[code]
        }
    }

    /// 识别失败的说明（和网页版一致）：`处理失败：录音太长（不能超过 20 分钟）`。
    static func failureText(_ failure: RecordFailure?) -> String {
        guard let failure else { return "处理失败" }
        let reason = ErrorMessages.table[failure.code] ?? failure.message
        return reason.isEmpty ? "处理失败" : "处理失败：\(reason)"
    }
}
