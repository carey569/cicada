import CicadaDomain
import SwiftUI

/// 「提醒」桌面端视图：五分组列表 + 快捷完成/推迟 + 新建/编辑表单 + 跳转关联记录。
struct MacRemindersView: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var model: MacRemindersModel?
    @State private var editingReminder: ReminderItem?
    @State private var isCreating = false

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task {
            if model == nil {
                let created = MacRemindersModel(env: env)
                model = created
                await created.load()
            }
        }
        .onChange(of: env.remindersRefreshTick) {
            Task { await model?.load() }
        }
    }

    @ViewBuilder
    private func content(_ model: MacRemindersModel) -> some View {
        VStack(spacing: 0) {
            if let error = model.errorMessage {
                HStack {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundStyle(.red)
                    Spacer()
                }
                .padding(.horizontal, 24)
                .padding(.vertical, 8)
                .background(Color.red.opacity(0.08))
            }

            if model.isLoading && model.sections.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if model.sections.isEmpty {
                ContentUnavailableView(
                    "还没有提醒",
                    systemImage: "bell",
                    description: Text("点击右上角「新建提醒」，或者在「记」/「问」里直接说「明天 9 点提醒我…」。")
                )
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 20) {
                        sectionBlock("待处理", items: model.sections.fired, tint: .orange, model: model)
                        sectionBlock("已错过", items: model.sections.missed, tint: .red, model: model)
                        sectionBlock("即将到来", items: model.sections.upcoming, tint: MacTheme.accent, model: model)
                        sectionBlock("重复提醒", items: model.sections.recurring, tint: .blue, model: model)
                        sectionBlock("最近已完成 / 已取消", items: model.sections.history, tint: .secondary, model: model)
                    }
                    .padding(24)
                }
                .scrollEdgeEffectStyle(.soft, for: [.top, .bottom])
            }
        }
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                if let toast = model.toastMessage {
                    Text(toast)
                        .font(.caption)
                        .foregroundStyle(MacTheme.accent)
                }
                Button {
                    isCreating = true
                } label: {
                    Label("新建提醒", systemImage: "plus")
                }
                .keyboardShortcut("n", modifiers: .command)

                Button {
                    Task { await model.load() }
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .keyboardShortcut("r", modifiers: .command)
            }
        }
        .sheet(isPresented: $isCreating) {
            MacReminderEditorSheet(
                title: "新建提醒",
                initialForm: ReminderFormState.empty(),
                timeZone: env.session.timeZone
            ) { form in
                await model.create(from: form)
            }
        }
        .sheet(item: $editingReminder) { reminder in
            let initial = ReminderFormState.from(reminder, fallbackTimeZone: env.session.timeZone)
            MacReminderEditorSheet(
                title: "编辑提醒",
                initialForm: initial,
                timeZone: env.session.timeZone
            ) { form in
                await model.update(id: reminder.id, form: form, initial: initial)
            }
        }
    }

    @ViewBuilder
    private func sectionBlock(
        _ heading: String,
        items: [ReminderItem],
        tint: Color,
        model: MacRemindersModel
    ) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Text(heading)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(tint)
                    Text("\(items.count)")
                        .font(.caption2.monospacedDigit().weight(.medium))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .glassEffect(.regular.tint(tint.opacity(0.18)), in: .capsule)
                        .foregroundStyle(tint)
                }

                VStack(spacing: 8) {
                    ForEach(items) { item in
                        reminderRow(item, tint: tint, model: model)
                    }
                }
            }
        }
    }

    private func reminderRow(_ item: ReminderItem, tint: Color, model: MacRemindersModel) -> some View {
        let highlighted = env.pendingReminderId == item.id
        return HStack(spacing: 12) {
            MacIconBadge(systemName: item.symbolName, color: tint, size: 34)

            VStack(alignment: .leading, spacing: 3) {
                Text(item.title)
                    .font(.body.weight(.medium))
                    .strikethrough(item.isEnded)
                    .foregroundStyle(item.isEnded ? .secondary : .primary)
                Text(item.rowSubtitle(fallbackTimeZone: env.session.timeZone))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                if let note = item.note, !note.isEmpty {
                    Text(note)
                        .font(.caption)
                        .foregroundStyle(.tertiary)
                        .lineLimit(2)
                }
                if let recordId = item.sourceRecordId {
                    Button("查看来源记录 #\(recordId)") {
                        env.openRecord(id: recordId)
                    }
                    .buttonStyle(.link)
                    .font(.caption2)
                }
            }

            Spacer()

            if item.isOpen {
                HStack(spacing: 6) {
                    Button("完成") {
                        Task { await model.complete(id: item.id) }
                    }
                    .buttonStyle(.glassProminent)
                    .tint(MacTheme.accent)
                    .controlSize(.small)

                    if item.canSnooze() {
                        Menu("推迟") {
                            ForEach(SnoozePreset.allCases, id: \.self) { preset in
                                Button(preset.label) {
                                    Task { await model.snooze(id: item.id, preset: preset) }
                                }
                            }
                        }
                        .controlSize(.small)
                    }

                    Button {
                        editingReminder = item
                    } label: {
                        Image(systemName: "pencil")
                    }
                    .buttonStyle(.glass)
                    .controlSize(.small)

                    Button(role: .destructive) {
                        Task { await model.delete(id: item.id) }
                    } label: {
                        Image(systemName: "trash")
                    }
                    .buttonStyle(.glass)
                    .controlSize(.small)
                }
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(
                    highlighted ? MacTheme.accent : Color.primary.opacity(0.06), lineWidth: highlighted ? 2 : 1)
        )
    }
}

/// 新建 / 编辑提醒表单弹窗。
private struct MacReminderEditorSheet: View {
    let title: String
    let timeZone: TimeZone
    let onSave: (ReminderFormState) async -> Bool

    @Environment(\.dismiss) private var dismiss
    @State private var form: ReminderFormState
    @State private var isSaving = false
    @State private var localError: String?

    init(
        title: String,
        initialForm: ReminderFormState,
        timeZone: TimeZone,
        onSave: @escaping (ReminderFormState) async -> Bool
    ) {
        self.title = title
        self.timeZone = timeZone
        self.onSave = onSave
        _form = State(initialValue: initialForm)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title)
                .font(.title3.weight(.semibold))

            Form {
                TextField("标题", text: $form.title)
                TextField("备注（可选）", text: $form.note, axis: .vertical)
                    .lineLimit(2...4)
                DatePicker("提醒时间", selection: $form.fireAt, displayedComponents: [.date, .hourAndMinute])
                Picker("重复", selection: $form.repeatOption) {
                    ForEach(RepeatOption.allCases, id: \.self) { option in
                        Text(ReminderRecurrence.describeRepeat(option, date: form.fireAt, in: timeZone)).tag(option)
                    }
                }
                if form.repeatOption == .custom {
                    TextField("自定义 RRULE", text: $form.customRrule)
                }
            }
            .formStyle(.grouped)

            if let localError {
                Text(localError)
                    .font(.caption)
                    .foregroundStyle(.red)
            }

            HStack {
                Spacer()
                Button("取消") { dismiss() }
                Button(isSaving ? "保存中…" : "保存") {
                    isSaving = true
                    localError = nil
                    Task {
                        let ok = await onSave(form)
                        isSaving = false
                        if ok { dismiss() }
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(MacTheme.accent)
                .disabled(isSaving || form.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 460)
    }
}
