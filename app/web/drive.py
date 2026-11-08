"""D2 云空间页面：列表/网格、面包屑、详情抽屉、回收站变体。

页面只做「解析 query → 取上下文 → 渲染」，所有权限与数据在服务层。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import ctx, get_db, media_user, render, require_user
from app.errors import NotFoundError
from app.models.file import OWNER_SPACE, OWNER_USER, FileNode
from app.models.user import User
from app.services import file as filesvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import stats

router = APIRouter()

VIEW_MODES = ("list", "grid")
TRASH_BANNER = "回收站内文件仍占用配额 {size}，清空后释放"


async def _resolve_owner(
    db: AsyncSession, user: User, space: int | None
) -> tuple[str, int, str, str, object | None, int]:
    """解析归属：个人空间或共享空间；返回 (owner_type, owner_id, root_label, root_href, space_obj, mask)。"""
    if space:
        space_obj = await permsvc.require_space(db, int(space), user, permsvc.VIEW)
        mask = await permsvc.space_mask(db, int(space), user)
        return (
            OWNER_SPACE,
            int(space),
            space_obj.name,
            f"/drive?space={space}&folder=",
            space_obj,
            mask,
        )
    return OWNER_USER, user.id, "云空间", "/drive?folder=", None, permsvc.ALL_ACTIONS


def _base_qs(space_id: int | None, folder: int | None) -> str:
    """拼接保留 owner 上下文的 query 前缀（供视图切换/排序链接复用）。"""
    parts: list[str] = []
    if space_id:
        parts.append(f"space={space_id}")
    if folder:
        parts.append(f"folder={folder}")
    return ("&".join(parts) + "&") if parts else ""


async def _panel_item(
    db: AsyncSession, user: User, panel_id: int | None, owner_type: str, owner_id: int
) -> filesvc.ItemView | None:
    """`?panel={id}` 详情抽屉的数据。"""
    if not panel_id:
        return None
    node = await permsvc.require_node(db, panel_id, user, permsvc.VIEW)
    if node.owner_type != owner_type or node.owner_id != owner_id:
        raise NotFoundError()
    counts_map = await filesvc.child_counts(db, [node.id]) if node.is_dir else {}
    items = filesvc.build_items(db, [node], counts_map)
    return items[0] if items else None


@router.api_route("/thumb/{node_id}", methods=["GET", "HEAD"], name="drive_thumb")
async def file_thumbnail(
    node_id: int,
    request: Request,
    user: User = Depends(media_user),
    db: AsyncSession = Depends(get_db),
):
    """图片缩略图（160px 高，seed 阶段用 Pillow 生成）。

    登录态校验走 `media_user`：未登录 **401 JSON**（不是 302，避免 `<img>` 拿到 HTML 变成破图）。

    权限与文件下载一致走 `require_readable_node`：非成员看到的是 404 而不是 403。
    同时支持 `HEAD`（`curl -I` 探活只回响应头，不回正文）。
    """
    node = await permsvc.require_readable_node(db, node_id, user)
    data, mime = await filesvc.open_thumbnail(db, node)
    headers = {
        "Cache-Control": "private, max-age=3600",
        "Content-Length": str(len(data)),
    }
    if request.method == "HEAD":
        return Response(status_code=200, media_type=mime, headers=headers)
    return Response(content=data, media_type=mime, headers=headers)


@router.get("/drive", name="drive")
async def drive_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    folder: int | None = None,
    space: int | None = None,
    view: str = "list",
    sort: str = "-mtime",
    q: str = "",
    type: str | None = None,
    panel: int | None = None,
):
    """D2/M2：目录列表 + 详情抽屉（`?panel=` 可深链）。"""
    owner_type, owner_id, root_label, root_href, space_obj, mask = await _resolve_owner(
        db, user, space
    )
    if folder:
        parent = await permsvc.require_node(db, folder, user, permsvc.VIEW)
        if parent.owner_type != owner_type or parent.owner_id != owner_id:
            raise NotFoundError()
        if not parent.is_dir:
            raise NotFoundError()

    data = await filesvc.dir_view(
        db,
        owner_type,
        owner_id,
        folder,
        sort=sort,
        q=q,
        type_=type,
        mode=view if view in VIEW_MODES else "list",
        root_label=root_label,
        root_href=root_href,
    )
    quota_view = await quotasvc.account(db, owner_type, owner_id)
    spaces = await stats.spaces_of_user(db, user.id)
    panel_item = await _panel_item(db, user, panel, owner_type, owner_id)
    base_qs = _base_qs(space_obj.id if space_obj else None, folder)

    context = ctx(
        request,
        user=user,
        page_title=root_label,
        base_qs=base_qs,
        active_nav="drive",
        spaces=spaces,
        quota=quota_view,
        dirview=data,
        space_obj=space_obj,
        space_id=space_obj.id if space_obj else None,
        owner_type=owner_type,
        owner_id=owner_id,
        root_label=root_label,
        root_href=root_href,
        folder_id=folder,
        view=data.mode,
        sort=sort,
        query=q,
        type_filter=type or "",
        sort_options=filesvc.sort_options(sort),
        panel=panel_item,
        panel_id=panel,
        can_upload=bool(mask & permsvc.UPLOAD),
        can_edit=bool(mask & permsvc.EDIT),
        can_delete=bool(mask & permsvc.DELETE),
        can_share=bool(mask & permsvc.RESHARE),
        trash_mode=False,
    )
    return render(request, "drive/index.html", context)


@router.get("/drive/trash", name="drive_trash")
async def trash_page(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
    space: int | None = None,
    view: str = "list",
    panel: int | None = None,
):
    """回收站：同一模板的变体（横幅 + 还原/彻底删除）。"""
    owner_type, owner_id, root_label, root_href, space_obj, mask = await _resolve_owner(
        db, user, space
    )
    data = await filesvc.dir_view(
        db, owner_type, owner_id, None, mode=view, trash=True, root_label=f"{root_label} / 回收站"
    )
    quota_view = await quotasvc.account(db, owner_type, owner_id)
    spaces = await stats.spaces_of_user(db, user.id)
    panel_item = await _panel_item(db, user, panel, owner_type, owner_id)

    context = ctx(
        request,
        user=user,
        page_title="回收站",
        base_qs=_base_qs(space_obj.id if space_obj else None, None),
        active_nav="trash",
        spaces=spaces,
        quota=quota_view,
        dirview=data,
        space_obj=space_obj,
        space_id=space_obj.id if space_obj else None,
        owner_type=owner_type,
        owner_id=owner_id,
        root_label=root_label,
        root_href=root_href,
        folder_id=None,
        view=data.mode,
        sort="-mtime",
        query="",
        type_filter="",
        sort_options=filesvc.sort_options("-mtime"),
        panel=panel_item,
        panel_id=panel,
        can_upload=False,
        can_edit=False,
        can_delete=bool(mask & permsvc.DELETE),
        can_share=False,
        trash_mode=True,
        trash_banner=TRASH_BANNER.format(size=quota_view.trash_text),
        trash_count=len(data.items),
    )
    return render(request, "drive/index.html", context)


__all__ = ["router"]
