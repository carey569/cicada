import CicadaAdapters
import CicadaApplication
import CicadaDomain
import SwiftUI

/// 新建 / 编辑提醒表单页（和网页版 `ReminderForm`、`useSaveReminder` 一致）。
struct ReminderEditorSheet: View {
    let existing: ReminderItem?
    var onSaved: ((ReminderItem) -> Void)?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.timeZone) private var userTimeZone

    @State private var initialForm: ReminderFormState
    @State private var form: ReminderFormState
    @State private var isSaving = false
    @State private var titleError: String?
    @State private var fireAtError: String?
    @State private var repeatError: String?
    @State private var formError: String?

    init(existing: ReminderItem?, onSaved: ((ReminderItem) -> Void)? = nil) {
        self.existing = existing
        self.onSaved = onSaved
        let start: ReminderFormState
        if let existing {
            start = ReminderFormState.from(existing)
        } else {
            start = ReminderFormState.empty()
        }
        _initialForm = State(initialValue: start)
        _form = State(initialValue: start)
    }

    private var reminderTimeZone: TimeZone {
        existing?.resolvedTimeZone(fallback: userTimeZone) ?? userTimeZone
    }

    /// 认不出的规则（如「每年除夕 20:00」）且未改动时显示后端给的描述提示。
    private var customRuleHint: String? {
        guard let label = existing?.recurrenceLabel, !label.isEmpty,
            initialForm.repeatOption == .custom,
            ReminderRecurrence.normalize(form.customRrule) == ReminderRecurrence.normalize(initialForm.customRrule)
        else { return nil }
        return "当前规则：\(label)"
    }

    var body: some View {
        NavigationStack {
            Form {
                titleSection
                timeAndRepeatSection
                advanceSection
                noteSection
                if let formError {
                    Section {
                        Label(formError, systemImage: "exclamationmark.triangle")
                            .font(.subheadline)
                            .foregroundStyle(.red)
                    }
                }
            }
            .environment(\.timeZone, reminderTimeZone)
            .navigationTitle(existing == nil ? "新建提醒" : "编辑提醒")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                        .disabled(isSaving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if isSaving {
                        ProgressView()
                    } else {
                        Button(existing == nil ? "创建" : "保存") {
                            save()
                        }
                        .fontWeight(.semibold)
                    }
                }
            }
        }
    }

    // MARK: - 各节

    private var titleSection: some View {
        Section {
            TextField("例如：交房租、爸爸生日", text: $form.title)
                .onChange(of: form.title) { _, _ in
                    titleError = nil
                    formError = nil
                }
            if let titleError {
                Text(titleError)
                    .font(.footnote)
                    .foregroundStyle(.red)
            }
        } header: {
            Text("标题")
        }
    }

    private var timeAndRepeatSection: some View {
        Section {
            DatePicker(
                "时间",
                selection: $form.fireAt,
                displayedComponents: [.date, .hourAndMinute]
            )
            .onChange(of: form.fireAt) { _, _ in
                fireAtError = nil
                formError = nil
            }
            if let fireAtError {
                Text(fireAtError)
                    .font(.footnote)
                    .foregroundStyle(.red)
            }

            Picker("重复", selection: $form.repeatOption) {
                ForEach(RepeatOption.allCases, id: \.rawValue) { option in
                    Text(ReminderRecurrence.describeRepeat(option, date: form.fireAt, in: reminderTimeZone))
                        .tag(option)
                }
            }
            .onChange(of: form.repeatOption) { _, _ in
                repeatError = nil
                formError = nil
            }

            if form.repeatOption == .custom {
                TextField("FREQ=WEEKLY;BYDAY=MO,WE,FR", text: $form.customRrule)
                    .textInputAutocapitalization(.characters)
                    .autocorrectionDisabled()
                    .font(.subheadline.monospaced())
                    .onChange(of: form.customRrule) { _, _ in
                        repeatError = nil
                        formError = nil
                    }
                if let customRuleHint {
                    Text(customRuleHint)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }

            if let repeatError {
                Text(repeatError)
                    .font(.footnote)
                    .foregroundStyle(.red)
            }
        } header: {
            Text("时间与重复")
        } footer: {
            if existing != nil {
                Text("时区：\(reminderTimeZone.identifier)")
            }
        }
    }

    private var advanceSection: some View {
        Section {
            LibraryFlowLayout(spacing: 8, lineSpacing: 8) {
                ForEach(ReminderAdvance.presets, id: \.self) { preset in
                    let isSelected = form.advance.contains(preset)
                    Button {
                        form.toggleAdvance(preset)
                    } label: {
                        Text("提前 \(ReminderAdvance.describeDuration(preset))")
                    }
                    .buttonStyle(LibraryChipStyle(isSelected: isSelected))
                    .disabled(!isSelected && form.advance.count >= ReminderAdvance.maxCount)
                }
            }
            .padding(.vertical, 4)
        } header: {
            Text("提前提醒（可选）")
        } footer: {
            Text("正式时间之前先提醒，最多选 \(ReminderAdvance.maxCount) 个。")
        }
    }

    private var noteSection: some View {
        Section("备注（可选）") {
            TextField("补充说明", text: $form.note, axis: .vertical)
                .lineLimit(3...6)
        }
    }

    // MARK: - 提交

    private func save() {
        guard !isSaving else { return }
        clearErrors()
        let tz = reminderTimeZone
        isSaving = true
        Task {
            defer { isSaving = false }
            do {
                let saved: ReminderItem
                if let existing {
                    let baseline = ReminderFormState.from(existing, fallbackTimeZone: tz)
                    let patch = try form.toUpdatePatch(comparedTo: baseline, in: tz)
                    if patch.isEmpty {
                        saved = existing
                    } else {
                        saved = try await AppEnvironment.reminders.update(id: existing.id, patch: patch, timeZone: tz)
                        ReminderEvents.shared.post(.changed(sourceRecordId: saved.sourceRecordId))
                    }
                } else {
                    let input = try form.toCreateInput(in: tz)
                    saved = try await AppEnvironment.reminders.create(input)
                    ReminderEvents.shared.post(.changed(sourceRecordId: saved.sourceRecordId))
                }
                onSaved?(saved)
                dismiss()
            } catch let validation as ReminderFormError {
                applyValidationError(validation)
            } catch {
                guard ErrorMessages.shouldPresent(error) else { return }
                applyServerError(error)
            }
        }
    }

    private func clearErrors() {
        titleError = nil
        fireAtError = nil
        repeatError = nil
        formError = nil
    }

    private func applyValidationError(_ error: ReminderFormError) {
        switch error {
        case .emptyTitle, .titleTooLong:
            titleError = error.message
        case .emptyCustomRrule, .lunarOutOfRange:
            repeatError = error.message
        case .noteTooLong:
            formError = error.message
        }
    }

    private func applyServerError(_ error: any Error) {
        guard let apiError = error as? APIError else {
            formError = ErrorMessages.message(for: error)
            return
        }
        switch apiError.code {
        case "REMINDER_IN_PAST":
            fireAtError = apiError.userMessage
        case "REMINDER_INVALID_RRULE":
            let detail = apiError.message.trimmingCharacters(in: .whitespacesAndNewlines)
            if detail.isEmpty || detail == apiError.code {
                repeatError = apiError.userMessage
            } else {
                repeatError = "重复规则无效：\(detail)"
            }
        case APIErrorCode.invalidArgument where apiError.httpStatus == 400:
            let detail = apiError.message.trimmingCharacters(in: .whitespacesAndNewlines)
            formError = detail.isEmpty ? apiError.userMessage : detail
        default:
            formError = apiError.userMessage
        }
    }
}
