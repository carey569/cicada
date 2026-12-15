import CicadaApplication
import CicadaDomain
import Foundation

/// 用 HTTP 实现的相册接口。
public struct HTTPAlbumsGateway: AlbumsGateway {
    private let client: APIClient

    /// 创建。
    public init(client: APIClient) {
        self.client = client
    }

    public func albums(page: Int, pageSize: Int) async throws -> AlbumPage {
        var query = APIQuery()
        query.add("page", page)
        query.add("pageSize", pageSize)
        return try await client.send(.get("/api/v1/albums", query: query), as: AlbumPageDTO.self).toDomain()
    }

    public func organize() async throws -> Bool {
        try await client.send(.post("/api/v1/albums/organize"), as: AlbumOrganizeDTO.self).queued
    }

    public func album(id: String) async throws -> AlbumDetail {
        try await client.send(.get(Self.path(id)), as: AlbumDetailDTO.self).toDomain()
    }

    public func rename(albumId: String, title: String) async throws -> AlbumDetail {
        let request = try APIRequest.patch(Self.path(albumId), json: AlbumRenameBody(title: title))
        return try await client.send(request, as: AlbumDetailDTO.self).toDomain()
    }

    public func dissolve(albumId: String) async throws -> AlbumDissolution {
        let result = try await client.send(.delete(Self.path(albumId)), as: AlbumDissolutionDTO.self)
        return AlbumDissolution(albumId: result.id, photoCount: result.photos)
    }

    public func removePhoto(albumId: String, recordId: String) async throws -> AlbumPhotoRemoval {
        let path = "\(Self.path(albumId))/photos/\(APIPath.segment(recordId))"
        let result = try await client.send(.delete(path), as: AlbumPhotoRemovalDTO.self)
        return AlbumPhotoRemoval(removedRecordIds: result.removed, isAlbumDeleted: result.albumDeleted)
    }

    private static func path(_ id: String) -> String {
        "/api/v1/albums/\(APIPath.segment(id))"
    }
}
