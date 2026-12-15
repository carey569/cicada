import CicadaApplication
import CicadaDomain
import Foundation

// 相册接口的 DTO（后端 records/adapters/api/albums.py），以及到领域模型的转换。
// 缩略图地址用记录的 `/records/{id}/thumbnail`（和网页版一致）。

/// 相册列表的一项（`AlbumSummaryOut`）。
public struct AlbumSummaryDTO: Decodable, Sendable {
    public let id: String
    public let title: String
    public let summary: String
    public let startedAt: Date
    public let endedAt: Date
    public let photoCount: Int
    public let coverRecordId: String?

    /// 转成领域模型。
    public func toDomain() -> AlbumSummary {
        AlbumSummary(
            id: id,
            title: title,
            summary: summary,
            startedAt: startedAt,
            endedAt: endedAt,
            photoCount: photoCount,
            coverRecordId: coverRecordId,
            coverThumbnailPath: coverRecordId.map { RecordPaths.thumbnail(recordId: $0) }
        )
    }
}

/// 一页相册（`AlbumPageOut`）。
public struct AlbumPageDTO: Decodable, Sendable {
    public let items: [AlbumSummaryDTO]
    public let total: Int
    public let page: Int
    public let pageSize: Int
    public let organizing: Bool

    /// 转成领域模型。
    public func toDomain() -> AlbumPage {
        AlbumPage(
            items: items.map { $0.toDomain() },
            total: total,
            page: page,
            pageSize: pageSize,
            isOrganizing: organizing
        )
    }
}

/// 相册里显示的一张照片（`AlbumPhotoOut`）。
public struct AlbumPhotoDTO: Decodable, Sendable {
    public let recordId: String
    public let title: String
    public let shotAt: Date
    public let duplicates: [String]

    /// 转成领域模型。
    public func toDomain() -> AlbumPhoto {
        AlbumPhoto(
            recordId: recordId,
            title: title,
            shotAt: shotAt,
            thumbnailPath: RecordPaths.thumbnail(recordId: recordId),
            duplicates: duplicates.map {
                AlbumPhotoRef(recordId: $0, thumbnailPath: RecordPaths.thumbnail(recordId: $0))
            }
        )
    }
}

/// 相册详情（`AlbumDetailOut`）。
public struct AlbumDetailDTO: Decodable, Sendable {
    public let id: String
    public let title: String
    public let summary: String
    public let titleByUser: Bool
    public let startedAt: Date
    public let endedAt: Date
    public let photos: [AlbumPhotoDTO]

    /// 转成领域模型。
    public func toDomain() -> AlbumDetail {
        AlbumDetail(
            id: id,
            title: title,
            summary: summary,
            isTitleByUser: titleByUser,
            startedAt: startedAt,
            endedAt: endedAt,
            photos: photos.map { $0.toDomain() }
        )
    }
}

/// 现在整理的结果（`OrganizeOut`）。
struct AlbumOrganizeDTO: Decodable {
    let queued: Bool
}

/// 移出照片的结果（`RemovePhotoOut`）。
struct AlbumPhotoRemovalDTO: Decodable {
    let removed: [String]
    let albumDeleted: Bool
}

/// 解散的结果（`DissolveAlbumOut`）。
struct AlbumDissolutionDTO: Decodable {
    let id: String
    let photos: Int
}

/// 改名的请求体（`RenameAlbumIn`）。
struct AlbumRenameBody: Encodable {
    let title: String
}
