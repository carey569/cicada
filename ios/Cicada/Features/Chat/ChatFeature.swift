import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation
import Observation

extension AppEnvironment {
    /// 问答对话接口。
    static let chat: any ChatGateway = HTTPChatGateway(client: AppEnvironment.shared.api)
}

/// 「问」功能的生命周期钩子、当前对话状态、历史列表与「就这条记录提问」入口。
@MainActor
@Observable
final class ChatFeature: AppFeature {
    static let shared = ChatFeature()

    /// 当前对话页状态。
    let session: ChatSessionModel
    /// 历史会话列表状态。
    let history: ConversationListModel
    /// 记录详情触发「就这条记录提问」时递增；标签栏据此切到「问」，对话页聚焦输入框。
    private(set) var askRequestId = 0

    private init() {
        let gateway = AppEnvironment.chat
        history = ConversationListModel(gateway: gateway)
        session = ChatSessionModel(gateway: gateway) { [weak history] in
            Task { await history?.refreshIfLoaded() }
        }
    }

    /// 从记录详情点「就这条记录提问」：开一个新对话并预填「关于这条记录 [#id]：」。
    func askAboutRecord(id: String) {
        session.startNewConversation(prefill: ChatDefaults.prefillForRecord(id: id))
        askRequestId += 1
    }

    func didBecomeActive() async {
        guard AppEnvironment.shared.session.isSignedIn else { return }
        if session.conversationId != nil, !session.isStreaming {
            await session.refreshSilently()
        }
    }

    func sessionDidEnd(_ reason: SessionEndReason) async {
        session.reset()
        history.reset()
    }
}
