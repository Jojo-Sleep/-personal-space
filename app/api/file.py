"""文件接口：列表、详情、上传、新建文件夹、重命名/移动、软删/还原/彻底删除、下载。

所有路由只做参数解析 → 调 `services/{file,permission,quota,audit}` → 返回 `{code,data,message}`。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.deps import get_db
from app.errors import NotFoundError, ValidationError
from app.models.file import OWNER_SPACE, OWNER_USER
from app.models.ops import ACT_FILE_DELETE, ACT_FILE_RESTORE, ACT_FILE_UPLOAD
from app.models.user import User
from app.services import audit as auditsvc
from app.services import file as filesvc
from app.services import office as officesvc
from app.services import permission as permsvc
from app.services import quota as quotasvc
from app.services import stats as statsvc
from app.services import storage as storagesvc
from app.security import humanize_bytes

from app.api import api_user, json_err, json_ok  # noqa: E402

router = APIRouter()

# 文本预览上限 64 KB（够看前几百行，又不会把 10 MB 日志塞进 JSON）
PREVIEW_LIMIT = 64 * 1024

# 可以按文本预览的 MIME（`text/*` 之外的白名单）
TEXT_MIMES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/javascript",
        "application/x-yaml",
        "application/yaml",
        "application/sql",
        "application/x-sh",
        "image/svg+xml",  # SVG 只预览源码，绝不当图片或 HTML 内联
    }
)

# 扩展名兜底（很多上传件的 MIME 是 application/octet-stream）
TEXT_EXTS = frozenset(
    {
        "txt", "md", "markdown", "json", "csv", "log", "yml", "yaml", "toml",
        "ini", "conf", "cfg", "py", "js", "ts", "vue", "css", "scss", "html",
        "htm", "xml", "sql", "sh", "bat", "ps1", "java", "go", "rs", "c", "h",
    }
)


def _is_text_like(node: Any) -> bool:
    """是否按纯文本预览（MIME 优先，扩展名兜底）。"""
    mime = (node.mime or "").lower()
    if mime.startswith("text/"):
        return True
    if mime in TEXT_MIMES:
        return True
    return node.extension in TEXT_EXTS


# `/raw` 允许 `inline` 的 MIME 白名单（其余一律 `attachment`）。
# 关键是把 HTML / XML / SVG 排除在外：它们能被浏览器当页面或可执行矢量执行，
# 一旦以 inline 返回就是存储型 XSS。
INLINE_BLOCKED = frozenset({"text/html", "text/xml", "image/svg+xml"})


def _inline_disposition(name: str, mime: str) -> str:
    """按 MIME 决定 `inline` 还是 `attachment`。"""
    lowered = (mime or "").lower()
    allowed = (
        lowered.startswith("image/")
        or lowered.startswith("audio/")
        or lowered.startswith("video/")
        or lowered.startswith("text/")
        or lowered == "application/pdf"
    )
    kind = "inline" if allowed and lowered not in INLINE_BLOCKED else "attachment"
    return f"{kind}; filename*=UTF-8''{quote(name)}"


def _parse_range(value: str, total: int) -> tuple[int, int] | None:
    """解析单段 `Range: bytes=...`，返回闭区间 `(start, end)`。

    只处理第一个区间（多区间请求退回整段响应即可）；越界或语法错误返回 `None`，
    由调用方回 `416`。iOS Safari 播放视频必须拿到 `206`，否则直接拒绝播放。
    后缀写法 `bytes=-500`（最后 500 字节）也要支持，Safari 探针会发它。
    """
    lowered = (value or "").strip().lower()
    if not lowered.startswith("bytes=") or total <= 0:
        return None
    spec = lowered[len("bytes=") :].split(",")[0].strip()
    if "-" not in spec:
        return None
    head, tail = spec.split("-", 1)
    try:
        if not head:
            length = int(tail)
            if length <= 0:
                return None
            start, end = max(total - length, 0), total - 1
        else:
            start = int(head)
            end = int(tail) if tail else total - 1
    except ValueError:
        return None
    if start < 0 or start >= total or end < start:
        return None
    return start, min(end, total - 1)


def _read_preview(key: str, limit: int) -> tuple[bytes, bool]:
    """同步读取预览字节（在线程池里执行，避免阻塞事件循环）。"""
    store = storagesvc.get_storage()
    buffer = bytearray()
    for chunk in store.open_stream(key):
        if len(buffer) + len(chunk) > limit:
            buffer.extend(chunk[: limit - len(buffer)])
            return bytes(buffer), True
        buffer.extend(chunk)
    return bytes(buffer), False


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
    """节点详情全字段（含面包屑、共享标签、图片尺寸），预览栏与查看窗口都用它。"""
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
    """列表与详情统一时间口径。"""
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
    node = await filesvc.upload_stream(
        db,
        owner_type=otype,
        owner_id=oid,
        parent_id=parent_id,
        filename=filename,
        upload=file,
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


@router.post("/files/doc")
async def create_document(
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """新建在线文档（Word / Excel / PPT / 纯文本）。

    ⚠️ 路由顺序敏感：本路由**必须**声明在 `POST /files/{node_id}` 之前，
    否则 `/api/files/doc` 会被当成 `node_id="doc"` 匹配走重命名/移动，
    返回 422（FastAPI 按注册顺序取第一个匹配的路由）。

    `kind` 用白名单校验而不是交给 Pydantic：本项目其余接口统一走
    `_payload()` + 手工校验，保持同一套错误码与文案。
    """
    body = await _payload(request)
    owner_type = str(body.get("owner_type", OWNER_USER))
    owner_id = body.get("owner_id")
    parent_id = body.get("parent_id")
    kind = str(body.get("kind") or "").strip().lower()
    name = str(body.get("name") or "").strip()

    if not officesvc.is_doc_kind(kind):
        return json_err(
            "VALIDATION_ERROR",
            f"不支持的文档类型：{kind or '(空)'}，可选 {'/'.join(officesvc.DOC_KINDS)}",
            422,
        )

    otype, oid = await _guard_owner(
        db, user, owner_type, int(owner_id) if owner_id else None, permsvc.UPLOAD
    )
    pid = int(parent_id) if parent_id else None
    await _guard_parent(db, user, pid, otype, oid, permsvc.UPLOAD)

    node = await filesvc.create_document(
        db,
        owner_type=otype,
        owner_id=oid,
        parent_id=pid,
        kind=kind,
        name=name,
        created_by=user.id,
    )
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_FILE_UPLOAD,
        target_type="file",
        target_id=node.id,
        title=f"新建了 {node.name}",
        detail={"kind": kind, "owner": _owner_label(otype, oid, user)},
        space_id=oid if otype == OWNER_SPACE else None,
    )
    return json_ok(
        {
            "node_id": node.id,
            "name": node.name,
            "kind": kind,
            "size": int(node.size or 0),
            "size_text": humanize_bytes(node.size),
            "quota": await _quota_payload(db, otype, oid),
        }
    )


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


@router.post("/files/{node_id}/copy")
async def copy_file(
    node_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """复制节点到指定目录（资源管理器里的「复制 + 粘贴」）。

    权限是**两个方向的合取**：源节点要 `VIEW`（能看见才能复制），
    目标目录要 `UPLOAD`（往这里写）。只在同一归属内复制——跨空间复制会让
    「可见性」变成一条新的授权通道，属于共享/转移的范畴，不该由复制顺手完成。
    """
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    body = await _payload(request)
    parent_id = body.get("parent_id")
    pid = int(parent_id) if parent_id else None

    await _guard_parent(db, user, pid, node.owner_type, node.owner_id, permsvc.UPLOAD)

    copy = await filesvc.copy_node(db, node, parent_id=pid, created_by=user.id)
    await auditsvc.record_activity(
        db,
        actor_id=user.id,
        actor_name=user.display_name,
        action=ACT_FILE_UPLOAD,
        target_type="file",
        target_id=copy.id,
        title=f"复制了 {node.name}",
        detail={"size": int(copy.size or 0), "owner": _owner_label(node.owner_type, node.owner_id, user)},
        space_id=node.owner_id if node.owner_type == OWNER_SPACE else None,
    )
    return json_ok(
        {
            "node_id": copy.id,
            "name": copy.name,
            "size": int(copy.size or 0),
            "size_text": humanize_bytes(copy.size),
            "quota": await _quota_payload(db, node.owner_type, node.owner_id),
        }
    )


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


@router.get("/files/{node_id}/preview")
async def preview_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """文本类文件在线预览（空间页右栏用）。

    - 只读前 **64 KB**，超出置 `truncated=true`；
    - **必须按纯文本返回**（`text/plain`），前端用插值渲染：
      若把内容当 HTML 渲染，用户上传的 SVG 会变成存储型 XSS；
    - 种子里的假文件没有真实字节，返回与 `open_download` 同源的占位文本。
    """
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    if node.is_dir:
        return json_err("VALIDATION_ERROR", "文件夹不支持预览", 422)

    mime = (node.mime or "").lower()
    base = {"kind": "unsupported", "id": node.id, "name": node.name, "mime": mime}
    if not _is_text_like(node):
        return json_ok({**base, "text": "", "truncated": False, "size_text": humanize_bytes(int(node.size or 0))})

    store = storagesvc.get_storage()
    truncated = False
    if node.storage_key and store.exists(node.storage_key):
        raw, truncated = await anyio.to_thread.run_sync(
            _read_preview, node.storage_key, PREVIEW_LIMIT
        )
    else:
        raw = storagesvc.placeholder_bytes(node.name, int(node.size or 0), node.mime or "")

    return json_ok(
        {
            **base,
            "kind": "text",
            "text": raw.decode("utf-8", errors="replace"),
            "truncated": truncated,
            "size_text": humanize_bytes(int(node.size or 0)),
        }
    )


async def _can_edit(db: AsyncSession, node: Any, user: User) -> bool:
    """当前用户对该节点是否具备 EDIT 位（个人空间恒真，空间走成员掩码）。

    为什么不放在服务层：`read_content()` 拿不到 `User`；而 `permission.effective_mask`
    对空间节点是按「节点级 ACL」收窄的，这里刻意用 `space_mask`（空间级）——
    在线编辑的最小单元是空间，不区分到某个节点（见架构 §5.1 的收窄规则）。
    """
    if node.owner_type == OWNER_USER:
        return True
    if node.owner_type == OWNER_SPACE:
        mask = await permsvc.space_mask(db, node.owner_id, user)
        return bool(mask & permsvc.EDIT)
    return False


@router.get("/files/{node_id}/content")
async def file_content(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """读取在线编辑所需的内容。

    `text` 是所有类型都有的纯文本视图；`html` 只有 Word 有值（受限富文本，
    后端已做白名单消毒，前端可安全 `v-html`）。Excel / PPT 保持纯文本——
    它们的编辑模型是单元格与页对象，不是 HTML。

    `editable` 是**权限**与**内容可用性**的合取：
      - 权限：个人空间恒真；共享空间要求成员掩码含 EDIT；
      - 内容：`unsupported`（zip/图片…）与占位/损坏文件即使有 EDIT 位也不可编辑，
        因为没有真实内容可写（保存只会把原文件清空）。
    `truncated`（只显示前 256 KB）**不**影响 `editable`：覆盖整份文件是明确行为。
    """
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    if node.is_dir:
        return json_err("VALIDATION_ERROR", "文件夹不支持在线编辑", 422)

    content = await filesvc.read_content(db, node)
    editable = (
        await _can_edit(db, node, user)
        and content["kind"] != officesvc.KIND_UNSUPPORTED
        and not content["placeholder"]
    )
    return json_ok(
        {
            "id": node.id,
            "name": node.name,
            "kind": content["kind"],
            "text": content["text"],
            "html": content["html"],
            "editable": editable,
            "hint": content["hint"],
            "size_text": content["size_text"],
            "truncated": content["truncated"],
        }
    )


@router.put("/files/{node_id}/content")
async def save_file_content(
    node_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """保存在线编辑的内容（整份覆盖原文件）。

    Body 两种形态（前端按类型只给一个）：
      - `{"html": "..."}`：Word 专用的受限富文本，能保住字体/字号/颜色/对齐/列表；
      - `{"text": "..."}`：原有纯文本契约，Excel / PPT / 文本一直用它。

    优先级与降级都写死在这里而不是服务层：**同时给时 html 优先**（Word 编辑器
    只会给 html），**非 Word 类型收到 html 直接忽略**并按 text 处理——
    给 `.xlsx` 塞 HTML 只会把表格写成一段带标签的烂文本。

    刻意**不写活动流**：在线编辑是高频操作（每次 Ctrl+S 一条），
    写进 D3 活动流会把真正重要的「上传/删除/共享」刷出屏幕。
    """
    node = await permsvc.require_node(db, node_id, user, permsvc.EDIT)
    if node.is_dir:
        return json_err("VALIDATION_ERROR", "文件夹不支持在线编辑", 422)

    body = await _payload(request)
    text = body.get("text")
    html = body.get("html")
    if not isinstance(text, str) and not isinstance(html, str):
        return json_err("VALIDATION_ERROR", "内容必须是字符串", 422)

    content_kind = officesvc.detect_kind(node.name, node.mime)
    if isinstance(html, str) and content_kind == officesvc.KIND_WORD:
        result = await filesvc.write_content(db, node, "", html=html)
    elif isinstance(text, str):
        result = await filesvc.write_content(db, node, text)
    else:
        # 只给了 html 但不是 Word：没有可写的纯文本，按参数错误拒绝
        return json_err("VALIDATION_ERROR", "内容必须是字符串", 422)

    return json_ok(
        {
            "ok": True,
            "kind": content_kind,
            "size": result["size"],
            "size_text": result["size_text"],
            "quota": await _quota_payload(db, node.owner_type, node.owner_id),
        }
    )


@router.get("/files/{node_id}/raw")
async def raw_file(
    node_id: int,
    request: Request,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """内联原始字节（图片放大 / 视频播放 / 音频试听专用）。

    与 `/download` 的**唯一**差别是 `Content-Disposition` 的取值：
    图片/音视频/纯文本/PDF 走 `inline`（`<img src>`、`<video src>` 只认它），
    其余类型（含 HTML / XML / SVG）一律 `attachment`，防止上传件被浏览器
    当页面或可执行矢量执行。

    三级兜底（与 `open_thumbnail` 同思路，演示库很多节点只有元数据）：
      1. 有真实对象 → 流式返回真实字节；
      2. 图片但没有对象、有缩略图 → 返回缩略图（放大不了总比破图好）；
      3. 其它（视频/音频占位文件）→ 返回占位文本，前端 `error` 事件会切成提示面板。

    `ETag` 由节点 `updated_at` + 体积派生，命中 `If-None-Match` 直接 304。

    支持单段 `Range`（`206`）：iOS Safari 的 `<video>` 强制要求分段请求，
    没有 `206` 会直接拒绝播放；同时返回 `Accept-Ranges: bytes` 让进度条可拖动。
    """
    node = await permsvc.require_node(db, node_id, user, permsvc.VIEW)
    if node.is_dir:
        return json_err("VALIDATION_ERROR", "文件夹不支持预览", 422)

    mime = node.mime or "application/octet-stream"
    # 安卓 / 微信内置浏览器不认 `video/quicktime`（iPhone 录的 .mov 常被标成它），
    # 但 H.264 的 .mov 与 MP4 是同一套容器结构，按 `video/mp4` 返回才能播放。
    if mime == "video/quicktime":
        mime = "video/mp4"
    stamp = node.updated_at or node.created_at
    etag = f'W/"{node.id}-{int(stamp.timestamp())}-{int(node.size or 0)}"'
    headers = {
        "Content-Disposition": _inline_disposition(node.name, mime),
        "Cache-Control": "private, max-age=60",
        "ETag": etag,
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    store = storagesvc.get_storage()
    if node.storage_key and store.exists(node.storage_key):
        total = store.size_of(node.storage_key)
        # 有真实对象才谈得上分段；占位内容按整段返回（本来就没法播）。
        headers["Accept-Ranges"] = "bytes"
        headers["Content-Length"] = str(total)
        parsed = _parse_range(request.headers.get("range", ""), total)
        if request.headers.get("range") and parsed is None:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{total}"},
            )
        if parsed is not None:
            start, end = parsed
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
            headers["Content-Length"] = str(end - start + 1)
            return StreamingResponse(
                store.open_range(node.storage_key, start, end),
                status_code=206,
                media_type=mime,
                headers=headers,
            )
        return StreamingResponse(
            store.open_stream(node.storage_key), media_type=mime, headers=headers
        )

    if mime.startswith("image/") and node.thumb_key:
        try:
            data, thumb_mime = await filesvc.open_thumbnail(db, node)
            return Response(content=data, media_type=thumb_mime, headers=headers)
        except NotFoundError:
            pass

    placeholder = storagesvc.placeholder_bytes(node.name, int(node.size or 0), mime)
    return Response(
        content=placeholder,
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )


@router.get("/files/{node_id}/download")
async def download_file(
    node_id: int,
    user: User = Depends(api_user),
    db: AsyncSession = Depends(get_db),
):
    """应用内流式下载（`Content-Disposition` 用原始文件名）。"""
    node = await permsvc.require_node(db, node_id, user, permsvc.DOWNLOAD)
    stream = await filesvc.open_download(db, node)

    disposition = f"attachment; filename*=UTF-8''{quote(stream.filename)}"
    return StreamingResponse(
        stream.chunks(),
        media_type=stream.mime,
        # 不声明 Content-Length：演示版返回的是占位内容，真实长度与元数据不同，
        # 声明会误导浏览器判定「下载被截断」。
        headers={
            "Content-Disposition": disposition,
            # 不声明 Accept-Ranges：本实现不支持随机读，声明它会让客户端发 206 后卡住
            "X-Demo-Size": str(stream.size),
        },
    )


__all__ = ["router"]
