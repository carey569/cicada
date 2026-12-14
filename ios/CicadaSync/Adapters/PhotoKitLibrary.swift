import CicadaSyncApplication
import CicadaSyncDomain
import Foundation
import Photos
import UniformTypeIdentifiers
import os

/// 用 PhotoKit 实现的相册：扫描、增量变化、导出原图。
struct PhotoKitLibrary: PhotoLibrary {
    private static let logger = Logger(subsystem: "ai.cicada.sync", category: "photos")

    func access() async -> PhotoAccess {
        Self.map(PHPhotoLibrary.authorizationStatus(for: .readWrite))
    }

    /// 申请相册权限（只能在前台调用）。
    func requestAccess() async -> PhotoAccess {
        Self.map(await PHPhotoLibrary.requestAuthorization(for: .readWrite))
    }

    func currentChangeToken() async throws -> Data {
        try NSKeyedArchiver.archivedData(
            withRootObject: PHPhotoLibrary.shared().currentChangeToken,
            requiringSecureCoding: true
        )
    }

    func allImages() async throws -> [DiscoveredAsset] {
        let result = PHAsset.fetchAssets(with: .image, options: Self.fetchOptions(newestFirst: true))
        var assets: [DiscoveredAsset] = []
        assets.reserveCapacity(result.count)
        for index in 0..<result.count {
            let asset = result.object(at: index)
            assets.append(DiscoveredAsset(localIdentifier: asset.localIdentifier, createdAt: asset.creationDate))
        }
        return assets
    }

    func changes(since tokenData: Data) async throws -> PhotoChanges {
        guard
            let token = try NSKeyedUnarchiver.unarchivedObject(
                ofClass: PHPersistentChangeToken.self,
                from: tokenData
            )
        else { throw PhotoLibraryError.changeTokenExpired }
        var inserted = Set<String>()
        var deleted = Set<String>()
        var latest = token
        do {
            for change in try PHPhotoLibrary.shared().fetchPersistentChanges(since: token) {
                let details = try change.changeDetails(for: .asset)
                inserted.formUnion(details.insertedLocalIdentifiers)
                deleted.formUnion(details.deletedLocalIdentifiers)
                latest = change.changeToken
            }
        } catch let error as PHPhotosError
            where error.code == .persistentChangeTokenExpired || error.code == .persistentChangeDetailsUnavailable
        {
            throw PhotoLibraryError.changeTokenExpired
        }
        // 加进来又删掉的不算新增。
        inserted.subtract(deleted)
        var images: [DiscoveredAsset] = []
        if !inserted.isEmpty {
            let result = PHAsset.fetchAssets(
                withLocalIdentifiers: Array(inserted),
                options: Self.fetchOptions(newestFirst: true)
            )
            for index in 0..<result.count {
                let asset = result.object(at: index)
                images.append(DiscoveredAsset(localIdentifier: asset.localIdentifier, createdAt: asset.creationDate))
            }
        }
        let tokenOut = try NSKeyedArchiver.archivedData(withRootObject: latest, requiringSecureCoding: true)
        return PhotoChanges(inserted: images, deleted: deleted, token: tokenOut)
    }

    func exportOriginal(localIdentifier: String, into directory: URL, baseName: String) async throws
        -> ExportedOriginal
    {
        guard let asset = PHAsset.fetchAssets(withLocalIdentifiers: [localIdentifier], options: nil).firstObject
        else { throw PhotoLibraryError.assetMissing }
        let resources = PHAssetResource.assetResources(for: asset)
        // 编辑过的照片取编辑后的版本（和相册里看到的一致）；实况照片只取静态图。
        let original = resources.first { $0.type == .photo }
        guard let resource = resources.first(where: { $0.type == .fullSizePhoto }) ?? original else {
            throw PhotoLibraryError.unsupportedType("没有图片资源")
        }
        let contentType = resource.contentType
        guard let mimeType = contentType.preferredMIMEType?.lowercased(),
            let fileExtension = UploadableImageType.extensions[mimeType]
        else { throw PhotoLibraryError.unsupportedType(contentType.identifier) }

        let target = directory.appending(path: "\(baseName).\(fileExtension)", directoryHint: .notDirectory)
        try? FileManager.default.removeItem(at: target)
        let options = PHAssetResourceRequestOptions()
        // 开着「优化 iPhone 储存空间」时原图在 iCloud 里，要先下载。
        options.isNetworkAccessAllowed = true
        try await PHAssetResourceManager.default().writeData(for: resource, toFile: target, options: options)
        let attributes = try FileManager.default.attributesOfItem(atPath: target.path(percentEncoded: false))
        let byteCount = (attributes[.size] as? NSNumber)?.int64Value ?? 0
        let stem = Self.fileStem(of: original ?? resource)
        return ExportedOriginal(
            cacheFileName: target.lastPathComponent,
            fileName: "\(stem).\(fileExtension)",
            mimeType: mimeType,
            byteCount: byteCount
        )
    }

    // MARK: - 工具

    static func map(_ status: PHAuthorizationStatus) -> PhotoAccess {
        switch status {
        case .authorized: .full
        case .limited: .limited
        case .notDetermined: .notDetermined
        case .denied, .restricted: .denied
        @unknown default: .denied
        }
    }

    /// 只要用户自己相册里的图片（不含共享相簿、隐藏的照片）。
    private static func fetchOptions(newestFirst: Bool) -> PHFetchOptions {
        let options = PHFetchOptions()
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: !newestFirst)]
        options.includeAssetSourceTypes = [.typeUserLibrary]
        options.predicate = NSPredicate(format: "mediaType == %d", PHAssetMediaType.image.rawValue)
        return options
    }

    /// 原文件名去掉扩展名（如 `IMG_1234`）；编辑过的照片也用原始照片的名字。
    private static func fileStem(of resource: PHAssetResource) -> String {
        let name: String
        if #available(iOS 27, *) {
            name = resource.filename ?? ""
        } else {
            name = resource.originalFilename
        }
        let stem = (name as NSString).deletingPathExtension
        return stem.isEmpty ? "photo" : stem
    }
}
