import Foundation

/// 相册网格里的一格。
public struct AlbumTile: Sendable, Equatable, Identifiable {
    /// 这一格是什么。
    public enum Role: Sendable, Equatable {
        /// 显示的照片；`duplicateCount` 是折叠在它下面的重复照片数，`isExpanded` 表示已经展开。
        case photo(duplicateCount: Int, isExpanded: Bool)
        /// 展开后的重复照片：属于哪张（记录 ID），是第几张（从 1 开始）。
        case duplicate(of: String, index: Int)
    }

    /// 照片记录的 ID（格子的标识）。
    public let recordId: String
    /// 缩略图地址。
    public let thumbnailPath: String
    /// 读屏用的说明：照片是记录标题，重复照片是「「标题」的相似照片 N」。
    public let label: String
    /// 这一格是什么。
    public let role: Role

    /// 创建。
    public init(recordId: String, thumbnailPath: String, label: String, role: Role) {
        self.recordId = recordId
        self.thumbnailPath = thumbnailPath
        self.label = label
        self.role = role
    }

    /// 记录 ID。
    public var id: String { recordId }

    /// 是不是展开出来的重复照片。
    public var isDuplicate: Bool {
        if case .duplicate = role { return true }
        return false
    }

    /// 折叠在下面的重复照片数（重复照片自己是 0）。
    public var duplicateCount: Int {
        if case .photo(let count, _) = role { return count }
        return 0
    }
}

/// 相册的三列网格（和网页版 `AlbumPhotoGrid` 一致）：重复的照片折叠在最早那张下面，显示「+N」，
/// 展开后紧跟在它后面。
public enum AlbumGrid {
    /// 列数。
    public static let columns = 3

    /// 按展开状态排出网格。
    ///
    /// - Parameters:
    ///   - photos: 相册里的照片（服务器已经折叠好重复的）。
    ///   - expanded: 展开了的照片（记录 ID）。
    /// - Returns: 格子；同一个记录 ID 只出现一次（数据有重复时保留先出现的）。
    public static func tiles(for photos: [AlbumPhoto], expanded: Set<String>) -> [AlbumTile] {
        var result: [AlbumTile] = []
        var seen: Set<String> = []
        for photo in photos where seen.insert(photo.recordId).inserted {
            let isExpanded = expanded.contains(photo.recordId) && !photo.duplicates.isEmpty
            result.append(
                AlbumTile(
                    recordId: photo.recordId,
                    thumbnailPath: photo.thumbnailPath,
                    label: photo.title,
                    role: .photo(duplicateCount: photo.duplicates.count, isExpanded: isExpanded)
                )
            )
            guard isExpanded else { continue }
            for (offset, duplicate) in photo.duplicates.enumerated() where seen.insert(duplicate.recordId).inserted {
                result.append(
                    AlbumTile(
                        recordId: duplicate.recordId,
                        thumbnailPath: duplicate.thumbnailPath,
                        label: "「\(photo.title)」的相似照片 \(offset + 1)",
                        role: .duplicate(of: photo.recordId, index: offset + 1)
                    )
                )
            }
        }
        return result
    }

    /// 展开或收起一张照片下面的重复照片。
    public static func toggling(_ recordId: String, in expanded: Set<String>) -> Set<String> {
        var next = expanded
        if next.remove(recordId) == nil {
            next.insert(recordId)
        }
        return next
    }
}
