"""memory 领域异常。"""


class MemoryDomainError(Exception):
    """memory 领域异常基类。"""


class InvalidMemoryError(MemoryDomainError):
    """记忆内容、字段或分页参数不合法。"""


class MemoryNotFoundError(MemoryDomainError):
    """记忆不存在。"""

    def __init__(self, memory_id: int) -> None:
        super().__init__(f"记忆 {memory_id} 不存在")
        self.memory_id = memory_id


class MemoryNotActiveError(MemoryDomainError):
    """记忆不是 active 状态，不能执行当前操作。"""

    def __init__(self, memory_id: int, status: str) -> None:
        super().__init__(f"记忆 {memory_id} 当前状态为 {status}，不能执行该操作")
        self.memory_id = memory_id
        self.status = status


class PinnedMemoryError(MemoryDomainError):
    """自动流程不能直接修改或取代固定记忆。"""

    def __init__(self, memory_id: int | None) -> None:
        super().__init__(f"记忆 {memory_id} 已固定，自动流程不能覆盖")
        self.memory_id = memory_id


class ProfileSectionNotFoundError(MemoryDomainError):
    """画像章节不存在。"""

    def __init__(self, section_key: str) -> None:
        super().__init__(f"画像章节 {section_key!r} 不存在")
        self.section_key = section_key


class ProfileVersionConflictError(MemoryDomainError):
    """编辑画像时传入的 baseVersion 不是最新版本。"""

    def __init__(self, expected: int, actual: int) -> None:
        super().__init__(f"画像版本已更新（当前版本 {actual}，提交基于版本 {expected}）")
        self.expected = expected
        self.actual = actual
