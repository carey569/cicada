"""用例：用户画像查询、编辑锁定、解锁、夜间重建与版本回滚（自进化详细设计 §2.7）。"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from ..domain.errors import (
    InvalidMemoryError,
    ProfileSectionNotFoundError,
    ProfileVersionConflictError,
)
from ..domain.model import (
    MAX_PROFILE_SECTION_CHARS,
    PROFILE_SECTION_BY_KEY,
    PROFILE_SECTIONS,
    Memory,
    ProfileCreatedBy,
    ProfileSection,
    ProfileSectionSpec,
    ProfileVersion,
    compute_profile_diff,
    empty_profile_sections,
    render_profile_markdown,
    validate_generated_section_body,
    validate_section_key,
)
from ..domain.rules import memory_score
from .ports import (
    SUBJECT_PROFILE,
    Clock,
    EvolutionLogEntry,
    EvolutionLogger,
    ProfileWriter,
    UnitOfWorkFactory,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProfileVersionPage:
    """画像历史版本一页。"""

    items: tuple[ProfileVersion, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class EditProfileSectionCommand:
    """编辑画像的某一节并自动锁定。"""

    section_key: str
    body: str
    base_version: int


class GetProfile:
    """读取最新版画像（还没有任何版本时返回空白 0 号视图）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self) -> ProfileVersion:
        """执行。"""
        async with self._uow() as uow:
            latest = await uow.profiles.latest()
        if latest is not None:
            return latest
        sections = empty_profile_sections()
        return ProfileVersion(
            id=None,
            version=0,
            sections=sections,
            content_md="",
            diff_md=None,
            reason="初始空白画像",
            created_by=ProfileCreatedBy.NIGHTLY,
            based_on_version=None,
            created_at=self._clock.now(),
        )


class ListProfileVersions:
    """分页列出画像历史版本（从新到旧）。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, page: int = 1, page_size: int = 20) -> ProfileVersionPage:
        """执行。"""
        if page < 1 or page_size < 1:
            raise InvalidMemoryError("分页参数不正确")
        async with self._uow() as uow:
            items, total = await uow.profiles.list_versions(page=page, page_size=page_size)
        return ProfileVersionPage(items=tuple(items), total=total, page=page, page_size=page_size)


class GetProfileVersion:
    """按版本主键 ID 获取某一版画像。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, version_id: int) -> ProfileVersion:
        """执行；不存在抛 ``ProfileSectionNotFoundError``。"""
        async with self._uow() as uow:
            version = await uow.profiles.get_by_id(version_id)
        if version is None:
            raise ProfileSectionNotFoundError(f"version:{version_id}")
        return version


class EditProfileSection:
    """用户手动编辑画像某一节并锁定（乐观检查 ``base_version``）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: EditProfileSectionCommand) -> ProfileVersion:
        """执行。"""
        key = validate_section_key(cmd.section_key)
        body = cmd.body.strip()
        if len(body) > MAX_PROFILE_SECTION_CHARS:
            raise InvalidMemoryError(f"画像段落不能超过 {MAX_PROFILE_SECTION_CHARS} 字")
        if not body:
            body = "（暂无）"
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.profiles.latest()
            current_ver = current.version if current is not None else 0
            if cmd.base_version != current_ver:
                raise ProfileVersionConflictError(cmd.base_version, current_ver)
            base_sections = current.sections if current is not None else empty_profile_sections()
            updated_sections: list[ProfileSection] = []
            for sec in base_sections:
                if sec.key == key:
                    updated_sections.append(
                        ProfileSection(
                            key=sec.key,
                            title=PROFILE_SECTION_BY_KEY[key].title,
                            body=body,
                            locked=True,
                            memory_ids=sec.memory_ids,
                        )
                    )
                else:
                    updated_sections.append(sec)
            content_md = render_profile_markdown(updated_sections)
            diff_md = compute_profile_diff(
                current.sections if current is not None else None, updated_sections
            )
            saved = await uow.profiles.add_version(
                sections=updated_sections,
                content_md=content_md,
                diff_md=diff_md,
                reason=f"用户编辑「{PROFILE_SECTION_BY_KEY[key].title}」",
                created_by=ProfileCreatedBy.USER_EDIT,
                based_on_version=current_ver or None,
                now=now,
            )
            await uow.events.append(
                "memory.profile.edited",
                SUBJECT_PROFILE,
                str(saved.version),
                {"section": key, "locked": True},
            )
            await uow.commit()
        return saved


class UnlockProfileSection:
    """解除某节画像的锁定（允许夜间重建重新汇总该节）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, section_key: str) -> ProfileVersion:
        """执行。"""
        key = validate_section_key(section_key)
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.profiles.latest()
            if current is None:
                sections = empty_profile_sections()
                return ProfileVersion(
                    id=None,
                    version=0,
                    sections=sections,
                    content_md="",
                    diff_md=None,
                    reason="初始空白画像",
                    created_by=ProfileCreatedBy.NIGHTLY,
                    based_on_version=None,
                    created_at=now,
                )
            old_sec = current.section(key)
            if old_sec is None or not old_sec.locked:
                return current
            updated_sections = [
                ProfileSection(sec.key, sec.title, sec.body, False, sec.memory_ids)
                if sec.key == key
                else sec
                for sec in current.sections
            ]
            saved = await uow.profiles.add_version(
                sections=updated_sections,
                content_md=current.content_md,
                diff_md=None,
                reason=f"解锁「{PROFILE_SECTION_BY_KEY[key].title}」",
                created_by=ProfileCreatedBy.USER_EDIT,
                based_on_version=current.version,
                now=now,
            )
            await uow.events.append(
                "memory.profile.edited",
                SUBJECT_PROFILE,
                str(saved.version),
                {"section": key, "locked": False},
            )
            await uow.commit()
        return saved


class RebuildProfile:
    """任务 ``memory.profile_rebuild``：每天 23:30 按 8 个固定章节重建用户画像。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        writer: ProfileWriter,
        evolutions: EvolutionLogger | None,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._writer = writer
        self._evolutions = evolutions
        self._clock = clock

    async def __call__(self) -> ProfileVersion | None:
        """有变化时生成新版本并返回，否则返回 None。"""
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.profiles.latest()
            section_memories = {}
            for spec in PROFILE_SECTIONS:
                mems = await uow.memories.list_active_by_section(
                    spec.key, limit=40, exclude_sensitive=True
                )
                mems.sort(key=lambda m: memory_score(1.0, m, now), reverse=True)
                section_memories[spec.key] = mems

        new_sections: list[ProfileSection] = []
        changed = False
        for spec in PROFILE_SECTIONS:
            old = current.section(spec.key) if current is not None else None
            if old is not None and old.locked:
                new_sections.append(old)
                continue
            mems = section_memories[spec.key]
            ids = tuple(m.id for m in mems if m.id is not None)
            if old is not None and set(ids) == set(old.memory_ids):
                new_sections.append(old)
                continue
            if not mems:
                body = "（暂无）"
            else:
                body = await self._write_with_retry(spec, mems, fallback=old.body if old else None)
            sec = ProfileSection(spec.key, spec.title, body, False, ids)
            if old is None or sec != old:
                changed = True
            new_sections.append(sec)

        if not changed and current is not None:
            return None

        content_md = render_profile_markdown(new_sections)
        diff_md = compute_profile_diff(
            current.sections if current is not None else None, new_sections
        )
        if (
            current is not None
            and content_md == current.content_md
            and new_sections == list(current.sections)
        ):
            return None

        async with self._uow() as uow:
            saved = await uow.profiles.add_version(
                sections=new_sections,
                content_md=content_md,
                diff_md=diff_md,
                reason="每日根据记忆重建",
                created_by=ProfileCreatedBy.NIGHTLY,
                based_on_version=current.version if current is not None else None,
                now=now,
            )
            await uow.events.append(
                "memory.profile.updated",
                SUBJECT_PROFILE,
                str(saved.version),
                {"basedOn": current.version if current is not None else None},
            )
            await uow.commit()

        if self._evolutions is not None:
            await self._evolutions.log(
                EvolutionLogEntry(
                    mechanism="profile",
                    action="profile.updated",
                    target_type=SUBJECT_PROFILE,
                    target_id="current",
                    before={"version": current.version} if current is not None else None,
                    after={"version": saved.version, "diffMd": diff_md or ""},
                    reason="每日根据记忆重建用户画像",
                    importance="major",
                )
            )
        return saved

    async def _write_with_retry(
        self, spec: ProfileSectionSpec, mems: Sequence[Memory], *, fallback: str | None
    ) -> str:
        valid_ids = [m.id for m in mems if m.id is not None]
        for _ in range(2):
            body = (await self._writer.write_section(spec, mems)).strip()
            if validate_generated_section_body(body, valid_ids):
                return body or "（暂无）"
            logger.warning("画像章节 %s 生成的 [m:id] 校验未通过，重试一次", spec.key)
        return fallback or "（暂无）"


class RollbackProfileVersion:
    """供 evolution 回滚 ``profile.updated``：以旧版本内容写入新版本（``created_by = rollback``）。"""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, target_version: int | None) -> ProfileVersion:
        """回滚到 ``target_version``（None 表示恢复空白画像）。"""
        now = self._clock.now()
        async with self._uow() as uow:
            current = await uow.profiles.latest()
            if target_version is None or target_version <= 0:
                target_sections = empty_profile_sections()
                reason = "回滚画像至初始空白版本"
            else:
                old = await uow.profiles.get_by_version(target_version)
                target_sections = old.sections if old is not None else empty_profile_sections()
                reason = f"回滚画像至版本 v{target_version}"
            content_md = render_profile_markdown(target_sections)
            diff_md = compute_profile_diff(
                current.sections if current is not None else None, target_sections
            )
            saved = await uow.profiles.add_version(
                sections=target_sections,
                content_md=content_md,
                diff_md=diff_md,
                reason=reason,
                created_by=ProfileCreatedBy.ROLLBACK,
                based_on_version=current.version if current is not None else None,
                now=now,
            )
            await uow.commit()
        return saved
