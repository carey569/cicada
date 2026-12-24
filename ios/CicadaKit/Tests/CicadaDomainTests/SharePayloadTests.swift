import CicadaDomain
import Foundation
import Testing

@Suite("分享文本与链接规则")
struct ShareTextComposerTests {
    @Test("只接受 http 和 https 且带主机名的链接")
    func webURLCheck() {
        #expect(ShareTextComposer.isWebURL(URL(string: "https://example.com/a?b=1")!))
        #expect(ShareTextComposer.isWebURL(URL(string: "HTTP://example.org")!))
        #expect(!ShareTextComposer.isWebURL(URL(string: "file:///tmp/a.pdf")!))
        #expect(!ShareTextComposer.isWebURL(URL(string: "mailto:hi@example.com")!))
        #expect(!ShareTextComposer.isWebURL(URL(string: "https://")!))
    }

    @Test("拼装链接和附言：无附言只发链接，有附言换行拼接")
    func composeLink() {
        #expect(ShareTextComposer.composeLink(url: "  https://example.com/p  ", note: "   ") == "https://example.com/p")
        #expect(
            ShareTextComposer.composeLink(url: "https://example.com/p", note: " 很有启发 ")
                == "https://example.com/p\n很有启发"
        )
    }

    @Test("清理纯文本：空白返回 nil")
    func composeText() {
        #expect(ShareTextComposer.composeText(" \n\t ") == nil)
        #expect(ShareTextComposer.composeText("  记一条想法\n ") == "记一条想法")
    }
}

@Suite("分享文件过滤规则")
struct ShareFileSupportTests {
    private struct Item: Equatable {
        let name: String
        let mime: String?
        let size: Int64?
    }

    @Test("按 MIME 或扩展名识别支持的类型")
    func supportedTypes() {
        #expect(ShareFileSupport.isSupported(fileName: "photo.heic", mimeType: "image/heic"))
        #expect(ShareFileSupport.isSupported(fileName: "voice.m4a", mimeType: "audio/mp4"))
        #expect(ShareFileSupport.isSupported(fileName: "doc.pdf", mimeType: "application/pdf"))
        #expect(ShareFileSupport.isSupported(fileName: "notes.md", mimeType: "application/octet-stream"))
        #expect(ShareFileSupport.isSupported(fileName: "report.docx", mimeType: nil))
        #expect(!ShareFileSupport.isSupported(fileName: "movie.mp4", mimeType: "video/mp4"))
        #expect(!ShareFileSupport.isSupported(fileName: "archive.zip", mimeType: "application/zip"))
    }

    @Test("同时过滤不支持类型、超过 50 MB 和超过 20 个并生成准确提示")
    func batchSelection() {
        let tooBig = CaptureLimits.maxFileBytes + 1
        var items: [Item] = [
            Item(name: "clip.mp4", mime: "video/mp4", size: 1000),
            Item(name: "huge.pdf", mime: "application/pdf", size: tooBig),
        ]
        for index in 1...22 {
            items.append(Item(name: "pic-\(index).jpg", mime: "image/jpeg", size: 1024))
        }

        let result = ShareFileSupport.select(items, fileName: \.name, mimeType: \.mime, size: \.size)
        #expect(result.kept.count == 20)
        #expect(result.unsupportedCount == 1)
        #expect(result.tooLargeCount == 1)
        #expect(result.droppedCount == 2)
        #expect(
            result.notices == [
                "1 个不支持的文件已跳过",
                "1 个文件超过 50 MB，已跳过",
                "一次最多保存 20 个，已保留前 20 个",
            ]
        )
    }

    @Test("单个不支持文件时给出具体支持范围提示")
    func singleUnsupportedNotice() {
        let result = ShareFileSupport.select(
            [Item(name: "clip.mov", mime: "video/quicktime", size: 100)],
            fileName: \.name,
            mimeType: \.mime,
            size: \.size
        )
        #expect(result.kept.isEmpty)
        #expect(result.notices == ["暂不支持这类文件（支持图片、音频、PDF、DOCX、TXT、Markdown）"])
    }
}
