import Foundation

/// 相册列表的一项。照片每天夜里按「同一件事」自动归成相册，也可以手动「现在整理」。
public struct AlbumSummary: Sendable, Equatable, Identifiable {
    /// 相册 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 简介。
    public let summary: String
    /// 最早一张照片的拍摄时间。
    public let startedAt: Date
    /// 最晚一张照片的拍摄时间。
    public let endedAt: Date
    /// 照片数（不含折叠的重复照片）。
    public let photoCount: Int
    /// 封面（最早一张照片）的记录 ID。
    public let coverRecordId: String?
    /// 封面缩略图的地址（服务器根路径下）。
    public let coverThumbnailPath: String?

    /// 创建。
    public init(
        id: String,
        title: String,
        summary: String,
        startedAt: Date,
        endedAt: Date,
        photoCount: Int,
        coverRecordId: String?,
        coverThumbnailPath: String?
    ) {
        self.id = id
        self.title = title
        self.summary = summary
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.photoCount = photoCount
        self.coverRecordId = coverRecordId
        self.coverThumbnailPath = coverThumbnailPath
    }
}

/// 相册列表的一页。
public struct AlbumPage: Sendable, Equatable {
    /// 默认每页几个。
    public static let defaultPageSize = 20

    /// 这一页的相册（按结束时间倒序）。
    public let items: [AlbumSummary]
    /// 总数。
    public let total: Int
    /// 页码，从 1 开始。
    public let page: Int
    /// 每页几个。
    public let pageSize: Int
    /// 整理任务在排队或执行（列表要定时刷新）。
    public let isOrganizing: Bool

    /// 创建。
    public init(items: [AlbumSummary], total: Int, page: Int, pageSize: Int, isOrganizing: Bool) {
        self.items = items
        self.total = total
        self.page = page
        self.pageSize = pageSize
        self.isOrganizing = isOrganizing
    }

    /// 后面还有没有下一页。
    public var hasMore: Bool { page * pageSize < total }
}

/// 相册里的一张照片的引用（重复照片只有这些）。
public struct AlbumPhotoRef: Sendable, Equatable, Identifiable {
    /// 照片记录的 ID。
    public let recordId: String
    /// 缩略图地址。
    public let thumbnailPath: String

    /// 创建。
    public init(recordId: String, thumbnailPath: String) {
        self.recordId = recordId
        self.thumbnailPath = thumbnailPath
    }

    /// 记录 ID。
    public var id: String { recordId }
}

/// 相册里显示的一张照片，和折叠在它下面的重复照片。
public struct AlbumPhoto: Sendable, Equatable, Identifiable {
    /// 照片记录的 ID。
    public let recordId: String
    /// 记录标题。
    public let title: String
    /// 拍摄时间（没有时是记下的时间）。
    public let shotAt: Date
    /// 缩略图地址。
    public let thumbnailPath: String
    /// 折叠在这张下面的重复照片。
    public let duplicates: [AlbumPhotoRef]

    /// 创建。
    public init(recordId: String, title: String, shotAt: Date, thumbnailPath: String, duplicates: [AlbumPhotoRef]) {
        self.recordId = recordId
        self.title = title
        self.shotAt = shotAt
        self.thumbnailPath = thumbnailPath
        self.duplicates = duplicates
    }

    /// 记录 ID。
    public var id: String { recordId }
}

/// 相册详情。
public struct AlbumDetail: Sendable, Equatable, Identifiable {
    /// 相册 ID。
    public let id: String
    /// 标题。
    public let title: String
    /// 简介。
    public let summary: String
    /// 用户改过名（之后自动整理不再改标题）。
    public let isTitleByUser: Bool
    /// 最早一张的拍摄时间。
    public let startedAt: Date
    /// 最晚一张的拍摄时间。
    public let endedAt: Date
    /// 照片，按拍摄时间正序。
    public let photos: [AlbumPhoto]

    /// 创建。
    public init(
        id: String,
        title: String,
        summary: String,
        isTitleByUser: Bool,
        startedAt: Date,
        endedAt: Date,
        photos: [AlbumPhoto]
    ) {
        self.id = id
        self.title = title
        self.summary = summary
        self.isTitleByUser = isTitleByUser
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.photos = photos
    }

    /// 照片数（不含折叠的重复照片，和网页版一致）。
    public var photoCount: Int { photos.count }

    /// 含不含这张照片（含折叠的重复照片）。
    public func contains(recordId: String) -> Bool {
        photos.contains { $0.recordId == recordId || $0.duplicates.contains { $0.recordId == recordId } }
    }
}

/// 移出照片的结果。
public struct AlbumPhotoRemoval: Sendable, Equatable {
    /// 移出的照片（含折叠在它下面的重复照片）。
    public let removedRecordIds: [String]
    /// 相册空了，已经删除。
    public let isAlbumDeleted: Bool

    /// 创建。
    public init(removedRecordIds: [String], isAlbumDeleted: Bool) {
        self.removedRecordIds = removedRecordIds
        self.isAlbumDeleted = isAlbumDeleted
    }

    /// 给用户的提示（和网页版一致）。
    public var message: String {
        if isAlbumDeleted { return "照片都移出了，相册已删除" }
        return removedRecordIds.count > 1 ? "已移出 \(removedRecordIds.count) 张（含相似照片）" : "已移出"
    }
}

/// 解散相册的结果。
public struct AlbumDissolution: Sendable, Equatable {
    /// 相册 ID。
    public let albumId: String
    /// 移出的照片数（含重复）。
    public let photoCount: Int

    /// 创建。
    public init(albumId: String, photoCount: Int) {
        self.albumId = albumId
        self.photoCount = photoCount
    }
}

/// 相册的时间范围（和网页版 `formatAlbumSpan` 一致）。
public enum AlbumSpan {
    /// 同一天写一天（`12月1日`），跨天写 `12月1日 – 12月3日`；今天、昨天写「今天」「昨天」；不是今年的带年份。
    public static func text(start: Date, end: Date, now: Date = Date(), in timeZone: TimeZone) -> String {
        let first = day(start, now: now, in: timeZone)
        guard DisplayDate.dayKey(start, in: timeZone) != DisplayDate.dayKey(end, in: timeZone) else { return first }
        return "\(first) – \(day(end, now: now, in: timeZone))"
    }

    /// 某天：今天、昨天、`12月1日`、`2025年12月1日`。
    static func day(_ date: Date, now: Date, in timeZone: TimeZone) -> String {
        switch DisplayDate.dayDifference(date, from: now, in: timeZone) {
        case 0: "今天"
        case -1: "昨天"
        default: DisplayDate.date(date, now: now, in: timeZone)
        }
    }
}
