"""memory 错误码登记（自进化详细设计 §5）。"""

from fastapi import status

from cicada.memory.domain.errors import (
    InvalidMemoryError,
    MemoryNotActiveError,
    MemoryNotFoundError,
    PinnedMemoryError,
    ProfileSectionNotFoundError,
    ProfileVersionConflictError,
)

ERROR_CODES: dict[type[Exception], tuple[int, str]] = {
    InvalidMemoryError: (status.HTTP_400_BAD_REQUEST, "INVALID_ARGUMENT"),
    MemoryNotFoundError: (status.HTTP_404_NOT_FOUND, "MEMORY_NOT_FOUND"),
    MemoryNotActiveError: (status.HTTP_409_CONFLICT, "MEMORY_NOT_ACTIVE"),
    PinnedMemoryError: (status.HTTP_409_CONFLICT, "CONFLICT"),
    ProfileSectionNotFoundError: (status.HTTP_404_NOT_FOUND, "PROFILE_SECTION_NOT_FOUND"),
    ProfileVersionConflictError: (status.HTTP_409_CONFLICT, "PROFILE_VERSION_CONFLICT"),
}
