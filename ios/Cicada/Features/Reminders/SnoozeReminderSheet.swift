import CicadaDomain
import SwiftUI

/// 推迟面板：10 分钟后 / 1 小时后 / 今晚 20:00 / 明天 9:00 / 选择时间（和网页版 `SnoozeSheet` 一致）。
struct SnoozeReminderSheet: View {
    let reminder: ReminderItem
    let fallbackTimeZone: TimeZone
    let isBusy: Bool
    let onSelect: (SnoozeChoice) async -> Bool

    @Environment(\.dismiss) private var dismiss
    @State private var isChoosingCustom = false
    @State private var customDate = Date().addingTimeInterval(3600)
    @State private var validationError: String?
    @State private var isSubmitting = false

    private var reminderTimeZone: TimeZone {
        reminder.resolvedTimeZone(fallback: fallbackTimeZone)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    ForEach(SnoozePreset.allCases, id: \.rawValue) { preset in
                        Button {
                            submit(.preset(preset))
                        } label: {
                            HStack {
                                Text(preset.label)
                                Spacer()
                            }
                        }
                        .disabled(busy)
                    }
                }

                Section {
                    if isChoosingCustom {
                        DatePicker(
                            "推迟到",
                            selection: $customDate,
                            in: Date()...,
                            displayedComponents: [.date, .hourAndMinute]
                        )
                        .environment(\.timeZone, reminderTimeZone)
                        .onChange(of: customDate) { _, _ in
                            validationError = nil
                        }

                        if let validationError {
                            Text(validationError)
                                .font(.footnote)
                                .foregroundStyle(.red)
                        }

                        Button {
                            let aligned = ReminderFormState.truncatedToMinute(customDate)
                            if let message = SnoozeChoice.validationMessage(forCustom: aligned) {
                                validationError = message
                                return
                            }
                            submit(.custom(until: aligned))
                        } label: {
                            HStack {
                                Text("确定推迟到所选时间")
                                    .fontWeight(.semibold)
                                if busy {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(busy)
                    } else {
                        Button("选择时间…") {
                            customDate = ReminderFormState.truncatedToMinute(Date().addingTimeInterval(3600))
                            validationError = nil
                            isChoosingCustom = true
                        }
                        .disabled(busy)
                    }
                }
            }
            .navigationTitle("推迟到")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                        .disabled(busy)
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private var busy: Bool { isBusy || isSubmitting }

    private func submit(_ choice: SnoozeChoice) {
        guard !busy else { return }
        isSubmitting = true
        Task {
            defer { isSubmitting = false }
            if await onSelect(choice) {
                dismiss()
            }
        }
    }
}
