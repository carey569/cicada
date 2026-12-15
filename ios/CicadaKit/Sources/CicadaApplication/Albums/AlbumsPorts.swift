import CicadaDomain
import Foundation

/// 相册接口（`/albums`）。
public protocol AlbumsGateway: Sendable {
    /// 相册列表的一页（`GET /albums`），按结束时间倒序；另带整理任务是否在进行。
    func albums(page: Int, pageSize: Int) async throws -> AlbumPage

    /// 现在整理照片（`POST /albums/organize`）。
    ///
    /// - Returns: true 表示新排上了整理任务；false 表示已经有整理任务在排队或执行。
    func organize() async throws -> Bool

    /// 相册详情（`GET /albums/{id}`）：照片按拍摄时间正序，重复的折叠。
    func album(id: String) async throws -> AlbumDetail

    /// 改名（`PATCH /albums/{id}`，1–30 字）；之后自动整理不再改标题。
    func rename(albumId: String, title: String) async throws -> AlbumDetail

    /// 解散（`DELETE /albums/{id}`）：照片留在库里，以后不再自动归组。
    func dissolve(albumId: String) async throws -> AlbumDissolution

    /// 把一张照片移出相册（`DELETE /albums/{id}/photos/{recordId}`），连同折叠在它下面的重复照片。
    func removePhoto(albumId: String, recordId: String) async throws -> AlbumPhotoRemoval
}

extension AlbumsGateway {
    /// 相册列表的一页，每页默认个数。
    public func albums(page: Int) async throws -> AlbumPage {
        try await albums(page: page, pageSize: AlbumPage.defaultPageSize)
    }
}
