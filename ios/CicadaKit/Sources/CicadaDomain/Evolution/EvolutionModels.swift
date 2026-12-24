import Foundation

/// 记忆类型。
public enum MemoryKind: String, Sendable, CaseIterable, Identifiable {
    case fact
    case preference
    case goal
    case person
    case habitPattern = "habit_pattern"
    case value

    public var id: String { rawValue }

    /// 中文名称。
    public var label: String {
        switch self {
        case .fact: "事实"
        case .preference: "偏好"
        case .goal: "目标"
        case .person: "人际"
        case .habitPattern: "作息习惯"
        case .value: "价值观"
        }
    }
}

/// 记忆状态。
public enum MemoryStatus: String, Sendable {
    case active
    case dormant
    case superseded
    case retracted
}

/// 记忆来源引用。
public struct MemorySourceRef: Sendable, Equatable, Hashable {
    public let type: String
    public let id: String
    public let quote: String

    public init(type: String, id: String, quote: String) {
        self.type = type
        self.id = id
        self.quote = quote
    }
}

/// 一条长期记忆。
public struct MemoryRecord: Sendable, Equatable, Identifiable {
    public let id: String
    public let kind: MemoryKind
    public let section: String
    public let subject: String?
    public let content: String
    public let confidence: Double
    public let importance: Int
    public let status: MemoryStatus
    public let pinned: Bool
    public let sourceRefs: [MemorySourceRef]
    public let accessCount: Int
    public let createdBy: String
    public let updatedAt: Date?

    public init(
        id: String,
        kind: MemoryKind,
        section: String,
        subject: String?,
        content: String,
        confidence: Double,
        importance: Int,
        status: MemoryStatus,
        pinned: Bool,
        sourceRefs: [MemorySourceRef],
        accessCount: Int,
        createdBy: String,
        updatedAt: Date?
    ) {
        self.id = id
        self.kind = kind
        self.section = section
        self.subject = subject
        self.content = content
        self.confidence = confidence
        self.importance = importance
        self.status = status
        self.pinned = pinned
        self.sourceRefs = sourceRefs
        self.accessCount = accessCount
        self.createdBy = createdBy
        self.updatedAt = updatedAt
    }

    /// 章节中文名。
    public var sectionTitle: String {
        ProfileSectionNames.title(for: section)
    }
}

/// 画像章节名称映射。
public enum ProfileSectionNames {
    public static func title(for key: String) -> String {
        switch key {
        case "basic": "基本信息"
        case "work": "工作与项目"
        case "relations": "家庭与人际"
        case "health": "健康与作息"
        case "interests": "兴趣"
        case "goals": "目标"
        case "preferences": "偏好与沟通风格"
        case "values": "价值观与决策倾向"
        default: key
        }
    }
}

/// 画像一节里的单条要点。
public struct ProfilePoint: Sendable, Equatable, Hashable {
    public let text: String
    public let memoryIds: [String]

    public init(text: String, memoryIds: [String]) {
        self.text = text
        self.memoryIds = memoryIds
    }
}

/// 画像的一节。
public struct ProfileSectionItem: Sendable, Equatable, Identifiable {
    public let key: String
    public let title: String
    public let body: String
    public let locked: Bool
    public let items: [ProfilePoint]

    public var id: String { key }

    public init(key: String, title: String, body: String, locked: Bool, items: [ProfilePoint]) {
        self.key = key
        self.title = title
        self.body = body
        self.locked = locked
        self.items = items
    }
}

/// 用户画像快照。
public struct ProfileSnapshot: Sendable, Equatable {
    public let id: String?
    public let version: Int
    public let createdAt: Date
    public let createdBy: String
    public let reason: String
    public let diffMd: String?
    public let sections: [ProfileSectionItem]

    public init(
        id: String?,
        version: Int,
        createdAt: Date,
        createdBy: String,
        reason: String,
        diffMd: String?,
        sections: [ProfileSectionItem]
    ) {
        self.id = id
        self.version = version
        self.createdAt = createdAt
        self.createdBy = createdBy
        self.reason = reason
        self.diffMd = diffMd
        self.sections = sections
    }
}

/// 画像历史版本摘要。
public struct ProfileVersionSummary: Sendable, Equatable, Identifiable {
    public let id: String
    public let version: Int
    public let createdAt: Date
    public let createdBy: String
    public let reason: String
    public let diffMd: String?

    public init(id: String, version: Int, createdAt: Date, createdBy: String, reason: String, diffMd: String?) {
        self.id = id
        self.version = version
        self.createdAt = createdAt
        self.createdBy = createdBy
        self.reason = reason
        self.diffMd = diffMd
    }
}

/// 行为准则作用范围。
public enum GuidelineScope: String, Sendable, CaseIterable, Identifiable {
    case global
    case chat
    case capture
    case reminder
    case reflection
    case decision

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .global: "全局"
        case .chat: "问答"
        case .capture: "记录整理"
        case .reminder: "提醒"
        case .reflection: "回顾"
        case .decision: "决策"
        }
    }
}

/// 行为准则状态。
public enum GuidelineStatus: String, Sendable {
    case proposed
    case active
    case retired
    case rejected

    public var label: String {
        switch self {
        case .active: "生效中"
        case .proposed: "待确认"
        case .retired: "已停用"
        case .rejected: "已拒绝"
        }
    }
}

/// 一条行为准则。
public struct GuidelineItem: Sendable, Equatable, Identifiable {
    public let id: String
    public let scope: GuidelineScope
    public let content: String
    public let source: String
    public let status: GuidelineStatus
    public let createdAt: Date?

    public init(
        id: String,
        scope: GuidelineScope,
        content: String,
        source: String,
        status: GuidelineStatus,
        createdAt: Date?
    ) {
        self.id = id
        self.scope = scope
        self.content = content
        self.source = source
        self.status = status
        self.createdAt = createdAt
    }
}

/// 进化日志状态。
public enum EvolutionStatus: String, Sendable {
    case proposed
    case applied
    case rejected
    case rolledBack = "rolled_back"

    public var label: String {
        switch self {
        case .proposed: "待确认"
        case .applied: "已生效"
        case .rejected: "已拒绝"
        case .rolledBack: "已回滚"
        }
    }
}

/// 进化日志条目。
public struct EvolutionItem: Sendable, Equatable, Identifiable {
    public let id: String
    public let mechanism: String
    public let action: String
    public let status: EvolutionStatus
    public let importance: String
    public let summary: String
    public let reason: String
    public let createdAt: Date?
    public let rollbackable: Bool

    public init(
        id: String,
        mechanism: String,
        action: String,
        status: EvolutionStatus,
        importance: String,
        summary: String,
        reason: String,
        createdAt: Date?,
        rollbackable: Bool
    ) {
        self.id = id
        self.mechanism = mechanism
        self.action = action
        self.status = status
        self.importance = importance
        self.summary = summary
        self.reason = reason
        self.createdAt = createdAt
        self.rollbackable = rollbackable
    }
}

/// 一篇每日小结 / 回顾。
public struct ReflectionItem: Sendable, Equatable, Identifiable {
    public let id: String
    public let period: String
    public let periodStart: String
    public let periodEnd: String
    public let contentMd: String
    public let recordId: String?
    public let notified: Bool
    public let createdAt: Date

    public init(
        id: String,
        period: String,
        periodStart: String,
        periodEnd: String,
        contentMd: String,
        recordId: String?,
        notified: Bool,
        createdAt: Date
    ) {
        self.id = id
        self.period = period
        self.periodStart = periodStart
        self.periodEnd = periodEnd
        self.contentMd = contentMd
        self.recordId = recordId
        self.notified = notified
        self.createdAt = createdAt
    }
}
