import CicadaApplication
import CicadaDomain
import Foundation

/// Phase 1 自进化接口的 HTTP 实现。
public struct HTTPEvolutionGateway: EvolutionGateway {
    private let client: APIClient

    public init(client: APIClient) {
        self.client = client
    }

    // MARK: - 记忆

    public func listMemories(query: String?, kind: MemoryKind?, page: Int = 1) async throws -> [MemoryRecord] {
        var q = APIQuery()
        q.add("q", query)
        q.add("kind", kind?.rawValue)
        q.add("page", page)
        q.add("pageSize", 50)
        let res: EvolutionPageDTO<MemoryDTO> = try await client.send(
            APIRequest(method: .get, path: "/api/v1/memories", query: q))
        return res.items.map { $0.toDomain() }
    }

    public func createMemory(content: String, kind: MemoryKind, pinned: Bool) async throws -> MemoryRecord {
        struct Body: Encodable {
            let content: String
            let kind: String
            let pinned: Bool
        }
        let req = try APIRequest.post(
            "/api/v1/memories", json: Body(content: content, kind: kind.rawValue, pinned: pinned))
        return try await client.send(req, as: MemoryDTO.self).toDomain()
    }

    public func updateMemory(id: String, content: String?, pinned: Bool?) async throws -> MemoryRecord {
        struct Body: Encodable {
            let content: String?
            let pinned: Bool?
        }
        let req = try APIRequest.patch(
            "/api/v1/memories/\(APIPath.segment(id))", json: Body(content: content, pinned: pinned))
        return try await client.send(req, as: MemoryDTO.self).toDomain()
    }

    public func confirmMemory(id: String) async throws -> MemoryRecord {
        let req = APIRequest(method: .post, path: "/api/v1/memories/\(APIPath.segment(id))/confirm")
        return try await client.send(req, as: MemoryDTO.self).toDomain()
    }

    public func deleteMemory(id: String) async throws {
        try await client.send(APIRequest(method: .delete, path: "/api/v1/memories/\(APIPath.segment(id))"))
    }

    // MARK: - 画像

    public func getProfile() async throws -> ProfileSnapshot {
        try await client.send(APIRequest(method: .get, path: "/api/v1/profile"), as: ProfileDTO.self).toDomain()
    }

    public func listProfileVersions() async throws -> [ProfileVersionSummary] {
        var q = APIQuery()
        q.add("page", 1)
        q.add("pageSize", 20)
        let res: EvolutionPageDTO<ProfileVersionSummaryDTO> = try await client.send(
            APIRequest(method: .get, path: "/api/v1/profile/versions", query: q)
        )
        return res.items.map { $0.toDomain() }
    }

    public func editProfileSection(key: String, body: String, baseVersion: Int) async throws {
        struct Body: Encodable {
            let body: String
            let baseVersion: Int
        }
        let encoded = try APIJSON.makeEncoder().encode(Body(body: body, baseVersion: baseVersion))
        let req = APIRequest(
            method: .put,
            path: "/api/v1/profile/sections/\(APIPath.segment(key))",
            body: encoded,
            contentType: "application/json"
        )
        try await client.send(req)
    }

    public func unlockProfileSection(key: String) async throws {
        try await client.send(
            APIRequest(method: .post, path: "/api/v1/profile/sections/\(APIPath.segment(key))/unlock"))
    }

    public func rebuildProfile() async throws -> ProfileSnapshot {
        let req = APIRequest(method: .post, path: "/api/v1/profile/rebuild", timeout: 60)
        return try await client.send(req, as: ProfileDTO.self).toDomain()
    }

    // MARK: - 反馈

    public func submitFeedback(targetType: String, targetId: String, value: Int, comment: String?) async throws {
        struct Body: Encodable {
            let targetType: String
            let targetId: String
            let kind: String
            let value: Int
            let comment: String?
        }
        let req = try APIRequest.post(
            "/api/v1/feedback",
            json: Body(targetType: targetType, targetId: targetId, kind: "thumb", value: value, comment: comment)
        )
        try await client.send(req)
    }

    // MARK: - 准则

    public func listGuidelines() async throws -> [GuidelineItem] {
        let dtos: [GuidelineDTO] = try await client.send(APIRequest(method: .get, path: "/api/v1/guidelines"))
        return dtos.map { $0.toDomain() }
    }

    public func createGuideline(scope: GuidelineScope, content: String) async throws -> GuidelineItem? {
        struct Body: Encodable {
            let scope: String
            let content: String
        }
        let req = try APIRequest.post("/api/v1/guidelines", json: Body(scope: scope.rawValue, content: content))
        let dto: GuidelineDTO? = try await client.send(req, as: GuidelineDTO?.self)
        return dto?.toDomain()
    }

    public func updateGuideline(id: String, status: GuidelineStatus) async throws -> GuidelineItem {
        struct Body: Encodable {
            let status: String
        }
        let req = try APIRequest.patch("/api/v1/guidelines/\(APIPath.segment(id))", json: Body(status: status.rawValue))
        return try await client.send(req, as: GuidelineDTO.self).toDomain()
    }

    // MARK: - 进化日志

    public func listEvolutions(majorOnly: Bool) async throws -> [EvolutionItem] {
        var q = APIQuery()
        if majorOnly { q.add("importance", "major") }
        q.add("page", 1)
        q.add("pageSize", 40)
        let res: EvolutionPageDTO<EvolutionDTO> = try await client.send(
            APIRequest(method: .get, path: "/api/v1/evolutions", query: q)
        )
        return res.items.map { $0.toDomain() }
    }

    public func rollbackEvolution(id: String) async throws {
        try await client.send(APIRequest(method: .post, path: "/api/v1/evolutions/\(APIPath.segment(id))/rollback"))
    }

    public func approveEvolution(id: String) async throws -> EvolutionItem {
        let req = APIRequest(method: .post, path: "/api/v1/evolutions/\(APIPath.segment(id))/approve")
        return try await client.send(req, as: EvolutionDTO.self).toDomain()
    }

    public func rejectEvolution(id: String) async throws -> EvolutionItem {
        let req = APIRequest(method: .post, path: "/api/v1/evolutions/\(APIPath.segment(id))/reject")
        return try await client.send(req, as: EvolutionDTO.self).toDomain()
    }

    // MARK: - 每日回顾

    public func listReflections() async throws -> [ReflectionItem] {
        var q = APIQuery()
        q.add("page", 1)
        q.add("pageSize", 20)
        let res: EvolutionPageDTO<ReflectionDTO> = try await client.send(
            APIRequest(method: .get, path: "/api/v1/reflections", query: q)
        )
        return res.items.map { $0.toDomain() }
    }

    public func getDailyReflectionNotify() async throws -> Bool {
        let dto = try await client.send(
            APIRequest(method: .get, path: "/api/v1/reflections/settings"),
            as: ReflectionSettingsDTO.self
        )
        return dto.dailyNotify
    }

    public func setDailyReflectionNotify(_ enabled: Bool) async throws -> Bool {
        struct Body: Encodable {
            let dailyNotify: Bool
        }
        let req = try APIRequest.patch("/api/v1/reflections/settings", json: Body(dailyNotify: enabled))
        return try await client.send(req, as: ReflectionSettingsDTO.self).dailyNotify
    }

    public func generateDailyReflection() async throws -> ReflectionItem? {
        let req = APIRequest(method: .post, path: "/api/v1/reflections/daily", timeout: 60)
        let dto: ReflectionDTO? = try await client.send(req, as: ReflectionDTO?.self)
        return dto?.toDomain()
    }
}

// MARK: - DTO

private struct EvolutionPageDTO<Item: Decodable>: Decodable {
    let items: [Item]
}

private struct SourceRefDTO: Decodable {
    let type: String
    let id: String
    let quote: String
}

private struct MemoryDTO: Decodable {
    let id: String
    let kind: String
    let section: String
    let subject: String?
    let content: String
    let confidence: Double
    let importance: Int
    let status: String
    let pinned: Bool
    let sourceRefs: [SourceRefDTO]
    let accessCount: Int
    let createdBy: String
    let updatedAt: Date?

    func toDomain() -> MemoryRecord {
        MemoryRecord(
            id: id,
            kind: MemoryKind(rawValue: kind) ?? .fact,
            section: section,
            subject: subject,
            content: content,
            confidence: confidence,
            importance: importance,
            status: MemoryStatus(rawValue: status) ?? .active,
            pinned: pinned,
            sourceRefs: sourceRefs.map { MemorySourceRef(type: $0.type, id: $0.id, quote: $0.quote) },
            accessCount: accessCount,
            createdBy: createdBy,
            updatedAt: updatedAt
        )
    }
}

private struct ProfilePointDTO: Decodable {
    let text: String
    let memoryIds: [String]
}

private struct ProfileSectionDTO: Decodable {
    let key: String
    let title: String
    let body: String
    let locked: Bool
    let items: [ProfilePointDTO]
}

private struct ProfileDTO: Decodable {
    let id: String?
    let version: Int
    let createdAt: Date
    let createdBy: String
    let reason: String
    let diffMd: String?
    let sections: [ProfileSectionDTO]

    func toDomain() -> ProfileSnapshot {
        ProfileSnapshot(
            id: id,
            version: version,
            createdAt: createdAt,
            createdBy: createdBy,
            reason: reason,
            diffMd: diffMd,
            sections: sections.map {
                ProfileSectionItem(
                    key: $0.key,
                    title: $0.title,
                    body: $0.body,
                    locked: $0.locked,
                    items: $0.items.map { ProfilePoint(text: $0.text, memoryIds: $0.memoryIds) }
                )
            }
        )
    }
}

private struct ProfileVersionSummaryDTO: Decodable {
    let id: String
    let version: Int
    let createdAt: Date
    let createdBy: String
    let reason: String
    let diffMd: String?

    func toDomain() -> ProfileVersionSummary {
        ProfileVersionSummary(
            id: id, version: version, createdAt: createdAt, createdBy: createdBy, reason: reason, diffMd: diffMd
        )
    }
}

private struct GuidelineDTO: Decodable {
    let id: String
    let scope: String
    let content: String
    let source: String
    let status: String
    let createdAt: Date?

    func toDomain() -> GuidelineItem {
        GuidelineItem(
            id: id,
            scope: GuidelineScope(rawValue: scope) ?? .chat,
            content: content,
            source: source,
            status: GuidelineStatus(rawValue: status) ?? .active,
            createdAt: createdAt
        )
    }
}

private struct EvolutionDTO: Decodable {
    let id: String
    let mechanism: String
    let action: String
    let status: String
    let importance: String
    let summary: String
    let reason: String
    let createdAt: Date?
    let rollbackable: Bool

    func toDomain() -> EvolutionItem {
        EvolutionItem(
            id: id,
            mechanism: mechanism,
            action: action,
            status: EvolutionStatus(rawValue: status) ?? .applied,
            importance: importance,
            summary: summary,
            reason: reason,
            createdAt: createdAt,
            rollbackable: rollbackable
        )
    }
}

private struct ReflectionDTO: Decodable {
    let id: String
    let period: String
    let periodStart: String
    let periodEnd: String
    let contentMd: String
    let recordId: String?
    let notified: Bool
    let createdAt: Date

    func toDomain() -> ReflectionItem {
        ReflectionItem(
            id: id,
            period: period,
            periodStart: periodStart,
            periodEnd: periodEnd,
            contentMd: contentMd,
            recordId: recordId,
            notified: notified,
            createdAt: createdAt
        )
    }
}

private struct ReflectionSettingsDTO: Decodable {
    let dailyNotify: Bool
}
