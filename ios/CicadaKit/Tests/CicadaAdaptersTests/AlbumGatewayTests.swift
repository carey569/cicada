import CicadaApplication
import CicadaDomain
import Foundation
import Testing

@testable import CicadaAdapters

// 相册接口的 JSON 样例：按后端 records/adapters/api/albums.py 的字段写（camelCase、时间是 pydantic 输出的 RFC 3339）。
// 改接口时同步改这里。
extension Samples {
    /// 相册列表的一页（`AlbumPageOut`）：一个有封面，一个没有；整理任务在进行。
    static let albumPage = #"""
        {
          "items": [
            {
              "id": "12",
              "title": "周末去西湖",
              "summary": "周六在西湖边散步，拍了断桥和荷花。",
              "startedAt": "2026-12-12T01:30:00.123456Z",
              "endedAt": "2026-12-13T09:05:00Z",
              "photoCount": 18,
              "coverRecordId": "9001"
            },
            {
              "id": "7",
              "title": "公司年会",
              "summary": "",
              "startedAt": "2026-11-30T10:00:00+08:00",
              "endedAt": "2026-11-30T22:00:00+08:00",
              "photoCount": 0,
              "coverRecordId": null
            }
          ],
          "total": 23,
          "page": 1,
          "pageSize": 20,
          "organizing": true
        }
        """#

    /// 相册详情（`AlbumDetailOut`）：第一张下面折叠了两张重复照片。
    static let albumDetail = #"""
        {
          "id": "12",
          "title": "周末去西湖",
          "summary": "周六在西湖边散步，拍了断桥和荷花。",
          "titleByUser": true,
          "startedAt": "2026-12-12T01:30:00.123456Z",
          "endedAt": "2026-12-13T09:05:00Z",
          "photos": [
            {
              "recordId": "9001",
              "title": "断桥",
              "shotAt": "2026-12-12T01:30:00.123456Z",
              "duplicates": ["9002", "9003"]
            },
            {
              "recordId": "9010",
              "title": "荷花",
              "shotAt": "2026-12-13T09:05:00Z",
              "duplicates": []
            }
          ]
        }
        """#
}

private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
    try APIJSON.makeDecoder().decode(type, from: Data(json.utf8))
}

@Suite("相册 DTO 解码")
struct AlbumDTODecodingTests {
    @Test("列表：封面缩略图用记录的缩略图地址；没有封面时为 nil")
    func page() throws {
        let page = try decode(AlbumPageDTO.self, Samples.albumPage).toDomain()
        #expect(page.total == 23)
        #expect(page.isOrganizing)
        #expect(page.hasMore)
        #expect(page.items.map(\.id) == ["12", "7"])
        let first = page.items[0]
        #expect(first.title == "周末去西湖")
        #expect(first.photoCount == 18)
        #expect(first.coverRecordId == "9001")
        #expect(first.coverThumbnailPath == "/api/v1/records/9001/thumbnail")
        #expect(first.startedAt == RFC3339.date(from: "2026-12-12T01:30:00.123456Z"))
        let second = page.items[1]
        #expect(second.coverThumbnailPath == nil)
        #expect(second.summary.isEmpty)
        #expect(second.endedAt == RFC3339.date(from: "2026-11-30T14:00:00Z"))
    }

    @Test("详情：照片正序，重复照片带缩略图")
    func detail() throws {
        let album = try decode(AlbumDetailDTO.self, Samples.albumDetail).toDomain()
        #expect(album.id == "12")
        #expect(album.isTitleByUser)
        #expect(album.photoCount == 2)
        #expect(album.photos.map(\.recordId) == ["9001", "9010"])
        let first = album.photos[0]
        #expect(first.title == "断桥")
        #expect(first.thumbnailPath == "/api/v1/records/9001/thumbnail")
        #expect(
            first.duplicates == [
                AlbumPhotoRef(recordId: "9002", thumbnailPath: "/api/v1/records/9002/thumbnail"),
                AlbumPhotoRef(recordId: "9003", thumbnailPath: "/api/v1/records/9003/thumbnail"),
            ])
        #expect(album.photos[1].duplicates.isEmpty)
        #expect(album.contains(recordId: "9003"))
    }

    @Test("缺字段时解码失败，不会默默给出空相册")
    func missingField() {
        #expect(throws: DecodingError.self) {
            _ = try decode(AlbumDetailDTO.self, #"{"id": "1", "title": "x", "photos": []}"#)
        }
    }
}

@Suite("相册接口")
struct AlbumsGatewayTests {
    @Test("列表的分页参数")
    func list() async throws {
        let api = TestClient(replying: .ok(Samples.albumPage))
        let gateway = HTTPAlbumsGateway(client: api.client)
        let page = try await gateway.albums(page: 2)
        #expect(page.items.count == 2)
        let url = try #require(api.requests.first?.url)
        #expect(url.path() == "/api/v1/albums")
        #expect(url.query() == "page=2&pageSize=20")
        #expect(api.requests.first?.httpMethod == "GET")
    }

    @Test("整理、详情、改名、移出照片、解散")
    func operations() async throws {
        let api = TestClient { request in
            switch (request.httpMethod ?? "", request.url?.path() ?? "") {
            case ("POST", _): .ok(#"{"queued": false}"#, status: 202)
            case ("DELETE", let path) where path.contains("/photos/"):
                .ok(#"{"removed": ["9001", "9002", "9003"], "albumDeleted": false}"#)
            case ("DELETE", _): .ok(#"{"id": "12", "photos": 3}"#)
            default: .ok(Samples.albumDetail)
            }
        }
        let gateway = HTTPAlbumsGateway(client: api.client)
        #expect(try await gateway.organize() == false)
        #expect(try await gateway.album(id: "12").title == "周末去西湖")
        #expect(try await gateway.rename(albumId: "12", title: "西湖").id == "12")
        let removal = try await gateway.removePhoto(albumId: "12", recordId: "9001")
        #expect(removal == AlbumPhotoRemoval(removedRecordIds: ["9001", "9002", "9003"], isAlbumDeleted: false))
        #expect(try await gateway.dissolve(albumId: "12") == AlbumDissolution(albumId: "12", photoCount: 3))

        let lines = api.requests.map { "\($0.httpMethod ?? "") \($0.url?.path() ?? "")" }
        #expect(
            lines == [
                "POST /api/v1/albums/organize",
                "GET /api/v1/albums/12",
                "PATCH /api/v1/albums/12",
                "DELETE /api/v1/albums/12/photos/9001",
                "DELETE /api/v1/albums/12",
            ])
        #expect(api.body(2)?["title"] as? String == "西湖")
        #expect(
            api.requests.filter { $0.httpMethod != "GET" }.allSatisfy {
                $0.value(forHTTPHeaderField: "X-Cicada-Csrf") == "1"
            })
    }

    @Test("相册不存在：错误码原样抛出")
    func notFound() async throws {
        let api = TestClient(replying: .error(404, "ALBUM_NOT_FOUND"))
        let error = await #expect(throws: APIError.self) {
            _ = try await HTTPAlbumsGateway(client: api.client).album(id: "404")
        }
        #expect(error?.code == "ALBUM_NOT_FOUND")
        #expect(error?.userMessage == "相册不存在或已解散")
    }
}
