import CicadaSyncApplication
import CicadaSyncDomain
import Foundation
import SQLite3

/// SQLite 出错。
public struct SQLiteError: Error, CustomStringConvertible {
    /// SQLite 的错误码。
    public let code: Int32
    /// 错误信息。
    public let message: String

    public var description: String { "SQLite 错误 \(code)：\(message)" }
}

/// 用系统自带的 SQLite 实现的同步队列。
///
/// 是一个 actor，所有读写串行执行，连接只在 actor 内部使用。
public actor SQLiteSyncStore: SyncStore {
    private static let schemaVersion = 1
    // SQLite 要求绑定的文本在语句执行完之前保持有效；SQLITE_TRANSIENT 让它自己复制一份。
    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
    private static let columns = """
        key, local_identifier, created_at, is_backfill, status, attempts, next_attempt_at, last_error,
        looked_up, cache_file, file_name, mime_type, byte_count, record_id, server_status, updated_at
        """

    /// 数据库连接。只在 actor 内部使用，所以可以标成 `@unchecked Sendable`；释放时关闭连接。
    private final class Connection: @unchecked Sendable {
        let handle: OpaquePointer

        init(_ handle: OpaquePointer) {
            self.handle = handle
        }

        deinit {
            sqlite3_close(handle)
        }
    }

    private let connection: Connection
    private var db: OpaquePointer { connection.handle }

    /// 打开（不存在时创建）数据库文件并建表。
    ///
    /// - Parameter url: 数据库文件；传 nil 时用内存数据库（测试用）。
    public init(url: URL?) throws {
        var handle: OpaquePointer?
        let path = url?.path(percentEncoded: false) ?? ":memory:"
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOMUTEX
        let rc = sqlite3_open_v2(path, &handle, flags, nil)
        guard rc == SQLITE_OK, let handle else {
            let message = handle.map { String(cString: sqlite3_errmsg($0)) } ?? "无法打开数据库"
            sqlite3_close(handle)
            throw SQLiteError(code: rc, message: message)
        }
        connection = Connection(handle)
        try Self.migrate(handle)
    }

    // MARK: - SyncStore

    public func insert(_ items: [SyncItem]) throws -> Int {
        guard !items.isEmpty else { return 0 }
        var inserted = 0
        try transaction {
            let statement = try prepare(
                "INSERT OR IGNORE INTO items (\(Self.columns)) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            )
            defer { sqlite3_finalize(statement) }
            for item in items {
                sqlite3_reset(statement)
                sqlite3_clear_bindings(statement)
                try bind(item, to: statement)
                try step(statement)
                inserted += Int(sqlite3_changes(db))
            }
        }
        return inserted
    }

    public func item(forKey key: String) throws -> SyncItem? {
        try query("SELECT \(Self.columns) FROM items WHERE key = ?", [.text(key)]).first
    }

    public func save(_ item: SyncItem) throws {
        try update(item)
    }

    public func saveAll(_ items: [SyncItem]) throws {
        guard !items.isEmpty else { return }
        try transaction {
            for item in items {
                try update(item)
            }
        }
    }

    public func delete(keys: [String]) throws {
        guard !keys.isEmpty else { return }
        try transaction {
            let statement = try prepare("DELETE FROM items WHERE key = ?")
            defer { sqlite3_finalize(statement) }
            for key in keys {
                sqlite3_reset(statement)
                try bindValue(.text(key), at: 1, to: statement)
                try step(statement)
            }
        }
    }

    public func deleteAll() throws {
        try execute("DELETE FROM items")
    }

    public func items(withStatuses statuses: Set<SyncStatus>) throws -> [SyncItem] {
        guard !statuses.isEmpty else { return [] }
        let placeholders = Array(repeating: "?", count: statuses.count).joined(separator: ",")
        let values = statuses.map { SQLValue.text($0.rawValue) }
        return try query(
            "SELECT \(Self.columns) FROM items WHERE status IN (\(placeholders)) ORDER BY created_at DESC",
            values
        )
    }

    public func itemsNeedingLookup(limit: Int) throws -> [SyncItem] {
        try query(
            """
            SELECT \(Self.columns) FROM items WHERE status = 'pending' AND looked_up = 0
            ORDER BY created_at DESC LIMIT ?
            """,
            [.integer(Int64(limit))]
        )
    }

    public func exportCandidates(now: Date, limit: Int, recentOnly: Int?) throws -> [SyncItem] {
        // 调试开关：只在最新的 N 张里挑。
        let source =
            recentOnly == nil
            ? "items" : "(SELECT * FROM items ORDER BY created_at DESC, key LIMIT \(recentOnly ?? 0))"
        return try query(
            """
            SELECT \(Self.columns) FROM \(source)
            WHERE status = 'pending' AND looked_up = 1 AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
            ORDER BY created_at DESC LIMIT ?
            """,
            [.real(now.timeIntervalSince1970), .integer(Int64(limit))]
        )
    }

    public func uploadCandidates(now: Date, limit: Int) throws -> [SyncItem] {
        try query(
            """
            SELECT \(Self.columns) FROM items
            WHERE status = 'exported' AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
            ORDER BY created_at DESC LIMIT ?
            """,
            [.real(now.timeIntervalSince1970), .integer(Int64(limit))]
        )
    }

    public func cacheUsage() throws -> CacheUsage {
        let statement = try prepare(
            """
            SELECT COUNT(*), COALESCE(SUM(byte_count), 0) FROM items
            WHERE status IN ('exported', 'uploading') AND cache_file IS NOT NULL
            """
        )
        defer { sqlite3_finalize(statement) }
        guard try step(statement) else { return CacheUsage(files: 0, bytes: 0) }
        return CacheUsage(files: Int(sqlite3_column_int64(statement, 0)), bytes: sqlite3_column_int64(statement, 1))
    }

    public func counts() throws -> [SyncStatus: Int] {
        let statement = try prepare("SELECT status, COUNT(*) FROM items GROUP BY status")
        defer { sqlite3_finalize(statement) }
        var result: [SyncStatus: Int] = [:]
        while try step(statement) {
            if let status = columnText(statement, 0).flatMap(SyncStatus.init(rawValue:)) {
                result[status] = Int(sqlite3_column_int64(statement, 1))
            }
        }
        return result
    }

    public func problems(limit: Int) throws -> [SyncItem] {
        try query(
            """
            SELECT \(Self.columns) FROM items WHERE status IN ('failed', 'skipped')
            ORDER BY updated_at DESC LIMIT ?
            """,
            [.integer(Int64(limit))]
        )
    }

    public func meta(_ key: MetaKey) throws -> String? {
        let statement = try prepare("SELECT value FROM meta WHERE key = ?")
        defer { sqlite3_finalize(statement) }
        try bindValue(.text(key.rawValue), at: 1, to: statement)
        guard try step(statement) else { return nil }
        return columnText(statement, 0)
    }

    public func setMeta(_ key: MetaKey, _ value: String?) throws {
        if let value {
            try run(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [.text(key.rawValue), .text(value)]
            )
        } else {
            try run("DELETE FROM meta WHERE key = ?", [.text(key.rawValue)])
        }
    }

    // MARK: - 建表

    private static func migrate(_ db: OpaquePointer) throws {
        let sql = """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS items (
                key TEXT PRIMARY KEY,
                local_identifier TEXT NOT NULL,
                created_at REAL,
                is_backfill INTEGER NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL,
                last_error TEXT,
                looked_up INTEGER NOT NULL DEFAULT 0,
                cache_file TEXT,
                file_name TEXT,
                mime_type TEXT,
                byte_count INTEGER,
                record_id TEXT,
                server_status TEXT,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS items_status_created ON items (status, created_at DESC);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            PRAGMA user_version = \(schemaVersion);
            """
        var error: UnsafeMutablePointer<CChar>?
        let rc = sqlite3_exec(db, sql, nil, nil, &error)
        guard rc == SQLITE_OK else {
            let message = error.map { String(cString: $0) } ?? "建表失败"
            sqlite3_free(error)
            throw SQLiteError(code: rc, message: message)
        }
    }

    // MARK: - 读写一行

    private func update(_ item: SyncItem) throws {
        let statement = try prepare(
            """
            UPDATE items SET local_identifier = ?2, created_at = ?3, is_backfill = ?4, status = ?5, attempts = ?6,
                next_attempt_at = ?7, last_error = ?8, looked_up = ?9, cache_file = ?10, file_name = ?11,
                mime_type = ?12, byte_count = ?13, record_id = ?14, server_status = ?15, updated_at = ?16
            WHERE key = ?1
            """
        )
        defer { sqlite3_finalize(statement) }
        try bind(item, to: statement)
        try step(statement)
    }

    private func bind(_ item: SyncItem, to statement: OpaquePointer) throws {
        let values: [SQLValue] = [
            .text(item.key),
            .text(item.localIdentifier),
            item.createdAt.map { .real($0.timeIntervalSince1970) } ?? .null,
            .integer(item.isBackfill ? 1 : 0),
            .text(item.status.rawValue),
            .integer(Int64(item.attempts)),
            item.nextAttemptAt.map { .real($0.timeIntervalSince1970) } ?? .null,
            item.lastError.map { .text($0) } ?? .null,
            .integer(item.lookedUp ? 1 : 0),
            item.export.map { .text($0.cacheFileName) } ?? .null,
            item.export.map { .text($0.fileName) } ?? .null,
            item.export.map { .text($0.mimeType) } ?? .null,
            item.export.map { .integer($0.byteCount) } ?? .null,
            item.recordId.map { .text($0) } ?? .null,
            item.serverStatus.map { .text($0.rawValue) } ?? .null,
            .real(item.updatedAt.timeIntervalSince1970),
        ]
        for (offset, value) in values.enumerated() {
            try bindValue(value, at: Int32(offset + 1), to: statement)
        }
    }

    private func readItem(_ statement: OpaquePointer) -> SyncItem? {
        guard let key = columnText(statement, 0),
            let localIdentifier = columnText(statement, 1),
            let status = columnText(statement, 4).flatMap(SyncStatus.init(rawValue:))
        else { return nil }
        var export: ExportedOriginal?
        if let cacheFile = columnText(statement, 9), let fileName = columnText(statement, 10),
            let mimeType = columnText(statement, 11)
        {
            export = ExportedOriginal(
                cacheFileName: cacheFile,
                fileName: fileName,
                mimeType: mimeType,
                byteCount: sqlite3_column_int64(statement, 12)
            )
        }
        return SyncItem(
            key: key,
            localIdentifier: localIdentifier,
            createdAt: columnDate(statement, 2),
            isBackfill: sqlite3_column_int64(statement, 3) != 0,
            status: status,
            attempts: Int(sqlite3_column_int64(statement, 5)),
            nextAttemptAt: columnDate(statement, 6),
            lastError: columnText(statement, 7),
            lookedUp: sqlite3_column_int64(statement, 8) != 0,
            export: export,
            recordId: columnText(statement, 13),
            serverStatus: columnText(statement, 14).flatMap(ServerStatus.init(rawValue:)),
            updatedAt: columnDate(statement, 15) ?? Date(timeIntervalSince1970: 0)
        )
    }

    // MARK: - SQLite 小工具

    private enum SQLValue {
        case text(String)
        case integer(Int64)
        case real(Double)
        case null
    }

    private func prepare(_ sql: String) throws -> OpaquePointer {
        var statement: OpaquePointer?
        let rc = sqlite3_prepare_v2(db, sql, -1, &statement, nil)
        guard rc == SQLITE_OK, let statement else { throw lastError(rc) }
        return statement
    }

    /// 执行一步；有一行结果返回 true，执行完返回 false。
    @discardableResult
    private func step(_ statement: OpaquePointer) throws -> Bool {
        let rc = sqlite3_step(statement)
        switch rc {
        case SQLITE_ROW: return true
        case SQLITE_DONE: return false
        default: throw lastError(rc)
        }
    }

    private func bindValue(_ value: SQLValue, at index: Int32, to statement: OpaquePointer) throws {
        let rc: Int32
        switch value {
        case .text(let text): rc = sqlite3_bind_text(statement, index, text, -1, Self.transient)
        case .integer(let number): rc = sqlite3_bind_int64(statement, index, number)
        case .real(let number): rc = sqlite3_bind_double(statement, index, number)
        case .null: rc = sqlite3_bind_null(statement, index)
        }
        guard rc == SQLITE_OK else { throw lastError(rc) }
    }

    private func query(_ sql: String, _ values: [SQLValue]) throws -> [SyncItem] {
        let statement = try prepare(sql)
        defer { sqlite3_finalize(statement) }
        for (offset, value) in values.enumerated() {
            try bindValue(value, at: Int32(offset + 1), to: statement)
        }
        var items: [SyncItem] = []
        while try step(statement) {
            if let item = readItem(statement) { items.append(item) }
        }
        return items
    }

    private func run(_ sql: String, _ values: [SQLValue]) throws {
        let statement = try prepare(sql)
        defer { sqlite3_finalize(statement) }
        for (offset, value) in values.enumerated() {
            try bindValue(value, at: Int32(offset + 1), to: statement)
        }
        try step(statement)
    }

    private func execute(_ sql: String) throws {
        let rc = sqlite3_exec(db, sql, nil, nil, nil)
        guard rc == SQLITE_OK else { throw lastError(rc) }
    }

    private func transaction(_ body: () throws -> Void) throws {
        try execute("BEGIN IMMEDIATE")
        do {
            try body()
            try execute("COMMIT")
        } catch {
            try? execute("ROLLBACK")
            throw error
        }
    }

    private func columnText(_ statement: OpaquePointer, _ index: Int32) -> String? {
        guard sqlite3_column_type(statement, index) != SQLITE_NULL,
            let pointer = sqlite3_column_text(statement, index)
        else { return nil }
        return String(cString: pointer)
    }

    private func columnDate(_ statement: OpaquePointer, _ index: Int32) -> Date? {
        guard sqlite3_column_type(statement, index) != SQLITE_NULL else { return nil }
        return Date(timeIntervalSince1970: sqlite3_column_double(statement, index))
    }

    private func lastError(_ code: Int32) -> SQLiteError {
        SQLiteError(code: code, message: String(cString: sqlite3_errmsg(db)))
    }
}
