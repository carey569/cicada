import CicadaAdapters
import CicadaApplication
import CicadaDomain
import Foundation

extension AppEnvironment {
    /// 相册接口（「库」用）。
    static let albums: any AlbumsGateway = HTTPAlbumsGateway(client: AppEnvironment.shared.api)
}

/// 推到相册详情页的导航值（「库」的 `NavigationStack` 登记了它）。
///
/// 记录详情里的「相册：xxx」用直接给目标视图的 `NavigationLink`，不依赖这个登记，在「记」里推过去的详情页也能用。
struct AlbumRoute: Hashable {
    let albumId: String
}

/// 推到相册列表的导航值。
struct AlbumListRoute: Hashable {}

/// 「库」里一个页面做的改动，通知其它页面跟着更新（相当于网页版让查询缓存失效）。
enum LibraryEvent {
    /// 记录改了（标题、标签、重试、设了提醒）。
    case recordUpdated(RecordItem)
    /// 记录删了。
    case recordDeleted(id: String)
    /// 相册变了（改名、移出照片）。
    case albumsChanged
    /// 相册没了（解散，或照片都移出了）；`message` 是给用户的提示。
    case albumRemoved(id: String, message: String)
}

/// 接收 ``LibraryEvent`` 的页面模型。
@MainActor
protocol LibraryEventObserver: AnyObject {
    /// 处理一个改动。发出改动的模型自己也会收到，要忽略和自己状态一样的改动。
    func handle(_ event: LibraryEvent)
}

/// ``LibraryEvent`` 的广播。页面模型第一次加载时登记（弱引用，模型释放后自动去掉）。
@MainActor
final class LibraryEvents {
    static let shared = LibraryEvents()

    private struct Entry {
        weak var observer: (any LibraryEventObserver)?
    }

    private var entries: [Entry] = []

    private init() {}

    /// 登记；重复登记无效。
    func observe(_ observer: any LibraryEventObserver) {
        entries.removeAll { $0.observer == nil }
        guard !entries.contains(where: { $0.observer === observer }) else { return }
        entries.append(Entry(observer: observer))
    }

    /// 广播一个改动。
    func post(_ event: LibraryEvent) {
        entries.removeAll { $0.observer == nil }
        for entry in entries {
            entry.observer?.handle(event)
        }
    }
}
