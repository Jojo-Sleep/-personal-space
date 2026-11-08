"""文件接口：列表、详情、上传、新建文件夹、重命名/移动、软删/还原/彻底删除、下载。

所有路由只做参数解析 → 调 `services/{file,permission,quota,audit}` → 返回 `{code,data,message}`。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time
from app.deps import get_db
from app.errors import NotFoundError, ValidationError
from app.models.file import OWNER_SPACE, OWNER_USER, FileNode
from app.models.ops import ACT_FILE_DELETE, ACT_FILE_RESTORE, ACT_FILE_UPLOAD
from app.models.user import User
from app.services import audit as auditsvc
from app.services import file as filesvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import stats as statsvc
from app.services import storage as storagesvc
from app.security import humanize_bytes

from app.api import api_user, json_err, json_ok  # noqa: E402

router = APIRouter()

FILE_TOO_LARGE = "FILE_TOO_LARGE"


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}


def _owner_label(owner_type: str, owner_id: int, user: User) -> str:
    """活动流里用的归属文案。"""
    if owner_type == OWNER_SPACE:
        return "共享空间"
    return f"{user.display_name}的个人空间"


async def _guard_owner(
    db: AsyncSession,
    user: User,
    owner_type: str,
    owner_id: int | None,
    action: int,
) -> tuple[str, int]:
    """校验归属与动作权限，返回规范化后的 (owner_type, owner_id)。"""
    if owner_type == OWNER_SPACE:
        if not owner_id:
            raise ValidationError("缺少空间 ID")
        await permsvc.require_space(db, int(owner_id), user, action)
        return OWNER_SPACE, int(owner_id)
    if owner_id and int(owner_id) != user.id:
        raise NotFoundError()
    return OWNER_USER, user.id


async def _guard_parent(
    db: AsyncSession, user: User, parent_id: int | None, owner_type: str, owner_id: int, action: int
) -> None:
    """校验父目录可写且归属一致。"""
    if not parent_id:
        if owner_type == OWNER_USER:
            return
        await permsvc.require_space(db, owner_id, user, action)
        return
    node = await permsvc.require_node(db, parent_id, user, action)
    if not node.is_dir:
        raise ValidationError("目标不是文件夹")
    if node.owner_type != owner_type or node.owner_id != owner_id:
        raise ValidationError("归属不一致")


async def _quota_payload(db: AsyncSession, owner_type: str, owner_id: int) -> dict[str, Any]:
    """返回给前端刷新配额条的数据。"""
    view = await quotasvc.account(db, owner_type, owner_id)
    return view.as_dict()


@router.get("/files")
async def list_files(
    request: Request,
    owner_type: str = OWNER_USER,
    owner_id: int | None = None,
    folder: int | None = None,
    view: str = "list",
    sort: str = "-mtime",
    q: str = "",
    type: str | None = None,
    space: int | None = None,
    trash: int = 0,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """目录列举（列表/网格、排序、搜索、类型过滤、共享空间、回收站）。

    - `space={id}` 时切到共享空间视图（权限走 `permission.require_space`）；
    - `trash=1` 时列回收站，`masks` 只保留 `can_delete`，并附 `trash_banner`；
    - `masks` / `root` / `spaces` / `sort_options` / `view` 是 SPA 新增的语义字段，
      把原 `web/drive.py` 里的权限位与根路径搬到接口层。
    """
    trash_mode = bool(trash)
    space_obj = None
    if space:
        space_obj = await permsvc.require_space(db, int(space), user, permsvc.VIEW)
        otype, oid = OWNER_SPACE, int(space)
        mask = await permsvc.space_mask(db, int(space), user)
        root_label = space_obj.name
        root_href = f"/drive?space={space}&folder="
    else:
        otype, oid = await _guard_owner(db, user, owner_type, owner_id, permsvc.VIEW)
        mask = permsvc.ALL_ACTIONS
        root_label = "云空间"
        root_href = "/drive?folder="

    if folder and not trash_mode:
        node = await permsvc.require_node(db, folder, user, permsvc.VIEW)
        if node.owner_type != otype or node.owner_id != oid or not node.is_dir:
            raise NotFoundError()

    if trash_mode:
        data = await filesvc.dir_view(
            db,
            otype,
            oid,
            None,
            mode="list",
            trash=True,
            root_label=f"{root_label} / 回收站",
            root_href=root_href,
        )
        masks = {
            "can_upload": False,
            "can_edit": False,
            "can_delete": bool(mask & permsvc.DELETE),
            "can_share": False,
        }
    else:
        data = await filesvc.dir_view(
            db,
            otype,
            oid,
            folder,
            sort=sort,
            q=q,
            type_=type,
            mode=view if view in ("list", "grid") else "list",
            root_label=root_label,
            root_href=root_href,
        )
        masks = {
            "can_upload": bool(mask & permsvc.UPLOAD),
            "can_edit": bool(mask & permsvc.EDIT),
            "can_delete": bool(mask & permsvc.DELETE),
            "can_share": bool(mask & permsvc.RESHARE),
        }

    quota_view = await quotasvc.account(db, otype, oid)
    spaces = await statsvc.spaces_of_user(db, user.id)
    payload: dict[str, Any] = {
        "items": [
            {
                "id": item.node.id,
                "name": item.node.name,
                "is_dir": bool(item.node.is_dir),
                "icon": item.icon,
                "size": int(item.node.size or 0),
                "size_text": item.size_text,
                "time_text": item.time_text,
                "status_label": item.status_label,
                "shared": item.shared,
                "child_count": item.child_count,
                "mime_label": item.mime_label,
                "origin_text": item.origin_text,
                "days_left": item.days_left,
                "href": f"/drive?folder={item.node.id}" if item.node.is_dir else "",
            }
            for item in data.items
        ],
        "breadcrumb": data.breadcrumb,
        "total": data.total,
        "quota": quota_view.as_dict(),
        "masks": masks,
        "root": {
            "label": root_label,
            "href": root_href,
            "space_id": int(space) if space else None,
            "owner_type": otype,
            "owner_id": oid,
        },
        "spaces": [
            {
                "id": item.id,
                "name": item.name,
                "member_count": int(item.member_count or 0),
            }
            for item in spaces
        ],
        "sort_options": filesvc.sort_options("-mtime" if trash_mode else sort),
        "view": data.mode,
        "trash": trash_mode,
    }
    if trash_mode:
        payload["trash_banner"] = f"回收站内文件仍占用配额 {quota_view.trash_text}，清空后释放"
        payload["trash_count"] = len(data.items)
    return json_ok(payload)



@router.get("/files/{node_id}")
async def file_detail(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """抽屉全字段（含面包屑、共享标签、图片尺寸）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    crumbs = await filesvc.breadcrumb(db, node)
    return json_ok(
        {
            "id": node.id,
            "name": node.name,
            "is_dir": bool(node.is_dir),
            "icon": filesvc.icon_of(node),
            "mime": node.mime,
            "mime_label": filesvc.type_label(node),
            "size": int(node.size or 0),
            "size_text": "—" if node.is_dir else humanize_bytes(node.size),
            "created_text": _file_time(node.created_at),
            "updated_text": _file_time(node.updated_at),
            "status_label": node.status_label,
            "shared": bool(node.is_shared),
            "shared_label": node.shared_label or "",
            "image_w": node.image_w,
            "image_h": node.image_h,
            "thumb_url": (
                f"/thumb/{node.id}" if node.thumb_key and not node.is_dir else ""
            ),
            "breadcrumb": crumbs,
        }
    )


def _file_time(value) -> str:
    """列表/抽屉统一时间口径。"""
    from app.db.base import file_time

    return file_time(value)


@router.post("/files/upload")
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    owner_type: str = Form(OWNER_USER),
    owner_id: int | None = Form(None),
    parent_id: int | None = Form(None),
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """上传单个文件（≤ UPLOAD_MAX_MB，落盘 + 记账 + 活动流）。"""
    otype, oid = await _guard_owner(db, user, owner_type, owner_id, permsvc.UPLOAD)
    await _guard_parent(db, user, parent_id, otype, oid, permsvc.UPLOAD)

    filename = file.filename or "未命名"
    data = await storagesvc.read_upload(file, settings.UPLOAD_MAX_MB * 1024 * 1024)
    node = await filesvc.upload(
        db,
        owner_type=otype,
        owner_id=oid,
        parent_id=parent_id,
        filename=filename,
        data=data,
        created_by=user.id,
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_FILE_UPLOAD,
        target_type="file",
        target_id=node.id,
        title=f"上传了 {node.name}",
        detail={"size": node.size, "owner": _owner_label(otype, oid, user)},
        space_id=oid if otype == OWNER_SPACE else None,
    )
    return json_ok(
        {
            "node_id": node.id,
            "name": node.name,
            "size": node.size,
            "size_text": humanize_bytes(node.size),
            "quota": await _quota_payload(db, otype, oid),
        }
    )


@router.post("/folders")
async def create_folder(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建文件夹（viewer 角色会被 403 拦截）。"""
    body = await _payload(request)
    owner_type = str(body.get("owner_type", OWNER_USER))
    owner_id = body.get("owner_id")
    parent_id = body.get("parent_id")
    name = str(body.get("name", "")).strip()

    otype, oid = await _guard_owner(
        db, user, owner_type, int(owner_id) if owner_id else None, permsvc.UPLOAD
    )
    await _guard_parent(
        db, user, int(parent_id) if parent_id else None, otype, oid, permsvc.UPLOAD
    )
    node = await filesvc.create_folder(
        db,
        owner_type=otype,
        owner_id=oid,
        parent_id=int(parent_id) if parent_id else None,
        name=name,
        created_by=user.id,
    )
    return json_ok({"node_id": node.id, "name": node.name})


@router.post("/files/{node_id}")
async def modify_file(
    node_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """重命名 / 移动。"""
    body = await _payload(request)
    action = str(body.get("action", ""))
    if action == "rename":
        node = await permsvc.require_node(db, node_id, user, permsvc.EDIT)
        await filesvc.rename(db, node, str(body.get("name", "")))
    elif action == "move":
        node = await permsvc.require_node(db, node_id, user, permsvc.EDIT)
        parent_id = body.get("parent_id")
        await filesvc.move(db, node, int(parent_id) if parent_id else None)
    else:
        return json_err("VALIDATION_ERROR", "未知操作", 422)
    return json_ok({"ok": True})


@router.delete("/files/{node_id}")
async def delete_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """软删除（进回收站，配额总量不变）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.DELETE)
    otype, oid = node.owner_type, node.owner_id
    await filesvc.soft_delete(db, node)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_FILE_DELETE,
        target_type="file",
        target_id=node_id,
        title=f"移入回收站 {node.name}",
        space_id=oid if otype == OWNER_SPACE else None,
    )
    return json_ok({"ok": True, "node_id": node_id, "quota": await _quota_payload(db, otype, oid)})


@router.post("/files/{node_id}/restore")
async def restore_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """从回收站还原。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.DELETE)
    await filesvc.restore(db, node)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_FILE_RESTORE,
        target_type="file",
        target_id=node_id,
        title=f"还原了 {node.name}",
        space_id=node.owner_id if node.owner_type == OWNER_SPACE else None,
    )
    return json_ok({"ok": True, "quota": await _quota_payload(db, node.owner_type, node.owner_id)})


@router.delete("/files/{node_id}/purge")
async def purge_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """彻底删除（真正释放配额）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.DELETE)
    otype, oid = node.owner_type, node.owner_id
    freed = await filesvc.purge(db, node)
    return json_ok(
        {
            "ok": True,
            "freed_bytes": freed,
            "quota": await _quota_payload(db, otype, oid),
        }
    )


@router.post("/files/trash/empty")
async def empty_trash(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """清空回收站。"""
    body = await _payload(request)
    owner_type = str(body.get("owner_type", OWNER_USER))
    owner_id = body.get("owner_id")
    otype, oid = await _guard_owner(
        db, user, owner_type, int(owner_id) if owner_id else None, permsvc.DELETE
    )
    freed = await filesvc.empty_trash(db, otype, oid)
    return json_ok({"ok": True, "freed_bytes": freed, "quota": await _quota_payload(db, otype, oid)})


@router.get("/files/{node_id}/download")
async def download_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """应用内流式下载（`Content-Disposition` 用原始文件名）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.DOWNLOAD)
    stream = await filesvc.open_download(db, node)
    from urllib.parse import quote

    disposition = f"attachment; filename*=UTF-8''{quote(stream.filename)}"
    return StreamingResponse(
        stream.chunks(),
        media_type=stream.mime,
        # 不声明 Content-Length：演示版返回的是占位内容，真实长度与元数据不同，
        # 声明会误导浏览器判定「下载被截断」。
        headers={
            "Content-Disposition": disposition,
            "Accept-Ranges": "bytes",
            "X-Demo-Size": str(stream.size),
        },
    )


__all__ = ["router", "FILE_TOO_LARGE"]
