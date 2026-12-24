"""memory 与 profile HTTP 路由（自进化详细设计 §6）。

- ``/memories``：列表/搜索、新建、编辑、删除、确认固定
- ``/profile``：当前画像、历史版本、编辑并锁定段落、解锁段落、手动触发重建
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, status
from fastapi.responses import JSONResponse

from cicada.memory.app.manage_memories import (
    ConfirmMemory,
    CreateMemory,
    CreateMemoryCommand,
    DeleteMemory,
    ListMemories,
    UpdateMemory,
    UpdateMemoryCommand,
)
from cicada.memory.app.ports import MemoryQuery
from cicada.memory.app.profile import (
    EditProfileSection,
    EditProfileSectionCommand,
    GetProfile,
    GetProfileVersion,
    ListProfileVersions,
    RebuildProfile,
    UnlockProfileSection,
)
from cicada.memory.domain.model import MemoryKind, MemoryStatus
from cicada.platform.api import ApiResponse, Page, PageParams, ok, page_params

from .schemas import (
    CreateMemoryIn,
    EditProfileSectionIn,
    EditProfileSectionOut,
    MemoryKindLiteral,
    MemoryOut,
    MemoryStatusLiteral,
    ProfileOut,
    ProfileSectionKeyLiteral,
    ProfileVersionSummaryOut,
    UpdateMemoryIn,
)

_MAX_ID = 2**63 - 1
type MemoryIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="记忆 ID")]
type VersionIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="画像版本 ID")]


@dataclass(frozen=True)
class MemoryRoutes:
    """路由依赖集合。"""

    list_memories: ListMemories
    create_memory: CreateMemory
    update_memory: UpdateMemory
    delete_memory: DeleteMemory
    confirm_memory: ConfirmMemory
    get_profile: GetProfile
    list_versions: ListProfileVersions
    get_version: GetProfileVersion
    edit_section: EditProfileSection
    unlock_section: UnlockProfileSection
    rebuild_profile: RebuildProfile


def build_router(deps: MemoryRoutes) -> APIRouter:
    """构建 ``/memories`` 与 ``/profile`` 路由。"""
    router = APIRouter(tags=["memory"])

    @router.get(
        "/memories",
        summary="列出或搜索长期记忆",
        response_model=ApiResponse[Page[MemoryOut]],
    )
    async def list_memories(
        params: Annotated[PageParams, Depends(page_params)],
        q: Annotated[str | None, Query(max_length=200, description="关键词")] = None,
        kind: Annotated[MemoryKindLiteral | None, Query(description="记忆类型")] = None,
        section: Annotated[ProfileSectionKeyLiteral | None, Query(description="画像章节")] = None,
        status_filter: Annotated[
            MemoryStatusLiteral | None, Query(alias="status", description="状态")
        ] = None,
    ) -> JSONResponse:
        page = await deps.list_memories(
            MemoryQuery(
                q=q,
                kind=MemoryKind(kind) if kind is not None else None,
                section=section,
                status=MemoryStatus(status_filter) if status_filter is not None else None,
                page=params.page,
                page_size=params.page_size,
            )
        )
        return ok(
            Page[MemoryOut](
                items=[MemoryOut.from_domain(m) for m in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.post(
        "/memories",
        summary="手动新建一条长期记忆",
        status_code=status.HTTP_201_CREATED,
        response_model=ApiResponse[MemoryOut],
    )
    async def create_memory(body: Annotated[CreateMemoryIn, Body()]) -> JSONResponse:
        created = await deps.create_memory(
            CreateMemoryCommand(
                content=body.content,
                kind=body.kind_enum(),
                section=body.section,
                subject=body.subject,
                importance=body.importance,
                pinned=body.pinned,
                valid_from=body.valid_from,
            )
        )
        return ok(MemoryOut.from_domain(created), status_code=status.HTTP_201_CREATED)

    @router.patch(
        "/memories/{memory_id}",
        summary="编辑记忆（改内容时自动固定）",
        response_model=ApiResponse[MemoryOut],
    )
    async def update_memory(
        memory_id: MemoryIdPath, body: Annotated[UpdateMemoryIn, Body()]
    ) -> JSONResponse:
        updated = await deps.update_memory(
            UpdateMemoryCommand(
                memory_id=memory_id,
                content=body.content,
                kind=MemoryKind(body.kind) if body.kind is not None else None,
                section=body.section,
                subject=body.subject,
                importance=body.importance,
                pinned=body.pinned,
            )
        )
        return ok(MemoryOut.from_domain(updated))

    @router.delete(
        "/memories/{memory_id}",
        summary="删除记忆（以后不再自动加回）",
        response_model=ApiResponse[None],
    )
    async def delete_memory(memory_id: MemoryIdPath) -> JSONResponse:
        await deps.delete_memory(memory_id)
        return ok(None)

    @router.post(
        "/memories/{memory_id}/confirm",
        summary="确认并固定一条自动抽取的记忆",
        response_model=ApiResponse[MemoryOut],
    )
    async def confirm_memory(memory_id: MemoryIdPath) -> JSONResponse:
        confirmed = await deps.confirm_memory(memory_id)
        return ok(MemoryOut.from_domain(confirmed))

    @router.get(
        "/profile",
        summary="获取当前用户画像",
        response_model=ApiResponse[ProfileOut],
    )
    async def get_profile() -> JSONResponse:
        return ok(ProfileOut.from_domain(await deps.get_profile()))

    @router.get(
        "/profile/versions",
        summary="画像历史版本列表",
        response_model=ApiResponse[Page[ProfileVersionSummaryOut]],
    )
    async def list_versions(params: Annotated[PageParams, Depends(page_params)]) -> JSONResponse:
        page = await deps.list_versions(page=params.page, page_size=params.page_size)
        return ok(
            Page[ProfileVersionSummaryOut](
                items=[ProfileVersionSummaryOut.from_domain(v) for v in page.items],
                total=page.total,
                page=page.page,
                page_size=page.page_size,
            )
        )

    @router.get(
        "/profile/versions/{version_id}",
        summary="获取某个画像历史版本详情",
        response_model=ApiResponse[ProfileOut],
    )
    async def get_version(version_id: VersionIdPath) -> JSONResponse:
        return ok(ProfileOut.from_domain(await deps.get_version(version_id)))

    @router.put(
        "/profile/sections/{section_key}",
        summary="编辑画像某一节并锁定",
        response_model=ApiResponse[EditProfileSectionOut],
    )
    async def edit_section(
        section_key: Annotated[ProfileSectionKeyLiteral, Path(description="章节 key")],
        body: Annotated[EditProfileSectionIn, Body()],
    ) -> JSONResponse:
        saved = await deps.edit_section(
            EditProfileSectionCommand(
                section_key=section_key, body=body.body, base_version=body.base_version
            )
        )
        return ok(
            EditProfileSectionOut(version=saved.version, section_key=section_key, locked=True)
        )

    @router.post(
        "/profile/sections/{section_key}/unlock",
        summary="解除画像某一节的锁定",
        response_model=ApiResponse[EditProfileSectionOut],
    )
    async def unlock_section(
        section_key: Annotated[ProfileSectionKeyLiteral, Path(description="章节 key")],
    ) -> JSONResponse:
        saved = await deps.unlock_section(section_key)
        return ok(
            EditProfileSectionOut(version=saved.version, section_key=section_key, locked=False)
        )

    @router.post(
        "/profile/rebuild",
        summary="立即根据当前记忆重建一次画像",
        response_model=ApiResponse[ProfileOut],
    )
    async def rebuild_now() -> JSONResponse:
        updated = await deps.rebuild_profile()
        current = updated if updated is not None else await deps.get_profile()
        return ok(ProfileOut.from_domain(current))

    return router
