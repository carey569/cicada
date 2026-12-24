import CicadaAdapters
import CicadaApplication
import CicadaDomain
import SwiftUI

/// 「我」页中的「理解与进化」入口组。
struct EvolutionSettingsSection: View {
    var body: some View {
        Section("理解与进化") {
            NavigationLink {
                ProfileSettingsView(gateway: AppEnvironment.shared.evolution)
            } label: {
                HStack(spacing: 12) {
                    AppIconBadge(systemName: "person.text.rectangle", color: AppTheme.accent, size: 30, cornerRadius: 7)
                    Text("我的画像")
                }
            }
            NavigationLink {
                MemoriesSettingsView(gateway: AppEnvironment.shared.evolution)
            } label: {
                HStack(spacing: 12) {
                    AppIconBadge(systemName: "brain.head.profile", color: .indigo, size: 30, cornerRadius: 7)
                    Text("长期记忆")
                }
            }
            NavigationLink {
                GuidelinesSettingsView(gateway: AppEnvironment.shared.evolution)
            } label: {
                HStack(spacing: 12) {
                    AppIconBadge(systemName: "list.bullet.rectangle", color: .blue, size: 30, cornerRadius: 7)
                    Text("行为准则")
                }
            }
            NavigationLink {
                EvolutionLogView(gateway: AppEnvironment.shared.evolution)
            } label: {
                HStack(spacing: 12) {
                    AppIconBadge(
                        systemName: "clock.arrow.trianglehead.counterclockwise.rotate.90", color: .orange, size: 30,
                        cornerRadius: 7)
                    Text("进化日志")
                }
            }
            NavigationLink {
                ReflectionsSettingsView(gateway: AppEnvironment.shared.evolution)
            } label: {
                HStack(spacing: 12) {
                    AppIconBadge(systemName: "sparkles.rectangle.stack", color: .purple, size: 30, cornerRadius: 7)
                    Text("每日回顾")
                }
            }
        }
    }
}

// MARK: - 我的画像

struct ProfileSettingsView: View {
    let gateway: any EvolutionGateway
    @State private var profile: ProfileSnapshot?
    @State private var versions: [ProfileVersionSummary] = []
    @State private var showingVersions = false
    @State private var editingSection: ProfileSectionItem?
    @State private var draftBody = ""
    @State private var isLoading = false
    @State private var isRebuilding = false
    @State private var errorMessage: String?

    var body: some View {
        List {
            if let profile {
                Section {
                    HStack {
                        Text("当前版本 v\(profile.version)")
                            .font(.subheadline.weight(.medium))
                        Spacer()
                        Button("版本历史") {
                            showingVersions = true
                        }
                        .font(.footnote)
                    }
                    Text(profile.reason)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                ForEach(profile.sections) { sec in
                    Section {
                        if sec.items.isEmpty {
                            Text("（暂无）")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        } else {
                            ForEach(Array(sec.items.enumerated()), id: \.offset) { _, point in
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("• \(point.text)")
                                        .font(.subheadline)
                                    if !point.memoryIds.isEmpty {
                                        Text("依据记忆 #\(point.memoryIds.joined(separator: "、#"))")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                            }
                        }
                    } header: {
                        HStack {
                            Text(sec.title)
                            if sec.locked {
                                Text("已锁定")
                                    .font(.caption2)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(AppTheme.accent.opacity(0.15), in: Capsule())
                                    .foregroundStyle(AppTheme.accent)
                            }
                            Spacer()
                            if sec.locked {
                                Button("解锁") {
                                    Task { await unlock(sec.key) }
                                }
                                .font(.caption)
                            }
                            Button("编辑") {
                                editingSection = sec
                                draftBody = sec.body == "（暂无）" ? "" : sec.body
                            }
                            .font(.caption)
                        }
                    }
                }
            } else if isLoading {
                ProgressView("加载画像中…")
            }
        }
        .navigationTitle("我的画像")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(isRebuilding ? "重建中…" : "重建") {
                    Task { await rebuild() }
                }
                .disabled(isRebuilding)
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .errorAlert($errorMessage)
        .sheet(item: $editingSection) { sec in
            NavigationStack {
                Form {
                    Section("内容（编辑保存后将自动锁定该节）") {
                        TextEditor(text: $draftBody)
                            .frame(minHeight: 160)
                    }
                }
                .navigationTitle("编辑「\(sec.title)」")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("取消") { editingSection = nil }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("保存") {
                            Task { await saveEdit(sec) }
                        }
                    }
                }
            }
        }
        .sheet(isPresented: $showingVersions) {
            NavigationStack {
                List(versions) { ver in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("v\(ver.version) · \(ver.reason)")
                                .font(.subheadline.weight(.medium))
                            Spacer()
                            Text(ver.createdAt, style: .date)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        if let diff = ver.diffMd, !diff.isEmpty {
                            Text(diff)
                                .font(.caption.monospaced())
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .navigationTitle("画像版本历史")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("完成") { showingVersions = false }
                    }
                }
                .task {
                    versions = (try? await gateway.listProfileVersions()) ?? []
                }
            }
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            profile = try await gateway.getProfile()
        } catch {
            if !(error is CancellationError) { errorMessage = ErrorMessages.message(for: error) }
        }
    }

    private func rebuild() async {
        isRebuilding = true
        defer { isRebuilding = false }
        do {
            profile = try await gateway.rebuildProfile()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func saveEdit(_ sec: ProfileSectionItem) async {
        guard let base = profile?.version else { return }
        do {
            try await gateway.editProfileSection(key: sec.key, body: draftBody, baseVersion: base)
            editingSection = nil
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func unlock(_ key: String) async {
        do {
            try await gateway.unlockProfileSection(key: key)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }
}

// MARK: - 长期记忆

struct MemoriesSettingsView: View {
    let gateway: any EvolutionGateway
    @State private var memories: [MemoryRecord] = []
    @State private var searchText = ""
    @State private var selectedKind: MemoryKind?
    @State private var showingAdd = false
    @State private var newContent = ""
    @State private var newKind: MemoryKind = .fact
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        List {
            if memories.isEmpty, !isLoading {
                ContentUnavailableView(
                    "还没有长期记忆",
                    systemImage: "brain.head.profile",
                    description: Text("日常记录和对话会自动沉淀关于你的记忆，也可以右上角手动添加。")
                )
            } else {
                ForEach(memories) { mem in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .top) {
                            Text(mem.content)
                                .font(.subheadline)
                            Spacer()
                            if mem.pinned {
                                Image(systemName: "pin.fill")
                                    .font(.caption)
                                    .foregroundStyle(AppTheme.accent)
                            }
                        }
                        Text(
                            "\(mem.kind.label) · \(mem.sectionTitle) · 重要度 \(mem.importance)/5 · 置信度 \(Int(mem.confidence * 100))%"
                        )
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                    .swipeActions(edge: .trailing) {
                        Button("删除", role: .destructive) {
                            Task { await delete(mem.id) }
                        }
                    }
                    .swipeActions(edge: .leading) {
                        if mem.pinned {
                            Button("取消固定") {
                                Task { await togglePin(mem, pinned: false) }
                            }
                            .tint(.orange)
                        } else {
                            Button("固定") {
                                Task { await confirm(mem.id) }
                            }
                            .tint(AppTheme.accent)
                        }
                    }
                }
            }
        }
        .searchable(text: $searchText, prompt: "搜索长期记忆")
        .onSubmit(of: .search) { Task { await load() } }
        .onChange(of: searchText) { _, newVal in
            if newVal.isEmpty { Task { await load() } }
        }
        .navigationTitle("长期记忆")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button("全部类型") {
                        selectedKind = nil
                        Task { await load() }
                    }
                    ForEach(MemoryKind.allCases) { kind in
                        Button(kind.label) {
                            selectedKind = kind
                            Task { await load() }
                        }
                    }
                } label: {
                    Image(
                        systemName: selectedKind == nil
                            ? "line.3.horizontal.decrease.circle" : "line.3.horizontal.decrease.circle.fill")
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    showingAdd = true
                } label: {
                    Image(systemName: "plus")
                }
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .errorAlert($errorMessage)
        .sheet(isPresented: $showingAdd) {
            NavigationStack {
                Form {
                    Section("内容") {
                        TextField("例如：用户对花生过敏", text: $newContent, axis: .vertical)
                            .lineLimit(2...4)
                    }
                    Section("类型") {
                        Picker("类型", selection: $newKind) {
                            ForEach(MemoryKind.allCases) { kind in
                                Text(kind.label).tag(kind)
                            }
                        }
                    }
                }
                .navigationTitle("新增固定记忆")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("取消") { showingAdd = false }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("保存") {
                            Task { await create() }
                        }
                        .disabled(newContent.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
            memories = try await gateway.listMemories(query: q.isEmpty ? nil : q, kind: selectedKind, page: 1)
        } catch {
            if !(error is CancellationError) { errorMessage = ErrorMessages.message(for: error) }
        }
    }

    private func create() async {
        let text = newContent.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        do {
            _ = try await gateway.createMemory(content: text, kind: newKind, pinned: true)
            newContent = ""
            showingAdd = false
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func confirm(_ id: String) async {
        do {
            _ = try await gateway.confirmMemory(id: id)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func togglePin(_ mem: MemoryRecord, pinned: Bool) async {
        do {
            _ = try await gateway.updateMemory(id: mem.id, content: nil, pinned: pinned)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func delete(_ id: String) async {
        do {
            try await gateway.deleteMemory(id: id)
            memories.removeAll { $0.id == id }
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }
}

// MARK: - 行为准则

struct GuidelinesSettingsView: View {
    let gateway: any EvolutionGateway
    @State private var guidelines: [GuidelineItem] = []
    @State private var showingAdd = false
    @State private var newContent = ""
    @State private var newScope: GuidelineScope = .chat
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        List {
            if guidelines.isEmpty, !isLoading {
                ContentUnavailableView(
                    "还没有行为准则",
                    systemImage: "list.bullet.rectangle",
                    description: Text("在对话里说「以后回答简短一点」或点右上角手动添加。")
                )
            } else {
                ForEach(guidelines) { item in
                    HStack(alignment: .top, spacing: 10) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.content)
                                .font(.subheadline)
                            Text("范围：\(item.scope.label) · \(item.status.label)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button(item.status == .active ? "停用" : "启用") {
                            Task { await toggle(item) }
                        }
                        .font(.caption.weight(.medium))
                        .buttonStyle(.bordered)
                    }
                    .padding(.vertical, 2)
                }
            }
        }
        .navigationTitle("行为准则")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    showingAdd = true
                } label: {
                    Image(systemName: "plus")
                }
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .errorAlert($errorMessage)
        .sheet(isPresented: $showingAdd) {
            NavigationStack {
                Form {
                    Section("准则内容") {
                        TextField("例如：回答先给结论，再给依据", text: $newContent, axis: .vertical)
                            .lineLimit(2...4)
                    }
                    Section("作用范围") {
                        Picker("范围", selection: $newScope) {
                            ForEach([GuidelineScope.global, .chat, .capture, .reminder, .reflection]) { scope in
                                Text(scope.label).tag(scope)
                            }
                        }
                    }
                }
                .navigationTitle("新增行为准则")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("取消") { showingAdd = false }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("添加") {
                            Task { await create() }
                        }
                        .disabled(newContent.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            guidelines = try await gateway.listGuidelines()
        } catch {
            if !(error is CancellationError) { errorMessage = ErrorMessages.message(for: error) }
        }
    }

    private func create() async {
        let text = newContent.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        do {
            _ = try await gateway.createGuideline(scope: newScope, content: text)
            newContent = ""
            showingAdd = false
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func toggle(_ item: GuidelineItem) async {
        let next: GuidelineStatus = item.status == .active ? .retired : .active
        do {
            _ = try await gateway.updateGuideline(id: item.id, status: next)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }
}

// MARK: - 进化日志

struct EvolutionLogView: View {
    let gateway: any EvolutionGateway
    @State private var items: [EvolutionItem] = []
    @State private var majorOnly = true
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        List {
            Section {
                Picker("范围", selection: $majorOnly) {
                    Text("重要变更").tag(true)
                    Text("全部日志").tag(false)
                }
                .pickerStyle(.segmented)
            }

            if items.isEmpty, !isLoading {
                ContentUnavailableView(
                    "暂无进化记录",
                    systemImage: "clock.arrow.trianglehead.counterclockwise.rotate.90",
                    description: Text("画像更新、准则调整和记忆变更都会记录在这里，并支持一键回滚。")
                )
            } else {
                ForEach(items) { item in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .top) {
                            Text(item.summary)
                                .font(.subheadline.weight(.medium))
                            Spacer()
                            Text(item.status.label)
                                .font(.caption2)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(
                                    (item.status == .proposed ? AppTheme.accent : Color.secondary).opacity(0.14),
                                    in: Capsule()
                                )
                                .foregroundStyle(item.status == .proposed ? AppTheme.accent : .secondary)
                        }
                        Text(item.reason)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        HStack {
                            if let date = item.createdAt {
                                Text(date, style: .relative)
                                    .font(.caption2)
                                    .foregroundStyle(.tertiary)
                            }
                            Spacer()
                            if item.status == .proposed {
                                Button("拒绝") {
                                    Task { await reject(item.id) }
                                }
                                .font(.caption)
                                .buttonStyle(.bordered)
                                Button("批准") {
                                    Task { await approve(item.id) }
                                }
                                .font(.caption)
                                .buttonStyle(.borderedProminent)
                            }
                            if item.rollbackable {
                                Button("回滚", role: .destructive) {
                                    Task { await rollback(item.id) }
                                }
                                .font(.caption)
                                .buttonStyle(.bordered)
                            }
                        }
                    }
                    .padding(.vertical, 4)
                }
            }
        }
        .navigationTitle("进化日志")
        .onChange(of: majorOnly) { _, _ in Task { await load() } }
        .task { await load() }
        .refreshable { await load() }
        .errorAlert($errorMessage)
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            items = try await gateway.listEvolutions(majorOnly: majorOnly)
        } catch {
            if !(error is CancellationError) { errorMessage = ErrorMessages.message(for: error) }
        }
    }

    private func rollback(_ id: String) async {
        do {
            try await gateway.rollbackEvolution(id: id)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func approve(_ id: String) async {
        do {
            _ = try await gateway.approveEvolution(id: id)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }

    private func reject(_ id: String) async {
        do {
            _ = try await gateway.rejectEvolution(id: id)
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }
}

// MARK: - 每日回顾

struct ReflectionsSettingsView: View {
    let gateway: any EvolutionGateway
    @State private var reflections: [ReflectionItem] = []
    @State private var dailyNotify = false
    @State private var isLoading = false
    @State private var isGenerating = false
    @State private var errorMessage: String?

    var body: some View {
        List {
            Section {
                Toggle("每日小结推送（22:30）", isOn: $dailyNotify)
                    .onChange(of: dailyNotify) { _, newValue in
                        Task {
                            _ = try? await gateway.setDailyReflectionNotify(newValue)
                        }
                    }
            } footer: {
                Text("开启后，当天有至少 3 条记录或有提醒时推送今日小结。")
            }

            if reflections.isEmpty, !isLoading {
                ContentUnavailableView(
                    "还没有每日回顾",
                    systemImage: "sparkles.rectangle.stack",
                    description: Text("每天 22:30 自动为你整理今日小结，也可以点右上角立即生成。")
                )
            } else {
                ForEach(reflections) { item in
                    Section(item.periodStart) {
                        Text(item.contentMd)
                            .font(.subheadline)
                            .textSelection(.enabled)
                    }
                }
            }
        }
        .navigationTitle("每日回顾")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(isGenerating ? "生成中…" : "生成今日") {
                    Task { await generateToday() }
                }
                .disabled(isGenerating)
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .errorAlert($errorMessage)
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            async let listTask = gateway.listReflections()
            async let notifyTask = gateway.getDailyReflectionNotify()
            reflections = try await listTask
            dailyNotify = (try? await notifyTask) ?? false
        } catch {
            if !(error is CancellationError) { errorMessage = ErrorMessages.message(for: error) }
        }
    }

    private func generateToday() async {
        isGenerating = true
        defer { isGenerating = false }
        do {
            _ = try await gateway.generateDailyReflection()
            await load()
        } catch {
            errorMessage = ErrorMessages.message(for: error)
        }
    }
}
