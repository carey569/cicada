import CicadaDomain
import Foundation

/// Phase 1 自进化（记忆、画像、反馈、准则、进化日志、回顾）接口端口。
public protocol EvolutionGateway: Sendable {
    // 记忆
    func listMemories(query: String?, kind: MemoryKind?, page: Int) async throws -> [MemoryRecord]
    func createMemory(content: String, kind: MemoryKind, pinned: Bool) async throws -> MemoryRecord
    func updateMemory(id: String, content: String?, pinned: Bool?) async throws -> MemoryRecord
    func confirmMemory(id: String) async throws -> MemoryRecord
    func deleteMemory(id: String) async throws

    // 画像
    func getProfile() async throws -> ProfileSnapshot
    func listProfileVersions() async throws -> [ProfileVersionSummary]
    func editProfileSection(key: String, body: String, baseVersion: Int) async throws
    func unlockProfileSection(key: String) async throws
    func rebuildProfile() async throws -> ProfileSnapshot

    // 反馈
    func submitFeedback(targetType: String, targetId: String, value: Int, comment: String?) async throws

    // 准则
    func listGuidelines() async throws -> [GuidelineItem]
    func createGuideline(scope: GuidelineScope, content: String) async throws -> GuidelineItem?
    func updateGuideline(id: String, status: GuidelineStatus) async throws -> GuidelineItem

    // 进化日志
    func listEvolutions(majorOnly: Bool) async throws -> [EvolutionItem]
    func rollbackEvolution(id: String) async throws
    func approveEvolution(id: String) async throws -> EvolutionItem
    func rejectEvolution(id: String) async throws -> EvolutionItem

    // 每日回顾
    func listReflections() async throws -> [ReflectionItem]
    func getDailyReflectionNotify() async throws -> Bool
    func setDailyReflectionNotify(_ enabled: Bool) async throws -> Bool
    func generateDailyReflection() async throws -> ReflectionItem?
}
