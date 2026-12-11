"""records 领域异常。错误码在 ``adapters/api/errors.py`` 登记。"""


class RecordsError(Exception):
    """records 领域异常的基类。"""


class RecordNotFoundError(RecordsError):
    """记录不存在或已删除（``RECORD_NOT_FOUND``）。"""

    def __init__(self, record_id: int, message: str | None = None) -> None:
        super().__init__(message or f"记录 {record_id} 不存在")
        self.record_id = record_id


class RecordNotRetryableError(RecordsError):
    """当前状态不能重试（``RECORD_NOT_RETRYABLE``）。"""


class RecordContentImmutableError(RecordsError):
    """试图修改原文、类型、URL 或文件（``RECORD_CONTENT_IMMUTABLE``）。"""

    def __init__(self, fields: list[str] | None = None) -> None:
        names = "、".join(fields or [])
        super().__init__(f"记录的原始内容不能修改{f'：{names}' if names else ''}")
        self.fields = list(fields or [])


class InvalidRecordError(RecordsError):
    """参数不合法：文字为空、标签太多、标题为空等（``INVALID_ARGUMENT``）。"""


class TextTooLongError(InvalidRecordError):
    """文字超过上限（``INVALID_ARGUMENT``）。"""

    def __init__(self, max_chars: int) -> None:
        super().__init__(f"文字超过 {max_chars} 字上限")
        self.max_chars = max_chars


class IdempotencyConflictError(RecordsError):
    """同一个 ``Idempotency-Key`` 对应了不同的内容（``CONFLICT``）。"""

    def __init__(self) -> None:
        super().__init__("Idempotency-Key 已用于另一条不同的内容")


class FileTooLargeError(RecordsError):
    """上传超过大小上限（``FILE_TOO_LARGE``）。"""

    def __init__(self, max_bytes: int, message: str | None = None) -> None:
        super().__init__(message or f"文件超过 {max_bytes / 1024 / 1024:g} MB 上限")
        self.max_bytes = max_bytes


class UnsupportedMediaTypeError(RecordsError):
    """上传的文件类型不在白名单（``UNSUPPORTED_MEDIA_TYPE``）。"""

    def __init__(self, mime: str) -> None:
        super().__init__(f"不支持的文件类型: {mime}")
        self.mime = mime


class RecordFileMissingError(RecordsError):
    """记录引用的文件在存储里找不到（``RECORD_FILE_MISSING``）。"""

    def __init__(self, record_id: int | None = None) -> None:
        where = f"记录 {record_id} " if record_id is not None else ""
        super().__init__(f"{where}的原文件不存在")
        self.record_id = record_id


class ReminderSuggestionNotFoundError(RecordsError):
    """记录上没有这条提醒建议（``NOT_FOUND``）。"""

    def __init__(self, suggestion_id: str) -> None:
        super().__init__(f"提醒建议 {suggestion_id} 不存在")
        self.suggestion_id = suggestion_id


class RecordStateError(RecordsError):
    """不允许的状态转换（流水线内部的编程错误，不对外暴露）。"""


class AlbumNotFoundError(RecordsError):
    """相册不存在或已解散（``ALBUM_NOT_FOUND``）。"""

    def __init__(self, album_id: int) -> None:
        super().__init__(f"相册 {album_id} 不存在")
        self.album_id = album_id


class AlbumPhotoNotFoundError(RecordsError):
    """照片不在这个相册里（``ALBUM_PHOTO_NOT_FOUND``）。"""

    def __init__(self, album_id: int, record_id: int) -> None:
        super().__init__(f"照片 {record_id} 不在相册 {album_id} 里")
        self.album_id = album_id
        self.record_id = record_id


class InvalidAlbumError(RecordsError):
    """相册参数不合法：标题为空或太长（``INVALID_ARGUMENT``）。"""


class ThumbnailUnavailableError(RecordsError):
    """不是图片记录，或原文件丢失、打不开，没有缩略图（``THUMBNAIL_UNAVAILABLE``）。"""

    def __init__(self, record_id: int) -> None:
        super().__init__(f"记录 {record_id} 没有缩略图")
        self.record_id = record_id
