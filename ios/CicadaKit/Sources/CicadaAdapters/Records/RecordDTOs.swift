import CicadaApplication
import CicadaDomain
import Foundation

// 记录接口的 DTO（后端 records/adapters/api/schemas.py），以及到领域模型的转换。
// 「记」上传文件、新建记录返回的也是 `RecordOut`，用 ``RecordDTO`` 解码后 `toDomain()`。

/// 记录视图（`RecordOut`；搜索结果 `SearchItemOut` 多一个 `match`）。
public struct RecordDTO: Decodable, Sendable {
    public let id: String
    public let kind: String
    public let origin: String
    public let rawText: String
    public let note: String
    public let sourceUrl: String?
    public let file: FileDTO?
    public let title: String?
    public let summary: String?
    public let tags: [String]
    public let status: String
    public let warnings: [String]
    public let error: FailureDTO?
    public let retryable: Bool
    public let reminders: [LinkedReminderDTO]
    public let reminderSuggestions: [SuggestionDTO]
    public let capturedAt: Date
    public let createdAt: Date?
    public let processedAt: Date?
    public let takenAt: Date?
    public let album: AlbumLinkDTO?
    public let match: MatchDTO?

    /// 原文件（`FileOut`）。
    public struct FileDTO: Decodable, Sendable {
        public let name: String?
        public let mime: String
        public let size: Int
        public let url: String
    }

    /// 失败原因（`ErrorOut`）。
    public struct FailureDTO: Decodable, Sendable {
        public let code: String
        public let message: String
    }

    /// 由记录创建的提醒（`LinkedReminderOut`）。
    public struct LinkedReminderDTO: Decodable, Sendable {
        public let reminderId: String
        public let title: String
        public let status: String?
        public let fireAt: Date
        public let nextFireAt: Date?
        public let rrule: String?
        public let auto: Bool
    }

    /// 提醒建议（`ReminderSuggestionOut`）。
    public struct SuggestionDTO: Decodable, Sendable {
        public let id: String
        public let title: String
        public let fireAt: Date
        public let rrule: String?
        public let nextFireAt: Date?
        public let note: String
        public let confidence: Double
        public let evidence: String
        public let reason: String?
        public let accepted: Bool
        public let reminderId: String?
    }

    /// 所在相册（`AlbumLinkOut`）。
    public struct AlbumLinkDTO: Decodable, Sendable {
        public let id: String
        public let title: String
    }

    /// 搜索命中（`MatchOut`）；`highlights` 是 `[start, end)` 的数组。
    public struct MatchDTO: Decodable, Sendable {
        public let snippet: String
        public let highlights: [[Int]]
    }

    /// 转成领域模型。
    public func toDomain() -> RecordItem {
        let recordKind = RecordKind(rawValue: kind) ?? .file
        return RecordItem(
            id: id,
            kind: recordKind,
            origin: RecordOrigin(rawValue: origin) ?? .capture,
            rawText: rawText,
            note: note,
            sourceURL: sourceUrl,
            file: file.map { RecordPaths.file($0, recordId: id, kind: recordKind) },
            title: title,
            summary: summary,
            tags: tags,
            status: RecordStatus(rawValue: status) ?? .pending,
            warnings: warnings.map(RecordWarning.init(code:)),
            failure: error.map { RecordFailure(code: $0.code, message: $0.message) },
            isRetryable: retryable,
            reminders: reminders.map {
                LinkedReminder(
                    id: $0.reminderId,
                    title: $0.title,
                    state: $0.status.flatMap(ReminderState.init(rawValue:)),
                    fireAt: $0.fireAt,
                    nextFireAt: $0.nextFireAt,
                    rrule: $0.rrule,
                    isAutomatic: $0.auto
                )
            },
            reminderSuggestions: reminderSuggestions.map {
                ReminderSuggestion(
                    id: $0.id,
                    title: $0.title,
                    fireAt: $0.fireAt,
                    rrule: $0.rrule,
                    nextFireAt: $0.nextFireAt,
                    note: $0.note,
                    confidence: $0.confidence,
                    evidence: $0.evidence,
                    reason: $0.reason,
                    isAccepted: $0.accepted,
                    reminderId: $0.reminderId
                )
            },
            capturedAt: capturedAt,
            createdAt: createdAt,
            processedAt: processedAt,
            takenAt: takenAt,
            album: album.map { AlbumLink(id: $0.id, title: $0.title) },
            match: match.map { match in
                SearchMatch(
                    snippet: match.snippet,
                    highlights: match.highlights.compactMap { pair in
                        guard pair.count == 2, pair[0] <= pair[1] else { return nil }
                        return pair[0]..<pair[1]
                    }
                )
            }
        )
    }
}

/// 记录的各种地址。
public enum RecordPaths {
    /// 服务器能转成 JPEG 预览、显示时用预览的图片类型。
    static let previewMimeTypes: Set<String> = ["image/heic", "image/heif"]

    /// 原文件。
    public static func file(recordId: String) -> String {
        "/api/v1/records/\(APIPath.segment(recordId))/file"
    }

    /// 图片的缩略图（长边 480 像素的 JPEG，服务器给的缓存期是 7 天）。
    public static func thumbnail(recordId: String) -> String {
        "/api/v1/records/\(APIPath.segment(recordId))/thumbnail"
    }

    /// 图片的预览（长边 2048 像素的 JPEG）。
    public static func preview(recordId: String) -> String {
        "/api/v1/records/\(APIPath.segment(recordId))/preview"
    }

    static func file(_ dto: RecordDTO.FileDTO, recordId: String, kind: RecordKind) -> RecordFile {
        let download = APIPath.normalize(dto.url)
        let isImage = kind == .image
        let usesPreview = isImage && previewMimeTypes.contains(dto.mime.lowercased())
        return RecordFile(
            name: dto.name,
            mimeType: dto.mime,
            byteCount: dto.size,
            downloadPath: download,
            displayPath: usesPreview ? preview(recordId: recordId) : download,
            thumbnailPath: isImage ? thumbnail(recordId: recordId) : nil
        )
    }
}

/// 列表或搜索结果的一页（`RecordPageOut` / `SearchPageOut`）。
public struct RecordPageDTO: Decodable, Sendable {
    public let items: [RecordDTO]
    public let total: Int
    public let page: Int
    public let pageSize: Int
    public let degraded: [String]?

    /// 转成领域模型。
    public func toDomain() -> RecordPage {
        RecordPage(
            items: items.map { $0.toDomain() },
            total: total,
            page: page,
            pageSize: pageSize,
            degraded: degraded ?? []
        )
    }
}

/// 记录详情（`RecordDetailOut`）：记录视图 + 一段正文 + `extras`。
public struct RecordDetailDTO: Decodable, Sendable {
    public let record: RecordDTO
    public let content: String
    public let contentOffset: Int
    public let contentTotalChars: Int
    public let contentNextOffset: Int?
    public let extras: ExtrasDTO?

    private enum CodingKeys: String, CodingKey {
        case content, contentOffset, contentTotalChars, contentNextOffset, extras
    }

    public init(from decoder: any Decoder) throws {
        record = try RecordDTO(from: decoder)
        let container = try decoder.container(keyedBy: CodingKeys.self)
        content = try container.decode(String.self, forKey: .content)
        contentOffset = try container.decode(Int.self, forKey: .contentOffset)
        contentTotalChars = try container.decode(Int.self, forKey: .contentTotalChars)
        contentNextOffset = try container.decodeIfPresent(Int.self, forKey: .contentNextOffset)
        extras = container.lenient(ExtrasDTO.self, forKey: .extras)
    }

    /// 转成领域模型。
    public func toDomain() -> RecordDetail {
        RecordDetail(
            record: record.toDomain(),
            content: RecordContent(
                text: content,
                offset: contentOffset,
                totalCount: contentTotalChars,
                nextOffset: contentNextOffset
            ),
            extras: extras?.toDomain() ?? .empty
        )
    }
}

/// 记录的 `extras`：服务器的自由结构，每一部分都宽松解码，认不出的跳过。
public struct ExtrasDTO: Decodable, Sendable {
    let audio: AudioDTO?
    let web: WebDTO?
    let pages: [PageDTO]?
    let image: ImageDTO?

    private enum CodingKeys: String, CodingKey {
        case audio, web, pages, image
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        audio = container.lenient(AudioDTO.self, forKey: .audio)
        web = container.lenient(WebDTO.self, forKey: .web)
        pages = container.lenient([PageDTO].self, forKey: .pages)
        image = container.lenient(ImageDTO.self, forKey: .image)
    }

    func toDomain() -> RecordExtras {
        RecordExtras(
            audio: audio.map { AudioTranscript(durationMs: $0.durationMs, utterances: $0.utterances) },
            web: web?.toDomain(),
            pages: (pages ?? []).map {
                PDFPageInfo(
                    page: $0.page,
                    charStart: $0.charStart,
                    charEnd: $0.charEnd,
                    isOCR: $0.ocr ?? false,
                    isSkipped: $0.skipped ?? false
                )
            },
            image: image.map { ImageInfo(imageType: $0.imageType) }
        )
    }

    struct AudioDTO: Decodable, Sendable {
        let durationMs: Int?
        let utterances: [Utterance]

        private enum CodingKeys: String, CodingKey {
            case durationMs, utterances
        }

        private struct UtteranceDTO: Decodable {
            let startMs: Int
            let endMs: Int
            let text: String
        }

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            durationMs = container.lenient(Int.self, forKey: .durationMs)
            utterances = (container.lenient([UtteranceDTO].self, forKey: .utterances) ?? []).map {
                Utterance(startMs: $0.startMs, endMs: $0.endMs, text: $0.text)
            }
        }
    }

    struct WebDTO: Decodable, Sendable {
        let finalUrl: String?
        let title: String?
        let siteName: String?
        let author: String?
        let publishedAt: String?
        let canonicalUrl: String?
        let error: String?
        let file: FileDTO?

        struct FileDTO: Decodable, Sendable {
            let name: String?
            let mime: String?
            let size: Int?

            private enum CodingKeys: String, CodingKey {
                case name, mime, size
            }

            init(from decoder: any Decoder) throws {
                let container = try decoder.container(keyedBy: CodingKeys.self)
                name = container.lenient(String.self, forKey: .name)
                mime = container.lenient(String.self, forKey: .mime)
                size = container.lenient(Int.self, forKey: .size)
            }
        }

        private enum CodingKeys: String, CodingKey {
            case finalUrl, title, siteName, author, publishedAt, canonicalUrl, error, file
        }

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            finalUrl = container.lenient(String.self, forKey: .finalUrl)
            title = container.lenient(String.self, forKey: .title)
            siteName = container.lenient(String.self, forKey: .siteName)
            author = container.lenient(String.self, forKey: .author)
            publishedAt = container.lenient(String.self, forKey: .publishedAt)
            canonicalUrl = container.lenient(String.self, forKey: .canonicalUrl)
            error = container.lenient(String.self, forKey: .error)
            file = container.lenient(FileDTO.self, forKey: .file)
        }

        func toDomain() -> WebPageInfo {
            WebPageInfo(
                finalURL: finalUrl,
                title: title,
                siteName: siteName,
                author: author,
                publishedAt: publishedAt,
                canonicalURL: canonicalUrl,
                error: error,
                file: file.map { WebFileInfo(name: $0.name, mimeType: $0.mime, byteCount: $0.size) }
            )
        }
    }

    struct PageDTO: Decodable, Sendable {
        let page: Int
        let charStart: Int
        let charEnd: Int
        let ocr: Bool?
        let skipped: Bool?
    }

    struct ImageDTO: Decodable, Sendable {
        let imageType: String?
    }
}

/// 删除结果（`DeleteRecordOut`）。
struct RecordDeletionDTO: Decodable {
    let remindersCancelled: Int
    let remindersKept: Int
}

/// `PATCH /records/{id}` 的请求体（`UpdateRecordIn`）；nil 的字段不发。
struct RecordUpdateBody: Encodable {
    let title: String?
    let tags: [String]?
}
