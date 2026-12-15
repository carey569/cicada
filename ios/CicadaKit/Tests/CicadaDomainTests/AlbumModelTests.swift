import CicadaDomain
import Foundation
import Testing

private let shot = Date(timeIntervalSince1970: 1_800_000_000)

private func photo(_ id: String, title: String? = nil, duplicates: [String] = []) -> AlbumPhoto {
    AlbumPhoto(
        recordId: id,
        title: title ?? "照片\(id)",
        shotAt: shot,
        thumbnailPath: "/t/\(id)",
        duplicates: duplicates.map { AlbumPhotoRef(recordId: $0, thumbnailPath: "/t/\($0)") }
    )
}

private func moment(_ text: String) throws -> Date {
    try #require(try? Date.ISO8601FormatStyle(timeZoneSeparator: .colon).parse(text))
}

@Suite("相册网格：重复照片折叠")
struct AlbumGridTests {
    private let photos = [photo("1", duplicates: ["11", "12"]), photo("2"), photo("3", duplicates: ["31"])]

    @Test("默认全部折叠，显示 +N")
    func folded() {
        let tiles = AlbumGrid.tiles(for: photos, expanded: [])
        #expect(tiles.map(\.recordId) == ["1", "2", "3"])
        #expect(tiles.map(\.duplicateCount) == [2, 0, 1])
        #expect(tiles[0].role == .photo(duplicateCount: 2, isExpanded: false))
        #expect(tiles.allSatisfy { !$0.isDuplicate })
        #expect(tiles[1].label == "照片2")
        #expect(tiles[1].thumbnailPath == "/t/2")
    }

    @Test("展开后重复照片紧跟在它后面")
    func expanded() {
        let tiles = AlbumGrid.tiles(for: photos, expanded: ["1"])
        #expect(tiles.map(\.recordId) == ["1", "11", "12", "2", "3"])
        #expect(tiles[0].role == .photo(duplicateCount: 2, isExpanded: true))
        #expect(tiles[1].role == .duplicate(of: "1", index: 1))
        #expect(tiles[2].role == .duplicate(of: "1", index: 2))
        #expect(tiles[2].label == "「照片1」的相似照片 2")
        #expect(tiles[2].isDuplicate)
        #expect(tiles[2].duplicateCount == 0)
    }

    @Test("没有重复照片的展开无效；同一个 ID 只出现一次")
    func edgeCases() {
        #expect(AlbumGrid.tiles(for: photos, expanded: ["2"])[1].role == .photo(duplicateCount: 0, isExpanded: false))
        let messy = [photo("1", duplicates: ["2"]), photo("2"), photo("1")]
        #expect(AlbumGrid.tiles(for: messy, expanded: ["1"]).map(\.recordId) == ["1", "2"])
        #expect(AlbumGrid.tiles(for: [], expanded: ["1"]).isEmpty)
    }

    @Test("展开、收起")
    func toggling() {
        #expect(AlbumGrid.toggling("1", in: []) == ["1"])
        #expect(AlbumGrid.toggling("1", in: ["1", "3"]) == ["3"])
    }
}

@Suite("相册模型")
struct AlbumModelTests {
    @Test("时间范围：同一天写一天，今天昨天，不是今年带年份")
    func span() throws {
        let shanghai = try #require(TimeZone(identifier: "Asia/Shanghai"))
        let now = try moment("2026-12-15T10:00:00+08:00")
        let today = try moment("2026-12-15T08:00:00+08:00")
        let yesterday = try moment("2026-12-14T20:00:00+08:00")
        let early = try moment("2026-12-01T09:00:00+08:00")
        let late = try moment("2026-12-03T23:30:00+08:00")
        let lastYear = try moment("2025-12-30T09:00:00+08:00")
        #expect(AlbumSpan.text(start: today, end: today, now: now, in: shanghai) == "今天")
        #expect(AlbumSpan.text(start: yesterday, end: today, now: now, in: shanghai) == "昨天 – 今天")
        #expect(AlbumSpan.text(start: early, end: late, now: now, in: shanghai) == "12月1日 – 12月3日")
        #expect(AlbumSpan.text(start: early, end: early, now: now, in: shanghai) == "12月1日")
        #expect(AlbumSpan.text(start: lastYear, end: early, now: now, in: shanghai) == "2025年12月30日 – 12月1日")
        // 是不是同一天按传入的时区算：上海是两天，UTC 还是同一天。
        let nextMorning = try moment("2026-12-02T07:00:00+08:00")
        #expect(AlbumSpan.text(start: early, end: nextMorning, now: now, in: shanghai) == "12月1日 – 12月2日")
        #expect(AlbumSpan.text(start: early, end: nextMorning, now: now, in: .gmt) == "12月1日")
    }

    @Test("详情：张数不含重复照片；含不含某张照片")
    func detail() {
        let album = AlbumDetail(
            id: "5", title: "周末", summary: "", isTitleByUser: false, startedAt: shot, endedAt: shot,
            photos: [photo("1", duplicates: ["11"]), photo("2")])
        #expect(album.photoCount == 2)
        #expect(album.contains(recordId: "11"))
        #expect(album.contains(recordId: "2"))
        #expect(!album.contains(recordId: "3"))
    }

    @Test("分页和移出照片的提示")
    func pageAndRemoval() {
        #expect(AlbumPage(items: [], total: 41, page: 2, pageSize: 20, isOrganizing: false).hasMore)
        #expect(!AlbumPage(items: [], total: 40, page: 2, pageSize: 20, isOrganizing: true).hasMore)
        #expect(AlbumPhotoRemoval(removedRecordIds: ["1"], isAlbumDeleted: false).message == "已移出")
        #expect(
            AlbumPhotoRemoval(removedRecordIds: ["1", "2", "3"], isAlbumDeleted: false).message == "已移出 3 张（含相似照片）")
        #expect(AlbumPhotoRemoval(removedRecordIds: ["1"], isAlbumDeleted: true).message == "照片都移出了，相册已删除")
    }
}
