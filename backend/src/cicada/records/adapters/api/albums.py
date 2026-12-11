"""相册接口（照片相册设计 §6）。

| 接口 | 说明 |
|---|---|
| ``GET /albums`` | 相册列表（按结束时间倒序），另带 ``organizing`` |
| ``POST /albums/organize`` | 现在整理：入队整理任务 |
| ``GET /albums/{album_id}`` | 相册详情：照片按拍摄时间正序，重复的折叠 |
| ``PATCH /albums/{album_id}`` | 改名 |
| ``DELETE /albums/{album_id}`` | 解散 |
| ``DELETE /albums/{album_id}/photos/{record_id}`` | 移出一张照片（连同折叠在它下面的重复照片） |
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query, status
from fastapi.responses import JSONResponse
from pydantic import Field

from cicada.platform.api import ApiModel, ApiResponse, ok
from cicada.records.app.albums import (
    AlbumDetailView,
    AlbumListView,
    DissolveAlbum,
    DissolveResult,
    GetAlbum,
    ListAlbums,
    RemoveAlbumPhoto,
    RemovePhotoResult,
    RenameAlbum,
    StartOrganizeAlbums,
)

type AlbumIdPath = Annotated[int, Path(ge=1, le=2**63 - 1, description="相册 ID")]
type RecordIdPath = Annotated[int, Path(ge=1, le=2**63 - 1, description="记录 ID")]


# ---------------------------------------------------------------------------
# 请求与响应
# ---------------------------------------------------------------------------


class AlbumSummaryOut(ApiModel):
    """相册列表的一项。"""

    id: str
    title: str
    summary: str
    started_at: datetime = Field(description="最早一张照片的拍摄时间")
    ended_at: datetime = Field(description="最晚一张")
    photo_count: int = Field(description="照片数（不含折叠的重复照片）")
    cover_record_id: str | None = Field(description="封面：最早一张照片的记录 ID")


class AlbumPageOut(ApiModel):
    """一页相册。"""

    items: list[AlbumSummaryOut]
    total: int
    page: int
    page_size: int
    organizing: bool = Field(description="整理任务是否在排队或执行")

    @classmethod
    def from_view(cls, view: AlbumListView) -> "AlbumPageOut":
        """结果对象 → 响应。"""
        return cls(
            items=[
                AlbumSummaryOut(
                    id=str(item.id),
                    title=item.title,
                    summary=item.summary,
                    started_at=item.started_at,
                    ended_at=item.ended_at,
                    photo_count=item.photo_count,
                    cover_record_id=None
                    if item.cover_record_id is None
                    else str(item.cover_record_id),
                )
                for item in view.items
            ],
            total=view.total,
            page=view.page,
            page_size=view.page_size,
            organizing=view.organizing,
        )


class AlbumPhotoOut(ApiModel):
    """相册里显示的一张照片。"""

    record_id: str
    title: str
    shot_at: datetime = Field(description="拍摄时间（没有时是记下的时间）")
    duplicates: list[str] = Field(description="折叠在这张下面的重复照片（记录 ID）")


class AlbumDetailOut(ApiModel):
    """相册详情。"""

    id: str
    title: str
    summary: str
    title_by_user: bool = Field(description="用户改过名（自动整理不再改标题）")
    started_at: datetime
    ended_at: datetime
    photos: list[AlbumPhotoOut] = Field(description="按拍摄时间正序")

    @classmethod
    def from_view(cls, view: AlbumDetailView) -> "AlbumDetailOut":
        """结果对象 → 响应。"""
        return cls(
            id=str(view.id),
            title=view.title,
            summary=view.summary,
            title_by_user=view.title_by_user,
            started_at=view.started_at,
            ended_at=view.ended_at,
            photos=[
                AlbumPhotoOut(
                    record_id=str(p.record_id),
                    title=p.title,
                    shot_at=p.shot_at,
                    duplicates=[str(d) for d in p.duplicates],
                )
                for p in view.photos
            ],
        )


class RenameAlbumIn(ApiModel):
    """改名。"""

    title: str = Field(description="新标题（1–30 字）")


class OrganizeOut(ApiModel):
    """现在整理的结果。"""

    queued: bool = Field(description="false 表示已经有整理任务在排队或执行")


class RemovePhotoOut(ApiModel):
    """移出照片的结果。"""

    removed: list[str] = Field(description="移出的照片（含折叠在它下面的重复照片）")
    album_deleted: bool = Field(description="相册空了，已删除")

    @classmethod
    def from_result(cls, result: RemovePhotoResult) -> "RemovePhotoOut":
        """结果对象 → 响应。"""
        return cls(removed=[str(r) for r in result.removed], album_deleted=result.album_deleted)


class DissolveAlbumOut(ApiModel):
    """解散的结果。"""

    id: str
    photos: int = Field(description="移出的照片数（含重复）")

    @classmethod
    def from_result(cls, result: DissolveResult) -> "DissolveAlbumOut":
        """结果对象 → 响应。"""
        return cls(id=str(result.album_id), photos=result.photos)


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlbumsRoutes:
    """路由用到的用例。"""

    list_albums: ListAlbums
    get: GetAlbum
    rename: RenameAlbum
    remove_photo: RemoveAlbumPhoto
    dissolve: DissolveAlbum
    organize: StartOrganizeAlbums


def build_albums_router(routes: AlbumsRoutes) -> APIRouter:
    """组装相册路由（用例由 ``module.py`` 创建后传入）。"""
    router = APIRouter(prefix="/albums", tags=["albums"])

    @router.get("", summary="相册列表", response_model=ApiResponse[AlbumPageOut])
    async def list_albums(
        page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
        page_size: Annotated[
            int, Query(alias="pageSize", ge=1, le=100, description="每页条数，最大 100")
        ] = 20,
    ) -> JSONResponse:
        return ok(AlbumPageOut.from_view(await routes.list_albums(page, page_size)))

    @router.post(
        "/organize",
        summary="现在整理照片（入队整理任务）",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=ApiResponse[OrganizeOut],
    )
    async def organize() -> JSONResponse:
        queued = await routes.organize()
        return ok(OrganizeOut(queued=queued), status_code=status.HTTP_202_ACCEPTED)

    @router.get("/{album_id}", summary="相册详情", response_model=ApiResponse[AlbumDetailOut])
    async def get_album(album_id: AlbumIdPath) -> JSONResponse:
        return ok(AlbumDetailOut.from_view(await routes.get(album_id)))

    @router.patch("/{album_id}", summary="相册改名", response_model=ApiResponse[AlbumDetailOut])
    async def rename_album(album_id: AlbumIdPath, body: RenameAlbumIn) -> JSONResponse:
        return ok(AlbumDetailOut.from_view(await routes.rename(album_id, body.title)))

    @router.delete(
        "/{album_id}",
        summary="解散相册（照片留在库里，以后不再自动归组）",
        response_model=ApiResponse[DissolveAlbumOut],
    )
    async def dissolve_album(album_id: AlbumIdPath) -> JSONResponse:
        return ok(DissolveAlbumOut.from_result(await routes.dissolve(album_id)))

    @router.delete(
        "/{album_id}/photos/{record_id}",
        summary="把一张照片移出相册（以后不再自动归组）",
        response_model=ApiResponse[RemovePhotoOut],
    )
    async def remove_photo(album_id: AlbumIdPath, record_id: RecordIdPath) -> JSONResponse:
        return ok(RemovePhotoOut.from_result(await routes.remove_photo(album_id, record_id)))

    return router
