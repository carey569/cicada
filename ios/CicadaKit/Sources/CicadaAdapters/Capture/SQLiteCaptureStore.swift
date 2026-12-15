import CicadaApplication
import CicadaDomain
import Foundation
import SQLite3

/// 用系统自带的 SQLite 实现的待上传队列（单独的数据库文件 `captures.sqlite`，和相册同步的分开）。
///
/// 是一个 actor，所有读写串行执行，连接只在 actor 内部使用。
public actor SQLiteCaptureStore: CaptureStore {
    private static let schemaVersion = 1
    // SQLite 要求绑定的文本在语句执行完之前保持有效；SQLITE_TRANSIENT 让它自己复制一份。
    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
    private static let columns = """
        id, idempotency_key, kind, text, stored_name, upload_name, mime_type, byte_count, taken_at,
        captured_at, status, attempts, next_attempt_at, last_error, upload_count, record_id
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

    private enum SQLValue {
        case text(String)
        case integer(Int64)
        case real(Double)
        case null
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

    // MARK: - CaptureStore

    public func all() throws -> [PendingCapture] {
        let statement = try prepare("SELECT \(Self.columns) FROM captures ORDER BY captured_at, rowid")
        defer { sqlite3_finalize(statement) }
        var items: [PendingCapture] = []
        while try step(statement) {
            if let item = read(statement) { items.append(item) }
        }
        return items
    }

    public func insert(_ item: PendingCapture) throws {
        let placeholders = Array(repeating: "?", count: 16).joined(separator: ",")
        try run("INSERT INTO captures (\(Self.columns)) VALUES (\(placeholders))", values(of: item))
    }

    public func save(_ item: PendingCapture) throws {
        try run(
            """
            UPDATE captures SET idempotency_key = ?2, kind = ?3, text = ?4, stored_name = ?5, upload_name = ?6,
                mime_type = ?7, byte_count = ?8, taken_at = ?9, captured_at = ?10, status = ?11, attempts = ?12,
                next_attempt_at = ?13, last_error = ?14, upload_count = ?15, record_id = ?16
            WHERE id = ?1
            """,
            values(of: item)
        )
    }

    public func delete(id: String) throws {
        try run("DELETE FROM captures WHERE id = ?", [.text(id)])
    }

    // MARK: - 建表

    private static func migrate(_ db: OpaquePointer) throws {
        let sql = """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS captures (
                id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT,
                stored_name TEXT,
                upload_name TEXT,
                mime_type TEXT,
                byte_count INTEGER,
                taken_at REAL,
                captured_at REAL NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL,
                last_error TEXT,
                upload_count INTEGER NOT NULL DEFAULT 0,
                record_id TEXT
            );
            CREATE INDEX IF NOT EXISTS captures_captured_at ON captures (captured_at);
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

    private func values(of item: PendingCapture) -> [SQLValue] {
        let kind: String
        let text: String?
        let file: CaptureFile?
        switch item.content {
        case .text(let value):
            kind = "text"
            text = value
            file = nil
        case .file(let value, let caption):
            kind = "file"
            text = caption
            file = value
        }
        return [
            .text(item.id),
            .text(item.idempotencyKey),
            .text(kind),
            text.map { .text($0) } ?? .null,
            file.map { .text($0.storedName) } ?? .null,
            file.map { .text($0.uploadName) } ?? .null,
            file.map { .text($0.mimeType) } ?? .null,
            file.map { .integer($0.byteCount) } ?? .null,
            file?.takenAt.map { .real($0.timeIntervalSince1970) } ?? .null,
            .real(item.capturedAt.timeIntervalSince1970),
            .text(item.status.rawValue),
            .integer(Int64(item.attempts)),
            item.nextAttemptAt.map { .real($0.timeIntervalSince1970) } ?? .null,
            item.lastErrorCode.map { .text($0) } ?? .null,
            .integer(Int64(item.uploadCount)),
            item.recordId.map { .text($0) } ?? .null,
        ]
    }

    private func read(_ statement: OpaquePointer) -> PendingCapture? {
        guard let id = columnText(statement, 0),
            let key = columnText(statement, 1),
            let kind = columnText(statement, 2),
            let capturedAt = columnDate(statement, 9),
            let status = columnText(statement, 10).flatMap(CaptureStatus.init(rawValue:))
        else { return nil }
        let content: CaptureContent
        switch kind {
        case "text":
            content = .text(columnText(statement, 3) ?? "")
        case "file":
            guard let storedName = columnText(statement, 4), let uploadName = columnText(statement, 5),
                let mimeType = columnText(statement, 6)
            else { return nil }
            let file = CaptureFile(
                storedName: storedName,
                uploadName: uploadName,
                mimeType: mimeType,
                byteCount: sqlite3_column_int64(statement, 7),
                takenAt: columnDate(statement, 8)
            )
            content = .file(file, caption: columnText(statement, 3))
        default:
            return nil
        }
        return PendingCapture(
            id: id,
            idempotencyKey: key,
            content: content,
            capturedAt: capturedAt,
            status: status,
            attempts: Int(sqlite3_column_int64(statement, 11)),
            nextAttemptAt: columnDate(statement, 12),
            lastErrorCode: columnText(statement, 13),
            uploadCount: Int(sqlite3_column_int64(statement, 14)),
            recordId: columnText(statement, 15)
        )
    }

    // MARK: - SQLite 小工具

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

    private func run(_ sql: String, _ values: [SQLValue]) throws {
        let statement = try prepare(sql)
        defer { sqlite3_finalize(statement) }
        for (offset, value) in values.enumerated() {
            let index = Int32(offset + 1)
            let rc: Int32
            switch value {
            case .text(let text): rc = sqlite3_bind_text(statement, index, text, -1, Self.transient)
            case .integer(let number): rc = sqlite3_bind_int64(statement, index, number)
            case .real(let number): rc = sqlite3_bind_double(statement, index, number)
            case .null: rc = sqlite3_bind_null(statement, index)
            }
            guard rc == SQLITE_OK else { throw lastError(rc) }
        }
        try step(statement)
    }

    private func columnText(_ statement: OpaquePointer, _ index: Int32) -> String? {
        guard sqlite3_column_type(statement, index) != SQLITE_NULL, let text = sqlite3_column_text(statement, index)
        else { return nil }
        return String(cString: text)
    }

    private func columnDate(_ statement: OpaquePointer, _ index: Int32) -> Date? {
        guard sqlite3_column_type(statement, index) != SQLITE_NULL else { return nil }
        return Date(timeIntervalSince1970: sqlite3_column_double(statement, index))
    }

    private func lastError(_ rc: Int32) -> SQLiteError {
        SQLiteError(code: rc, message: String(cString: sqlite3_errmsg(db)))
    }
}
