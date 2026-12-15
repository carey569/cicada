import Foundation

/// `multipart/form-data` 请求体：先写成文件，再交给系统后台上传（后台 `URLSession` 只能从文件上传）。
///
/// 文件分块复制，不整个读进内存。字段名、文件名按 HTML 规范转义（`"` → `%22`，换行 → `%0D` / `%0A`），
/// 其它字符（含中文）原样写 UTF-8，和浏览器的 `FormData` 一致。
public struct MultipartBody: Sendable {
    /// 一个文字字段。
    public struct Field: Sendable, Equatable {
        /// 字段名。
        public let name: String
        /// 值。
        public let value: String

        /// 创建。
        public init(name: String, value: String) {
            self.name = name
            self.value = value
        }
    }

    /// 文件字段。
    public struct FilePart: Sendable, Equatable {
        /// 字段名。
        public let name: String
        /// 文件名。
        public let fileName: String
        /// 类型。
        public let mimeType: String
        /// 文件在本机的地址。
        public let url: URL

        /// 创建。
        public init(name: String, fileName: String, mimeType: String, url: URL) {
            self.name = name
            self.fileName = fileName
            self.mimeType = mimeType
            self.url = url
        }
    }

    /// 每次复制多少字节。
    private static let chunkSize = 1 << 20

    /// 分隔符。
    public let boundary: String

    /// 创建。
    ///
    /// - Parameter boundary: 分隔符，默认随机生成（不会出现在内容里）。
    public init(boundary: String = "CicadaBoundary-\(UUID().uuidString)") {
        self.boundary = boundary
    }

    /// `Content-Type` 请求头。
    public var contentType: String { "multipart/form-data; boundary=\(boundary)" }

    /// 把字段和文件写到 `destination`（已有的覆盖），返回请求体的字节数。
    ///
    /// - Throws: 读文件或写文件出错。
    @discardableResult
    public func write(fields: [Field], file: FilePart, to destination: URL) throws -> Int64 {
        let manager = FileManager.default
        try? manager.removeItem(at: destination)
        guard manager.createFile(atPath: destination.path(percentEncoded: false), contents: nil) else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: destination.path(percentEncoded: false)])
        }
        let output = try FileHandle(forWritingTo: destination)
        defer { try? output.close() }
        let input = try FileHandle(forReadingFrom: file.url)
        defer { try? input.close() }

        var written: Int64 = 0
        func emit(_ data: Data) throws {
            try output.write(contentsOf: data)
            written += Int64(data.count)
        }
        for field in fields {
            try emit(Data(header(name: field.name, fileName: nil, mimeType: nil).utf8))
            try emit(Data(field.value.utf8))
            try emit(Data("\r\n".utf8))
        }
        try emit(Data(header(name: file.name, fileName: file.fileName, mimeType: file.mimeType).utf8))
        while let chunk = try input.read(upToCount: Self.chunkSize), !chunk.isEmpty {
            try emit(chunk)
        }
        try emit(Data("\r\n--\(boundary)--\r\n".utf8))
        return written
    }

    /// 一段的头（含前面的分隔符和后面的空行）。
    func header(name: String, fileName: String?, mimeType: String?) -> String {
        var text = "--\(boundary)\r\nContent-Disposition: form-data; name=\"\(Self.escape(name))\""
        if let fileName {
            text += "; filename=\"\(Self.escape(fileName))\""
        }
        text += "\r\n"
        if let mimeType {
            text += "Content-Type: \(mimeType)\r\n"
        }
        return text + "\r\n"
    }

    /// 按 HTML 规范转义引号里的名字。
    static func escape(_ value: String) -> String {
        value
            .replacingOccurrences(of: "\"", with: "%22")
            .replacingOccurrences(of: "\r", with: "%0D")
            .replacingOccurrences(of: "\n", with: "%0A")
    }
}
