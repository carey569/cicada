import CicadaDomain
import Foundation
import Testing

@Suite("对话文本解析：引用与个人信息高亮")
struct ChatTextParsingTests {
    @Test("识别半角、全角和多引用，未知 ID 保持原样")
    func splitCitations() {
        let known: Set<String> = ["12", "34"]
        let parts = ChatTextParsing.splitCitations("见 [#12, #99] 和【#34】以及 [#88]", knownIds: known)
        #expect(
            parts == [
                .text("见 "),
                .citation(recordId: "12"),
                .text(" [#99] 和"),
                .citation(recordId: "34"),
                .text("以及 [#88]"),
            ]
        )
    }

    @Test("Markdown 改写引用链接：跳过行内代码和已有链接")
    func markdownCitationLinks() {
        let known: Set<String> = ["12"]
        let input = "参考 [#12]，但 `[#12]` 和 [说明 [#12]](https://example.com) 不改"
        let output = ChatTextParsing.inlineMarkdownWithCitationLinks(input, knownIds: known)
        #expect(output == "参考 [#12](cicada-record://12)，但 `[#12]` 和 [说明 [#12]](https://example.com) 不改")
        #expect(ChatTextParsing.recordId(from: URL(string: "cicada-record://12")!) == "12")
    }

    @Test("记录正文里的引用 ID：支持半角、全角、多引用并去重")
    func citationIds() {
        let input = "围绕 [#470] 的进度，记下 [#469] 和 [#470, #468]；另外【#469】也算，普通数字 123 不算。"
        #expect(ChatTextParsing.citationIds(in: input) == ["470", "469", "468"])
        #expect(ChatTextParsing.citationIds(in: "没有引用").isEmpty)
    }

    @Test("个人信息高亮：全部出现都标出，重叠时取先出现且更长的")
    func highlightSensitive() {
        let segments = ChatTextParsing.highlightSensitive(
            content: "张三的手机号 13800138000 和张三",
            items: [
                SensitiveItem(text: "张三", kind: "姓名"),
                SensitiveItem(text: "张三的手机号", kind: "姓名+手机"),
                SensitiveItem(text: "13800138000", kind: "手机号"),
            ]
        )
        #expect(
            segments == [
                SensitiveHighlightSegment(start: 0, text: "张三的手机号", kind: "姓名+手机"),
                SensitiveHighlightSegment(start: 6, text: " ", kind: nil),
                SensitiveHighlightSegment(start: 7, text: "13800138000", kind: "手机号"),
                SensitiveHighlightSegment(start: 18, text: " 和", kind: nil),
                SensitiveHighlightSegment(start: 20, text: "张三", kind: "姓名"),
            ]
        )
    }

    @Test("Markdown 块级拆分：标题、代码块、表格、分隔线、多级列表、多行引用与段落")
    func markdownBlocks() {
        let md = """
            ## 总结

            - 第一条
              - 子条目
            1. 编号项
            > 引用第一行
            > 引用第二行

            ---

            | 方案 | 优点 |
            | --- | --- |
            | A | 快 |
            | B | 稳 |

            ```swift
            let x = 1
            ```

            普通段落
            """
        let blocks = ChatTextParsing.parseMarkdownBlocks(md)
        #expect(
            blocks == [
                .heading(level: 2, text: "总结"),
                .bullet(level: 0, text: "第一条"),
                .bullet(level: 1, text: "子条目"),
                .numbered(level: 0, prefix: "1.", text: "编号项"),
                .quote(text: "引用第一行\n引用第二行"),
                .divider,
                .table(headers: ["方案", "优点"], rows: [["A", "快"], ["B", "稳"]]),
                .codeBlock(language: "swift", code: "let x = 1"),
                .paragraph(text: "普通段落"),
            ]
        )
    }

    @Test("OCR 文本：没有表头分隔行的竖线表格、续行与分页标题")
    func ocrTables() {
        let md = """
            【图片文字】
            1. Key 绑定信息
            字段 | 值 | 说明
            key_id | key_2f | —
            external_user_id | NULL（未绑定） | created_via = 'console', prov_key_id =
            (external_ref) | | NULL，非 Provisioning 终端用户签发
            计费 / 状态 | postpaid / active | RPM 6,000、TPM
            | | 上限
            owner; 其控制台用户续行

            【画面描述】
            一张深色背景的表格截图
            """
        let blocks = ChatTextParsing.parseMarkdownBlocks(
            md,
            options: MarkdownParseOptions(infersOCRTables: true)
        )
        #expect(
            blocks == [
                .paragraph(text: "【图片文字】"),
                .numbered(level: 0, prefix: "1.", text: "Key 绑定信息"),
                .table(
                    headers: ["字段", "值", "说明"],
                    rows: [
                        ["key_id", "key_2f", "—"],
                        ["external_user_id", "NULL（未绑定）", "created_via = 'console', prov_key_id ="],
                        ["(external_ref)", "", "NULL，非 Provisioning 终端用户签发"],
                        ["计费 / 状态", "postpaid / active", "RPM 6,000、TPM"],
                        ["", "", "上限"],
                    ]
                ),
                .paragraph(text: "owner; 其控制台用户续行"),
                .paragraph(text: "【画面描述】\n一张深色背景的表格截图"),
            ]
        )
        // 不开 OCR 表格识别时保持普通段落，避免聊天里的竖线文本被误判。
        #expect(
            ChatTextParsing.parseMarkdownBlocks("字段 | 值\nkey_id | 123").isEmpty == false
        )
        if case .table = ChatTextParsing.parseMarkdownBlocks("字段 | 值\nkey_id | 123").last {
            Issue.record("默认解析不应把没有分隔行的竖线文本当成表格")
        }
    }
}

@Suite("对话轮次状态与合并")
struct ChatTurnMergeTests {
    @Test("流式事件归约：思考、文本、工具、确认、引用、提醒、结束；结束后忽略后续事件")
    func reducer() {
        var pending = PendingTurn(localId: "local-1", userText: "明天提醒我")
        pending.apply(.turn(conversationId: "1", turnId: "10"))
        pending.apply(.thinking)
        #expect(pending.isThinking)

        pending.apply(.toolStart(callId: "c1", name: "web_search", label: "正在联网搜索…"))
        pending.apply(
            .approval(
                ApprovalPrompt(
                    callId: "c1",
                    name: "web_search",
                    question: "要发送吗？",
                    content: "张三 感冒",
                    items: [SensitiveItem(text: "张三", kind: "姓名")],
                    note: "",
                    timeoutSeconds: 120
                )
            )
        )
        pending.apply(.approvalEnd(callId: "c1", outcome: .allowed))
        pending.apply(.toolEnd(callId: "c1", name: "web_search", ok: true))
        pending.apply(.text(delta: "好的"))
        #expect(!pending.isThinking)
        #expect(pending.text == "好的")
        #expect(pending.tools.first?.ok == true)
        #expect(pending.approvals.first?.outcome == .allowed)

        let citation = CitationItem(
            recordId: "5",
            kind: .text,
            title: "记录",
            snippet: "片段",
            createdAt: Date(timeIntervalSince1970: 1_800_000_000)
        )
        pending.apply(.citation(citation))
        pending.apply(.citation(citation))
        #expect(pending.citations.count == 1)

        pending.apply(.done(messageId: "99", usage: ChatUsage(inputTokens: 10, cacheHitTokens: 5, outputTokens: 20)))
        #expect(pending.status == .done)

        // 结束后忽略文本增量
        pending.apply(.text(delta: "多余"))
        #expect(pending.text == "好的")
    }

    @Test("合并服务端轮次与本地轮次：running 或取消无文字时保留本地，已完成时以服务端为准")
    func mergeTurns() {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        var pending = PendingTurn(localId: "local-1", userText: "问")
        pending.apply(.turn(conversationId: "1", turnId: "10"))
        pending.apply(.text(delta: "已收到的文字"))
        pending.finish(status: .stopped)

        let cancelledEmpty = ChatTurn(
            id: "10",
            status: .cancelled,
            userText: "问",
            answer: "",
            citations: [],
            reminders: [],
            error: nil,
            startedAt: now,
            pendingApprovals: []
        )
        let mergedStopped = DisplayTurn.merge(serverTurns: [cancelledEmpty], pending: pending, errorMessages: [:])
        #expect(mergedStopped.count == 1)
        #expect(mergedStopped[0].id == "local-1")
        #expect(mergedStopped[0].text == "已收到的文字")

        let completed = ChatTurn(
            id: "10",
            status: .completed,
            userText: "问",
            answer: "服务端最终答案",
            citations: [],
            reminders: [],
            error: nil,
            startedAt: now,
            pendingApprovals: []
        )
        let mergedDone = DisplayTurn.merge(serverTurns: [completed], pending: pending, errorMessages: [:])
        #expect(mergedDone.count == 1)
        #expect(mergedDone[0].id == "10")
        #expect(mergedDone[0].text == "服务端最终答案")
    }
}
