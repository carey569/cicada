"""records 异常 → (HTTP 状态, 错误码)（详细设计 §10.7）。

``AUDIO_TOO_LONG``、``RECORD_FILE_MISSING``、``RECORD_PROCESSING_FAILED`` 只出现在记录的
``error.code`` 里（加工是异步的），不作为接口错误返回。平台的文件异常也在这里登记，
万一越过适配器的转换漏出来也能得到正确的错误码。
"""

from cicada.platform.files import FileTooLargeError as PlatformFileTooLargeError
from cicada.platform.files import UnsupportedMediaTypeError as PlatformUnsupportedMediaTypeError
from cicada.records.app.errors import ReminderRejectedError
from cicada.records.domain.errors import (
    AlbumNotFoundError,
    AlbumPhotoNotFoundError,
    FileTooLargeError,
    IdempotencyConflictError,
    InvalidAlbumError,
    InvalidRecordError,
    RecordContentImmutableError,
    RecordFileMissingError,
    RecordNotFoundError,
    RecordNotRetryableError,
    ReminderSuggestionNotFoundError,
    ThumbnailUnavailableError,
    UnsupportedMediaTypeError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    RecordNotFoundError: (404, "RECORD_NOT_FOUND"),
    RecordNotRetryableError: (409, "RECORD_NOT_RETRYABLE"),
    RecordContentImmutableError: (409, "RECORD_CONTENT_IMMUTABLE"),
    InvalidRecordError: (400, "INVALID_ARGUMENT"),
    IdempotencyConflictError: (409, "CONFLICT"),
    FileTooLargeError: (413, "FILE_TOO_LARGE"),
    UnsupportedMediaTypeError: (415, "UNSUPPORTED_MEDIA_TYPE"),
    PlatformFileTooLargeError: (413, "FILE_TOO_LARGE"),
    PlatformUnsupportedMediaTypeError: (415, "UNSUPPORTED_MEDIA_TYPE"),
    RecordFileMissingError: (404, "RECORD_FILE_MISSING"),
    ReminderSuggestionNotFoundError: (404, "NOT_FOUND"),
    ReminderRejectedError: (400, "INVALID_ARGUMENT"),
    AlbumNotFoundError: (404, "ALBUM_NOT_FOUND"),
    AlbumPhotoNotFoundError: (404, "ALBUM_PHOTO_NOT_FOUND"),
    InvalidAlbumError: (400, "INVALID_ARGUMENT"),
    ThumbnailUnavailableError: (404, "THUMBNAIL_UNAVAILABLE"),
}
