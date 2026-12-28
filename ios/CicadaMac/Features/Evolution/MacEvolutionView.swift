import CicadaDomain
import SwiftUI

/// 「理解与进化」桌面中心：我的画像、长期记忆、行为准则、进化日志、每日回顾五合一切换。
struct MacEvolutionView: View {
    enum Tab: String, CaseIterable, Identifiable {
        case profile
        case memories
        case guidelines
        case evolutions
        case reflections

        var id: String { rawValue }
        var label: String {
            switch self {
            case .profile: "我的画像"
            case .memories: "长期记忆"
            case .guidelines: "行为准则"
            case .evolutions: "进化日志"
            case .reflections: "每日回顾"
            }
        }
    }

    @Environment(MacAppEnvironment.self) private var env
    @State private var tab: Tab = .profile

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Picker("", selection: $tab) {
                    ForEach(Tab.allCases) { item in
                        Text(item.label).tag(item)
                    }
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 560)
                Spacer()
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 12)

            Divider()

            Group {
                switch tab {
                case .profile: MacProfilePane()
                case .memories: MacMemoriesPane()
                case .guidelines: MacGuidelinesPane()
                case .evolutions: MacEvolutionsPane()
                case .reflections: MacReflectionsPane()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

// MARK: - 1. 我的画像

private struct MacProfilePane: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var snapshot: ProfileSnapshot?
    @State private var isLoading = false
    @State private var isRebuilding = false
    @State private var errorMessage: String?
    @State private var editingSection: ProfileSectionItem?
    @State private var editBody = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    if let snapshot {
                        Text(snapshot.version > 0 ? "第 \(snapshot.version) 版 · \(snapshot.reason)" : "尚未生成画像")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(isRebuilding ? "重建中…" : "立即重建画像") {
                        Task { await rebuild() }
                    }
                    .buttonStyle(.glassProminent)
                    .tint(MacTheme.accent)
                    .disabled(isRebuilding)
                }

                if let errorMessage {
                    Text(errorMessage).font(.caption).foregroundStyle(.red)
                }

                if isLoading && snapshot == nil {
                    ProgressView().frame(maxWidth: .infinity, minHeight: 200)
                } else if let snapshot {
                    ForEach(snapshot.sections) { section in
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(section.title).font(.headline)
                                if section.locked {
                                    Label("已锁定", systemImage: "lock.fill")
                                        .font(.caption2)
                                        .foregroundStyle(.orange)
                                }
                                Spacer()
                                if section.locked {
                                    Button("解除锁定") {
                                        Task { await unlock(key: section.key) }
                                    }
                                    .buttonStyle(.borderless)
                                    .font(.caption)
                                }
                                Button("编辑") {
                                    editBody = section.body
                                    editingSection = section
                                }
                                .buttonStyle(.glass)
                                .controlSize(.small)
                            }
                            Text(section.body.isEmpty ? "（暂无内容）" : section.body)
                                .font(.body)
                                .foregroundStyle(section.body.isEmpty ? .tertiary : .primary)
                                .textSelection(.enabled)
                        }
                        .padding(14)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
                    }
                }
            }
            .padding(24)
        }
        .task { await load() }
        .sheet(item: $editingSection) { section in
            VStack(alignment: .leading, spacing: 12) {
                Text("编辑「\(section.title)」")
                    .font(.headline)
                Text("手动保存后将锁定本节，系统自动重建画像时不会覆盖。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                TextEditor(text: $editBody)
                    .font(.body)
                    .frame(minHeight: 160)
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Color.primary.opacity(0.1)))
                HStack {
                    Spacer()
                    Button("取消") { editingSection = nil }
                    Button("保存并锁定") {
                        let base = snapshot?.version ?? 0
                        let key = section.key
                        let body = editBody
                        editingSection = nil
                        Task {
                            do {
                                try await env.evolution.editProfileSection(key: key, body: body, baseVersion: base)
                                await load()
                            } catch {
                                errorMessage = MacErrorText.message(for: error)
                            }
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                }
            }
            .padding(20)
            .frame(width: 480)
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            snapshot = try await env.evolution.getProfile()
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    private func rebuild() async {
        isRebuilding = true
        defer { isRebuilding = false }
        do {
            snapshot = try await env.evolution.rebuildProfile()
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    private func unlock(key: String) async {
        do {
            try await env.evolution.unlockProfileSection(key: key)
            await load()
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}

// MARK: - 2. 长期记忆

private struct MacMemoriesPane: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var items: [MemoryRecord] = []
    @State private var query = ""
    @State private var kindFilter: MemoryKind?
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var isAdding = false
    @State private var newContent = ""
    @State private var newKind: MemoryKind = .fact
    @State private var newPinned = true

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                TextField("搜索记忆…", text: $query)
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 280)
                    .onSubmit { Task { await load() } }
                Picker("类型", selection: $kindFilter) {
                    Text("全部类型").tag(MemoryKind?.none)
                    ForEach(MemoryKind.allCases) { kind in
                        Text(kind.label).tag(MemoryKind?.some(kind))
                    }
                }
                .frame(width: 140)
                .onChange(of: kindFilter) { Task { await load() } }
                Spacer()
                Button {
                    isAdding = true
                } label: {
                    Label("新增记忆", systemImage: "plus")
                }
                .buttonStyle(.borderedProminent)
                .tint(MacTheme.accent)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 12)

            if let errorMessage {
                Text(errorMessage).font(.caption).foregroundStyle(.red).padding(.bottom, 6)
            }

            if isLoading && items.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if items.isEmpty {
                ContentUnavailableView("还没有长期记忆", systemImage: "brain.head.profile")
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(items) { item in
                            HStack(alignment: .top, spacing: 12) {
                                VStack(alignment: .leading, spacing: 6) {
                                    HStack(spacing: 6) {
                                        Text(item.kind.label)
                                            .font(.caption2.weight(.semibold))
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2)
                                            .background(MacTheme.accent.opacity(0.14), in: Capsule())
                                            .foregroundStyle(MacTheme.accent)
                                        Text(item.sectionTitle)
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                        if item.pinned {
                                            Label("已固定", systemImage: "pin.fill")
                                                .font(.caption2)
                                                .foregroundStyle(.orange)
                                        }
                                    }
                                    Text(item.content)
                                        .font(.body)
                                        .textSelection(.enabled)
                                }
                                Spacer()
                                HStack(spacing: 6) {
                                    Button(item.pinned ? "取消固定" : "固定") {
                                        Task {
                                            _ = try? await env.evolution.updateMemory(
                                                id: item.id,
                                                content: nil,
                                                pinned: !item.pinned
                                            )
                                            await load()
                                        }
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)

                                    Button(role: .destructive) {
                                        Task {
                                            try? await env.evolution.deleteMemory(id: item.id)
                                            await load()
                                        }
                                    } label: {
                                        Image(systemName: "trash")
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                                }
                            }
                            .padding(12)
                            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
                }
            }
        }
        .task { await load() }
        .sheet(isPresented: $isAdding) {
            VStack(alignment: .leading, spacing: 12) {
                Text("新增长期记忆").font(.headline)
                Picker("类型", selection: $newKind) {
                    ForEach(MemoryKind.allCases) { kind in
                        Text(kind.label).tag(kind)
                    }
                }
                TextField("内容（例如：我每周三晚上打羽毛球）", text: $newContent, axis: .vertical)
                    .lineLimit(2...5)
                    .textFieldStyle(.roundedBorder)
                Toggle("固定为高优先级记忆（不被自动流程覆盖）", isOn: $newPinned)
                HStack {
                    Spacer()
                    Button("取消") { isAdding = false }
                    Button("保存") {
                        let content = newContent.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !content.isEmpty else { return }
                        isAdding = false
                        newContent = ""
                        Task {
                            _ = try? await env.evolution.createMemory(
                                content: content,
                                kind: newKind,
                                pinned: newPinned
                            )
                            await load()
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                }
            }
            .padding(20)
            .frame(width: 440)
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
            items = try await env.evolution.listMemories(
                query: trimmed.isEmpty ? nil : trimmed,
                kind: kindFilter,
                page: 1
            )
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}

// MARK: - 3. 行为准则

private struct MacGuidelinesPane: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var items: [GuidelineItem] = []
    @State private var isLoading = false
    @State private var isAdding = false
    @State private var newScope: GuidelineScope = .chat
    @State private var newContent = ""
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("生效中的准则会自动注入到问答与记录整理中。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    isAdding = true
                } label: {
                    Label("新增准则", systemImage: "plus")
                }
                .buttonStyle(.borderedProminent)
                .tint(MacTheme.accent)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 12)

            if let errorMessage {
                Text(errorMessage).font(.caption).foregroundStyle(.red).padding(.bottom, 6)
            }

            if isLoading && items.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if items.isEmpty {
                ContentUnavailableView("暂无行为准则", systemImage: "list.bullet.rectangle")
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(items) { item in
                            HStack(alignment: .top, spacing: 12) {
                                VStack(alignment: .leading, spacing: 5) {
                                    HStack(spacing: 6) {
                                        Text(item.scope.label)
                                            .font(.caption2.weight(.semibold))
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2)
                                            .background(MacTheme.accent.opacity(0.14), in: Capsule())
                                            .foregroundStyle(MacTheme.accent)
                                        Text(item.status.label)
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                    Text(item.content)
                                        .font(.body)
                                        .textSelection(.enabled)
                                }
                                Spacer()
                                if item.status == .active {
                                    Button("停用") {
                                        Task {
                                            _ = try? await env.evolution.updateGuideline(id: item.id, status: .retired)
                                            await load()
                                        }
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                                } else {
                                    Button("启用") {
                                        Task {
                                            _ = try? await env.evolution.updateGuideline(id: item.id, status: .active)
                                            await load()
                                        }
                                    }
                                    .buttonStyle(.borderedProminent)
                                    .tint(MacTheme.accent)
                                    .controlSize(.small)
                                }
                            }
                            .padding(12)
                            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
                }
            }
        }
        .task { await load() }
        .sheet(isPresented: $isAdding) {
            VStack(alignment: .leading, spacing: 12) {
                Text("新增行为准则").font(.headline)
                Picker("作用范围", selection: $newScope) {
                    ForEach(GuidelineScope.allCases) { scope in
                        Text(scope.label).tag(scope)
                    }
                }
                TextField("例如：回答技术问题时先给结论，再给步骤", text: $newContent, axis: .vertical)
                    .lineLimit(2...5)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Spacer()
                    Button("取消") { isAdding = false }
                    Button("保存") {
                        let content = newContent.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !content.isEmpty else { return }
                        isAdding = false
                        newContent = ""
                        Task {
                            do {
                                _ = try await env.evolution.createGuideline(scope: newScope, content: content)
                                await load()
                            } catch {
                                errorMessage = MacErrorText.message(for: error)
                            }
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(MacTheme.accent)
                }
            }
            .padding(20)
            .frame(width: 440)
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            items = try await env.evolution.listGuidelines()
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}

// MARK: - 4. 进化日志

private struct MacEvolutionsPane: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var items: [EvolutionItem] = []
    @State private var majorOnly = false
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Toggle("仅看重要变化", isOn: $majorOnly)
                    .onChange(of: majorOnly) { Task { await load() } }
                Spacer()
                Button("刷新") { Task { await load() } }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 12)

            if let errorMessage {
                Text(errorMessage).font(.caption).foregroundStyle(.red).padding(.bottom, 6)
            }

            if isLoading && items.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if items.isEmpty {
                ContentUnavailableView("暂无进化记录", systemImage: "clock.arrow.circlepath")
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(items) { item in
                            HStack(alignment: .top, spacing: 12) {
                                VStack(alignment: .leading, spacing: 5) {
                                    HStack(spacing: 6) {
                                        Text(item.status.label)
                                            .font(.caption2.weight(.semibold))
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2)
                                            .background(MacTheme.accent.opacity(0.14), in: Capsule())
                                            .foregroundStyle(MacTheme.accent)
                                        Text(item.action)
                                            .font(.caption2.monospaced())
                                            .foregroundStyle(.secondary)
                                        if let date = item.createdAt {
                                            Text(DisplayDate.shortDateTime(date, in: env.session.timeZone))
                                                .font(.caption2)
                                                .foregroundStyle(.tertiary)
                                        }
                                    }
                                    Text(item.summary).font(.body.weight(.medium))
                                    if !item.reason.isEmpty {
                                        Text(item.reason)
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                                Spacer()
                                if item.status == .proposed {
                                    HStack(spacing: 6) {
                                        Button("批准") {
                                            Task {
                                                _ = try? await env.evolution.approveEvolution(id: item.id)
                                                await load()
                                            }
                                        }
                                        .buttonStyle(.borderedProminent)
                                        .tint(MacTheme.accent)
                                        .controlSize(.small)
                                        Button("拒绝") {
                                            Task {
                                                _ = try? await env.evolution.rejectEvolution(id: item.id)
                                                await load()
                                            }
                                        }
                                        .buttonStyle(.bordered)
                                        .controlSize(.small)
                                    }
                                } else if item.rollbackable && item.status == .applied {
                                    Button("回滚") {
                                        Task {
                                            try? await env.evolution.rollbackEvolution(id: item.id)
                                            await load()
                                        }
                                    }
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                                }
                            }
                            .padding(12)
                            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                        }
                    }
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
                }
            }
        }
        .task { await load() }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            items = try await env.evolution.listEvolutions(majorOnly: majorOnly)
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}

// MARK: - 5. 每日回顾

private struct MacReflectionsPane: View {
    @Environment(MacAppEnvironment.self) private var env
    @State private var items: [ReflectionItem] = []
    @State private var notifyEnabled = false
    @State private var isLoading = false
    @State private var isGenerating = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Toggle("每晚 22:30 生成后推送提醒", isOn: $notifyEnabled)
                    .onChange(of: notifyEnabled) { _, next in
                        Task { _ = try? await env.evolution.setDailyReflectionNotify(next) }
                    }
                Spacer()
                Button(isGenerating ? "生成中…" : "立即生成今日小结") {
                    Task { await generateNow() }
                }
                .buttonStyle(.borderedProminent)
                .tint(MacTheme.accent)
                .disabled(isGenerating)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 12)

            if let errorMessage {
                Text(errorMessage).font(.caption).foregroundStyle(.red).padding(.bottom, 6)
            }

            if isLoading && items.isEmpty {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if items.isEmpty {
                ContentUnavailableView("还没有每日回顾", systemImage: "book.pages")
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        ForEach(items) { item in
                            VStack(alignment: .leading, spacing: 8) {
                                HStack {
                                    Text(item.periodStart)
                                        .font(.headline)
                                    Text(item.period)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                    Spacer()
                                    if let recordId = item.recordId {
                                        Button("打开记录 #\(recordId)") {
                                            env.openRecord(id: recordId)
                                        }
                                        .buttonStyle(.link)
                                        .font(.caption)
                                    }
                                }
                                MacMarkdownView(markdown: item.contentMd)
                            }
                            .padding(16)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
                        }
                    }
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
                }
            }
        }
        .task { await load() }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            async let list = env.evolution.listReflections()
            async let notify = env.evolution.getDailyReflectionNotify()
            items = try await list
            notifyEnabled = (try? await notify) ?? false
            errorMessage = nil
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }

    private func generateNow() async {
        isGenerating = true
        defer { isGenerating = false }
        do {
            _ = try await env.evolution.generateDailyReflection()
            await load()
        } catch {
            errorMessage = MacErrorText.message(for: error)
        }
    }
}
