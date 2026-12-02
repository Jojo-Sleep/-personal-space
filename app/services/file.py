"""文件服务：目录树查询 + 上传/下载 + 重命名/移动 + 软删/还原/彻底删除 + 搜索。

分层约束：`web/` 与 `api/` 只调本模块与 `permission.py`，不直接写 SQL。
配额口径统一走 `services/quota`：软删只搬移 used↔trash，彻底删除才释放。

在线编辑有两条落盘路径（差别只在 Word）：
  - 纯文本：`office.build_bytes(kind, text)`，Excel / PPT / 文本一直走这条；
  - 受限富文本：`office.build_docx_from_html(html)`，只给 `.docx` 用。
    为什么 Word 要单独一条：用户对文字处理器的期待是「选中一段就能改字体」，
    而纯文本只能保住「一行一段」，字体/字号/颜色/对齐/列表全丢；转换逻辑
    集中在 `office.py`（那里是唯一被测试反复往返验证的地方），本模块只负责
    选路、配额与 `storage_key` 复用，不碰 OOXML 细节。
"""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import anyio
from fastapi import UploadFile
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time, file_time
from app.errors import AppError, NotFoundError
from app.models.file import OWNER_SPACE, FileNode
from app.services import office as officesvc
from app.services import quota as quotasvc
from app.services import storage as storagesvc
from app.security import humanize_bytes

SORT_FIELDS = {
    "mtime": FileNode.updated_at,
    "ctime": FileNode.created_at,
    "size": FileNode.size,
    "name": FileNode.name,
}

SORT_LABELS = {
    "-mtime": "按修改时间",
    "name": "按名称",
    "-size": "按大小",
    "ctime": "按创建时间",
}

TYPE_FILTERS = {
    "image": "image/",
    "doc": "application/",
    "video": "video/",
    "audio": "audio/",
}

MAX_ANCESTOR_DEPTH = 8
MAX_FILENAME = 200

# 在线看内容时的读取上限：256 KB 够看几千行，
# 又不会把一个 10 MB 的日志整段塞进 JSON 响应里。
CONTENT_READ_LIMIT = 256 * 1024

# 在线保存的写入上限：8 MB。这是刻意的「防炸库」上限——
# 保存是「纯文本整份重写成 OOXML」，8 MB 文本生成的文件会膨胀数倍。
CONTENT_WRITE_LIMIT = 8 * 1024 * 1024

# 三类降级提示（前端直接展示，因此写成完整句子）
HINT_PLACEHOLDER = "演示占位文件，没有真实内容，可下载查看"
HINT_CORRUPT = "文档已损坏，无法在线编辑，可下载查看"
HINT_UNSUPPORTED = "该类型不支持在线编辑"
HINT_TRUNCATED = "仅显示前 256 KB，保存会覆盖整份文件"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ItemView:
    """列表/抽屉的一行（模板零判断，字段全部预算好）。"""

    node: FileNode
    icon: str
    size_text: str
    time_text: str
    status_label: str
    shared: bool
    child_count: int
    mime_label: str
    origin_text: str = ""
    days_left: int = 0


@dataclass(slots=True)
class DirView:
    """一次目录访问的完整上下文。"""

    items: list[ItemView] = field(default_factory=list)
    breadcrumb: list[dict[str, Any]] = field(default_factory=list)
    parent_id: int | None = None
    total: int = 0
    file_count: int = 0
    folder_count: int = 0
    sort: str = "-mtime"
    query: str = ""
    mode: str = "list"


@dataclass(slots=True)
class DownloadStream:
    """下载响应所需的四要素。"""

    filename: str
    mime: str
    size: int
    chunks: Callable[[], Iterator[bytes]]


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


def _apply_sort(stmt: Any, sort: str) -> Any:
    """把 `-mtime` / `name` / `-size` / `ctime` 翻译成 order_by。"""
    key = (sort or "-mtime").strip()
    descending = key.startswith("-")
    field_expr = SORT_FIELDS.get(key.lstrip("-"), FileNode.updated_at)
    primary = field_expr.desc() if descending else field_expr.asc()
    if field_expr is FileNode.name:
        return stmt.order_by(FileNode.is_dir.desc(), primary)
    return stmt.order_by(FileNode.is_dir.desc(), primary)


async def get_node(db: AsyncSession, node_id: int | None) -> FileNode | None:
    """按 id 取节点。"""
    if not node_id:
        return None
    return await db.get(FileNode, node_id)


async def child_counts(db: AsyncSession, node_ids: list[int]) -> dict[int, int]:
    """批量取子节点数量（避免 N+1）。"""
    ids = [int(item) for item in node_ids]
    if not ids:
        return {}
    rows = await db.execute(
        select(FileNode.parent_id, func.count())
        .where(FileNode.parent_id.in_(ids), FileNode.deleted_at.is_(None))
        .group_by(FileNode.parent_id)
    )
    return {int(parent_id): int(total) for parent_id, total in rows.all() if parent_id}


async def list_dir(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    parent_id: int | None = None,
    *,
    sort: str = "-mtime",
    q: str | None = None,
    type_: str | None = None,
    include_deleted: bool = False,
    limit: int | None = None,
) -> list[FileNode]:
    """列目录；`include_deleted=True` 时只返回回收站节点。"""
    stmt = select(FileNode).where(
        FileNode.owner_type == owner_type, FileNode.owner_id == owner_id
    )
    if include_deleted:
        stmt = stmt.where(FileNode.deleted_at.is_not(None))
        stmt = stmt.order_by(FileNode.deleted_at.desc())
    else:
        stmt = stmt.where(FileNode.deleted_at.is_(None), FileNode.parent_id.is_(parent_id))
        stmt = _apply_sort(stmt, sort)

    if q:
        stmt = stmt.where(FileNode.name.ilike(f"%{q.strip()}%"))
    if type_ and type_ in TYPE_FILTERS:
        stmt = stmt.where(FileNode.mime.like(f"{TYPE_FILTERS[type_]}%"))
    if limit:
        stmt = stmt.limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_dir(
    db: AsyncSession, owner_type: str, owner_id: int, parent_id: int | None = None
) -> tuple[int, int]:
    """返回 (文件数, 文件夹数)。"""
    rows = await db.execute(
        select(FileNode.is_dir, func.count())
        .where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
            FileNode.parent_id.is_(parent_id),
        )
        .group_by(FileNode.is_dir)
    )
    files = 0
    folders = 0
    for is_dir, total in rows.all():
        if is_dir:
            folders = int(total)
        else:
            files = int(total)
    return files, folders


async def recent_nodes(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    limit: int = 7,
    *,
    include_dirs: bool = True,
) -> list[FileNode]:
    """最近修改的节点（D1「最近文件」）。"""
    stmt = select(FileNode).where(
        FileNode.owner_type == owner_type,
        FileNode.owner_id == owner_id,
        FileNode.deleted_at.is_(None),
    )
    if not include_dirs:
        stmt = stmt.where(FileNode.is_dir.is_(False))
    result = await db.execute(stmt.order_by(FileNode.updated_at.desc()).limit(limit))
    return list(result.scalars().all())


async def recent_files(
    db: AsyncSession, owner_type: str, owner_id: int, limit: int = 7
) -> list[FileNode]:
    """最近修改的未删除**文件**（不含文件夹）。"""
    return await recent_nodes(db, owner_type, owner_id, limit, include_dirs=False)


async def ancestors(db: AsyncSession, node: FileNode | None) -> list[FileNode]:
    """自根到当前节点的祖先链（≤8 层）。"""
    chain: list[FileNode] = []
    current = node
    guard = 0
    while current is not None and guard < MAX_ANCESTOR_DEPTH:
        chain.append(current)
        if current.parent_id is None:
            break
        current = await db.get(FileNode, current.parent_id)
        guard += 1
    return list(reversed(chain))


async def breadcrumb(
    db: AsyncSession,
    node: FileNode | None,
    root_label: str = "云空间",
    root_href: str = "/drive?folder=",
) -> list[dict[str, Any]]:
    """面包屑：[{name, href, current}]。"""
    crumbs: list[dict[str, Any]] = [
        {"name": root_label, "href": root_href, "current": node is None}
    ]
    chain = await ancestors(db, node)
    for index, item in enumerate(chain):
        crumbs.append(
            {
                "name": item.name,
                "href": f"/drive?folder={item.id}",
                "current": index == len(chain) - 1,
            }
        )
    return crumbs


async def descendants(db: AsyncSession, node: FileNode) -> list[FileNode]:
    """整棵子树（不含自身），BFS。"""
    collected: list[FileNode] = []
    frontier = [node.id]
    while frontier:
        rows = await db.execute(select(FileNode).where(FileNode.parent_id.in_(frontier)))
        children = list(rows.scalars().all())
        if not children:
            break
        collected.extend(children)
        frontier = [child.id for child in children]
        if len(collected) > 2000:  # 防御性上限
            break
    return collected


async def search_nodes(
    db: AsyncSession, owner_type: str, owner_id: int, q: str, limit: int = 5
) -> list[FileNode]:
    """按名称子串搜索。"""
    keyword = (q or "").strip()
    if not keyword:
        return []
    result = await db.execute(
        select(FileNode)
        .where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
            FileNode.name.ilike(f"%{keyword}%"),
        )
        .order_by(FileNode.is_dir.desc(), FileNode.updated_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def counts(db: AsyncSession, owner_type: str, owner_id: int) -> dict[str, int]:
    """未删除文件数 / 文件夹数 / 回收站条数（一条条件聚合查询）。"""
    live = FileNode.deleted_at.is_(None)
    rows = await db.execute(
        select(
            func.coalesce(
                func.sum(case((live & FileNode.is_dir.is_(False), 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((live & FileNode.is_dir.is_(True), 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((FileNode.deleted_at.is_not(None), 1), else_=0)), 0
            ),
        ).where(FileNode.owner_type == owner_type, FileNode.owner_id == owner_id)
    )
    files, folders, trash = rows.one()
    files = int(files or 0)
    folders = int(folders or 0)
    return {
        "files": files,
        "folders": folders,
        "trash": int(trash or 0),
        "total": files + folders,
    }


# ---------------------------------------------------------------------------
# 类型与展示
# ---------------------------------------------------------------------------


def kind_of(node: FileNode) -> str:
    """列表/抽屉用的类型标识（决定图标）。"""
    if node.is_dir:
        return "folder"
    mime = node.mime or ""
    ext = node.extension
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime in ("application/zip", "application/x-tar", "application/x-7z-compressed"):
        return "archive"
    if ext in ("md", "txt", "csv"):
        return "doc"
    if ext in ("css", "js", "json", "py") or "javascript" in mime:
        return "code"
    if mime.startswith("text/"):
        return "doc"
    return "doc"


ICON_BY_KIND = {
    "folder": "folder",
    "image": "image",
    "video": "video",
    "audio": "video",
    "archive": "archive",
    "code": "code",
    "doc": "doc",
}


def icon_of(node: FileNode) -> str:
    """节点对应的图标名。"""
    return ICON_BY_KIND.get(kind_of(node), "file")


def type_label(node: FileNode) -> str:
    """抽屉里的类型行：`PNG 图片 · 2400×1600`。"""
    if node.is_dir:
        return "文件夹"
    ext = node.extension.upper() or "文件"
    base = {
        "png": "图片",
        "jpg": "图片",
        "jpeg": "图片",
        "gif": "图片",
        "pdf": "PDF 文档",
        "docx": "Word 文档",
        "doc": "Word 文档",
        "xlsx": "表格",
        "csv": "表格",
        "mp4": "视频",
        "mov": "视频",
        "zip": "压缩包",
        "css": "样式表",
        "md": "Markdown",
        "txt": "文本",
        "psd": "设计源文件",
    }.get(ext.lower(), "文件")
    if node.image_w and node.image_h:
        return f"{ext} {base} · {node.image_w}×{node.image_h}"
    if node.is_dir:
        return "文件夹"
    return f"{ext} {base}"


def origin_of(node: FileNode) -> str:
    """回收站的「原位置」。"""
    return node.deleted_from or "云空间"


def days_left(node: FileNode) -> int:
    """回收站剩余天数（保留 30 天）。"""
    if node.deleted_at is None:
        return 0
    elapsed = (app_time() - node.deleted_at).days
    return max(0, settings.TRASH_RETENTION_DAYS - elapsed)


def build_items(
    db: AsyncSession, nodes: list[FileNode], child_counts_map: dict[int, int] | None = None
) -> list[ItemView]:
    """把 ORM 节点批量转成展示行。"""
    counts_map = child_counts_map or {}

    items: list[ItemView] = []
    for node in nodes:
        is_dir = bool(node.is_dir)
        items.append(
            ItemView(
                node=node,
                icon=icon_of(node),
                size_text=f"{counts_map.get(node.id, 0)} 项" if is_dir else humanize_bytes(node.size),
                time_text=file_time(node.updated_at),
                status_label=node.status_label,
                shared=bool(node.is_shared),
                child_count=counts_map.get(node.id, 0),
                mime_label=type_label(node),
                origin_text=origin_of(node),
                days_left=days_left(node),
            )
        )
    return items


async def dir_view(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    *,
    sort: str = "-mtime",
    q: str = "",
    type_: str | None = None,
    mode: str = "list",
    trash: bool = False,
    root_label: str = "云空间",
    root_href: str = "/drive?folder=",
) -> DirView:
    """一次目录访问的全部数据（B05 页面直接用）。"""
    if trash:
        nodes = await list_dir(db, owner_type, owner_id, include_deleted=True)
        parent = None
        files, folders = 0, 0
    else:
        nodes = await list_dir(
            db, owner_type, owner_id, parent_id, sort=sort, q=q or None, type_=type_
        )
        parent = await get_node(db, parent_id) if parent_id else None
        files, folders = await count_dir(db, owner_type, owner_id, parent_id)

    counts_map = await child_counts(db, [node.id for node in nodes if node.is_dir])
    items = build_items(db, nodes, counts_map)
    crumbs = await breadcrumb(db, parent, root_label=root_label, root_href=root_href)
    return DirView(
        items=items,
        breadcrumb=crumbs,
        parent_id=parent_id,
        total=len(items),
        file_count=files,
        folder_count=folders,
        sort=sort,
        query=q or "",
        mode=mode,
    )


def sort_options(current: str) -> list[dict[str, Any]]:
    """工具行排序下拉的数据。"""
    return [
        {"value": value, "label": label, "current": value == current}
        for value, label in SORT_LABELS.items()
    ]


# ---------------------------------------------------------------------------
# 写操作
# ---------------------------------------------------------------------------


async def unique_name(
    db: AsyncSession,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    name: str,
) -> str:
    """同父目录下重名自动加 (1)(2) 后缀。"""
    base = (name or "未命名").strip()[:MAX_FILENAME] or "未命名"
    stem = base
    suffix = ""
    if "." in base:
        stem, suffix = base.rsplit(".", 1)
        suffix = "." + suffix

    candidate = base
    index = 1
    while True:
        exists = await db.execute(
            select(FileNode.id).where(
                FileNode.owner_type == owner_type,
                FileNode.owner_id == owner_id,
                FileNode.parent_id.is_(parent_id) if parent_id is None else FileNode.parent_id == parent_id,
                FileNode.name == candidate,
                FileNode.deleted_at.is_(None),
            )
        )
        if exists.scalar_one_or_none() is None:
            return candidate
        candidate = f"{stem}({index}){suffix}"
        index += 1


def guess_mime(filename: str) -> str:
    """按扩展名猜 MIME。"""
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


async def create_folder(
    db: AsyncSession,
    *,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    name: str,
    created_by: int,
    commit: bool = True,
) -> FileNode:
    """新建文件夹（同父下自动去重）。"""
    clean = (name or "").strip()
    if not clean:
        raise AppError("VALIDATION_ERROR", "请填写文件夹名称", 422)
    if "/" in clean or "\\" in clean:
        raise AppError("VALIDATION_ERROR", "名称不能包含斜杠", 422)

    final_name = await unique_name(db, owner_type, owner_id, parent_id, clean)
    node = FileNode(
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        is_dir=True,
        name=final_name,
        mime="inode/directory",
        size=0,
        created_by=created_by,
        created_at=app_time(),
        updated_at=app_time(),
    )
    db.add(node)
    await db.flush()
    await quotasvc.add(
        db, owner_type, owner_id, 0, folder_delta=1, commit=False
    )
    if commit:
        await db.commit()
    return node


async def _register_upload(
    db: AsyncSession,
    *,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    final_name: str,
    key: str,
    written: int,
    digest: str,
    created_by: int,
    commit: bool,
) -> FileNode:
    """落盘完成后统一建节点、生成缩略图、记账。"""
    store = storagesvc.get_storage()
    node = FileNode(
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        is_dir=False,
        name=final_name,
        mime=guess_mime(final_name),
        size=written,
        sha256=digest,
        storage_key=key,
        created_by=created_by,
        created_at=app_time(),
        updated_at=app_time(),
    )
    db.add(node)
    await db.flush()
    # 图片上传即时生成 160px 缩略图（PRD §6.4）；失败不影响上传
    mime = node.mime or ""
    if mime.startswith("image/"):
        dst = f"thumbs/node-{node.id}.png"
        try:
            width = (await anyio.to_thread.run_sync(store.make_thumbnail, key, dst, THUMB_HEIGHT))[0]
            if width:
                node.thumb_key = dst
        except Exception:  # noqa: BLE001 - 缩略图失败不影响上传
            node.thumb_key = None
    await quotasvc.add(
        db, owner_type, owner_id, written, file_delta=1, commit=False
    )
    if commit:
        await db.commit()
    return node


async def upload(
    db: AsyncSession,
    *,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    filename: str,
    data: bytes,
    created_by: int,
    commit: bool = True,
) -> FileNode:
    """写入内存字节（服务端生成的文档走这条）。"""
    limit = settings.UPLOAD_MAX_MB * 1024 * 1024 or None
    if limit is not None and len(data) > limit:
        raise AppError("FILE_TOO_LARGE", f"单文件上限 {settings.UPLOAD_MAX_MB}MB", 413)
    if not data:
        raise AppError("VALIDATION_ERROR", "不能上传空文件", 422)

    final_name = await unique_name(db, owner_type, owner_id, parent_id, filename or "未命名")
    store = storagesvc.get_storage()
    key = storagesvc.new_key(owner_type, owner_id, final_name)
    written = await anyio.to_thread.run_sync(store.save, data, key)
    digest = await anyio.to_thread.run_sync(lambda: hashlib.sha256(data).hexdigest())
    try:
        await quotasvc.ensure_capacity(db, owner_type, owner_id, written)
    except BaseException:
        await anyio.to_thread.run_sync(store.delete, key)
        raise
    return await _register_upload(
        db,
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        final_name=final_name,
        key=key,
        written=written,
        digest=digest,
        created_by=created_by,
        commit=commit,
    )


async def upload_stream(
    db: AsyncSession,
    *,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    filename: str,
    upload: UploadFile,
    created_by: int,
    commit: bool = True,
) -> FileNode:
    """流式写入 HTTP 上传：内存占用与文件大小无关。

    单文件大小只受磁盘与空间配额约束；`PS_UPLOAD_MAX_MB=0` 时不设上限。
    """
    limit = settings.UPLOAD_MAX_MB * 1024 * 1024 or None
    final_name = await unique_name(db, owner_type, owner_id, parent_id, filename or "未命名")
    store = storagesvc.get_storage()
    key = storagesvc.new_key(owner_type, owner_id, final_name)
    written, digest = await storagesvc.save_upload(upload, key, limit)
    if not written:
        await anyio.to_thread.run_sync(store.delete, key)
        raise AppError("VALIDATION_ERROR", "不能上传空文件", 422)
    try:
        await quotasvc.ensure_capacity(db, owner_type, owner_id, written)
    except BaseException:
        # 容量不足：把刚落盘的文件删掉，别让它占着磁盘
        await anyio.to_thread.run_sync(store.delete, key)
        raise
    return await _register_upload(
        db,
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        final_name=final_name,
        key=key,
        written=written,
        digest=digest,
        created_by=created_by,
        commit=commit,
    )


async def create_document(
    db: AsyncSession,
    *,
    owner_type: str,
    owner_id: int,
    parent_id: int | None,
    kind: str,
    name: str,
    created_by: int,
    commit: bool = True,
) -> FileNode:
    """新建一份在线文档（Word / Excel / PPT / 纯文本）。

    刻意**复用 `upload()`** 而不是自己写落盘逻辑：配额校验、同父去重、
    sha256、图片缩略图、file_count 记账全都只有一份实现，新建文档与上传
    文件的行为因此天然一致（也意味着以后改上传口径，这里自动跟着变）。

    Args:
        kind: `office.DOC_KINDS` 之一，决定扩展名、MIME 与初始内容。
        name: 用户给的名字；为空用默认名。没有扩展名时自动补上 kind 的扩展名；
            **带了别的扩展名则以用户为准**（例如把 Word 文档命名成 `.md`
            以配合外部工具），此时 MIME 仍写真实字节的 MIME。

    Raises:
        AppError: 名称含斜杠或 kind 非法（422）、配额不足（409，由 quota 抛）。
    """
    spec = officesvc.spec_of(kind)
    clean = (name or "").strip()
    if "/" in clean or "\\" in clean:
        raise AppError("VALIDATION_ERROR", "名称不能包含斜杠", 422)

    final_name = clean or spec["default_name"]
    if "." not in final_name:
        final_name = f"{final_name}{spec['ext']}"

    data = officesvc.build_bytes(kind, officesvc.template_text(kind))
    node = await upload(
        db,
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        filename=final_name,
        data=data,
        created_by=created_by,
        commit=False,
    )
    # MIME 以**真实字节**为准：用户可能给了一个不同扩展名的名字，
    # 但文件内容一定是 kind 对应的 OOXML/纯文本格式。
    node.mime = spec["mime"]
    await db.flush()
    if commit:
        await db.commit()
    return node


def _split_owner(node: FileNode) -> tuple[str, int]:
    """节点归属键（写配额时统一取这里，避免各处手写 owner 字段）。"""
    return node.owner_type, node.owner_id


def _content_result(
    kind: str,
    text: str,
    hint: str,
    size_text: str,
    *,
    placeholder: bool = False,
    truncated: bool = False,
    html: str = "",
) -> dict[str, Any]:
    """统一的读内容返回结构（服务层内部复用，字段语义见 `read_content`）。"""
    return {
        "kind": kind,
        "text": text,
        "html": html,
        "hint": hint,
        "size_text": size_text,
        "placeholder": placeholder,
        "truncated": truncated,
    }


def _read_stream(key: str, limit: int | None = None) -> tuple[bytes, bool]:
    """按块读取对象；给了 `limit` 就截断，返回 `(字节, 是否被截断)`。"""
    store = storagesvc.get_storage()
    if limit is None:
        return b"".join(store.open_stream(key)), False
    buffer = bytearray()
    for chunk in store.open_stream(key):
        if len(buffer) + len(chunk) > limit:
            buffer.extend(chunk[: limit - len(buffer)])
            return bytes(buffer), True
        buffer.extend(chunk)
    return bytes(buffer), False


async def read_content(db: AsyncSession, node: FileNode) -> dict[str, Any]:
    """读取节点可在线编辑的内容。

    返回 `{kind, text, html, hint, size_text, placeholder, truncated}`。

    `text` 是**纯文本**视图（预览、字数统计、Word 以外的编辑器都用它）；
    `html` 只有 Word 有值，是受限富文本（字体/字号/颜色/对齐/列表），
    前端编辑 Word 时用它初始化编辑器。为什么不让所有类型都给 html：
    Excel 的"真格式"是单元格，PPT 是页对象，把它们硬塞成 HTML 只会
    造出既不像表格也不像幻灯片的假富文本。

    **这里不判断 `editable`**：能否编辑是「当前用户对这个节点有没有 EDIT 位」
    的问题，只有 API 层拿得到 `User`，服务层拿到的 `node` 里没有任何身份信息。
    服务层只负责回答「这份文件能不能被编辑」——即 `placeholder`（占位/损坏，
    写进去只会清空原文件）。

    三种降级（都不会抛异常，前端按 `hint` 提示、按 `placeholder` 置灰编辑器）：
      1. 认不出类型（zip/图片/视频…）→ `kind="unsupported"`；
      2. 没有存储对象（种子里的元数据文件）→ `text=""` + 占位提示；
      3. 有对象但解析失败（占位字节被命名成 `.docx`、真实损坏文件）→ 同上。

    Args:
        db: 会话（当前实现未用到查询，保留参数是为了与其它服务函数同签名）。
        node: 已通过权限校验的节点。
    """
    size_text = humanize_bytes(int(node.size or 0))
    kind = officesvc.detect_kind(node.name, node.mime)
    if kind is None:
        return _content_result(
            officesvc.KIND_UNSUPPORTED, "", HINT_UNSUPPORTED, size_text
        )

    store = storagesvc.get_storage()
    if not node.storage_key or not store.exists(node.storage_key):
        return _content_result(
            kind, "", HINT_PLACEHOLDER, size_text, placeholder=True
        )

    if kind == officesvc.KIND_TEXT:
        raw, truncated = await anyio.to_thread.run_sync(
            lambda: _read_stream(node.storage_key, CONTENT_READ_LIMIT)
        )
        return _content_result(
            kind,
            raw.decode("utf-8", errors="replace"),
            HINT_TRUNCATED if truncated else "",
            size_text,
            truncated=truncated,
        )

    raw, _ = await anyio.to_thread.run_sync(lambda: _read_stream(node.storage_key))
    try:
        text = await anyio.to_thread.run_sync(officesvc.extract_text, kind, raw)
    except AppError:
        # 扩展名与真实字节不一致时的兜底：用户可以把 docx 改名成 .md，
        # 此时按 MIME 再试一次，能读出来就按真实格式编辑。
        alternate = officesvc.detect_kind("", node.mime)
        if alternate and alternate != kind and alternate != officesvc.KIND_TEXT:
            try:
                text = await anyio.to_thread.run_sync(officesvc.extract_text, alternate, raw)
                html = await anyio.to_thread.run_sync(_safe_html, alternate, raw)
                return _content_result(alternate, text, "", size_text, html=html)
            except AppError:
                pass
        return _content_result(
            kind, "", HINT_CORRUPT, size_text, placeholder=True
        )
    html = await anyio.to_thread.run_sync(_safe_html, kind, raw)
    return _content_result(kind, text, "", size_text, html=html)


def _safe_html(kind: str, raw: bytes) -> str:
    """抽 Word 的富文本；解析失败返回空串。

    为什么要单独兜一层：`extract_text()` 已经成功说明文件"大致能读"，
    但富文本抽取走的是另一条路径（遍历 run 与样式表），样式表异常时
    它仍可能抛错。此时**宁可退成纯文本编辑，也不能让整个预览 500**。
    """
    if kind != officesvc.KIND_WORD:
        return ""
    try:
        return officesvc.extract_html_from_docx(raw)
    except Exception:  # noqa: BLE001 - 富文本抽取失败不影响纯文本可用
        return ""


async def write_content(
    db: AsyncSession,
    node: FileNode,
    text: str,
    *,
    html: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """把编辑器里的内容整份写回文件（Word/Excel/PPT/文本）。

    Word 传了 `html` 时走**富文本**路径（`build_docx_from_html`），能保住
    字体/字号/颜色/对齐/列表；其它类型、以及 Word 没有 `html` 时仍走原来的
    纯文本路径（`build_bytes`），行为与之前完全一致——Excel 与 PPT 的
    编辑模型是"一行一段/一页一份文本"，没有富文本语义。

    **复用同一个 `storage_key`**：换 key 会让旧对象变成没有任何引用指向的
    垃圾（本地磁盘实现里没有任何 GC，泄漏是永久的）。体积变小也不换 key，
    代价只是磁盘上多出来的尾部字节被新内容覆盖。

    Args:
        text: 新的纯文本内容（整份覆盖，不是增量）；`html` 有值时仅用来兜底。
        html: Word 专用的受限富文本（`None` / 空串 = 按纯文本处理）。

    Returns:
        `{size, size_text}`。

    Raises:
        AppError: 不支持的类型 / 文件夹（422）、内容过大（422）、配额不足（409）。
    """
    if node.is_dir:
        raise AppError("VALIDATION_ERROR", "文件夹不支持在线编辑", 422)
    kind = officesvc.detect_kind(node.name, node.mime)
    if not officesvc.is_doc_kind(kind):
        raise AppError("VALIDATION_ERROR", HINT_UNSUPPORTED, 422)

    if kind == officesvc.KIND_WORD and html:
        data = await anyio.to_thread.run_sync(officesvc.build_docx_from_html, html)
    else:
        data = await anyio.to_thread.run_sync(officesvc.build_bytes, str(kind), text)
    if len(data) > CONTENT_WRITE_LIMIT:
        raise AppError("VALIDATION_ERROR", "内容过大，单次保存上限 8MB", 422)

    owner_type, owner_id = _split_owner(node)
    old_size = int(node.size or 0)
    new_size = len(data)
    # 只有「变大」才需要容量校验：变小永远安全，且能顺手回收空间
    if new_size > old_size:
        await quotasvc.ensure_capacity(db, owner_type, owner_id, new_size - old_size)

    store = storagesvc.get_storage()
    key = node.storage_key or storagesvc.new_key(owner_type, owner_id, node.name)
    written = await anyio.to_thread.run_sync(store.save, data, key)
    digest = await anyio.to_thread.run_sync(lambda: hashlib.sha256(data).hexdigest())

    node.storage_key = key
    node.mime = officesvc.spec_of(str(kind))["mime"]
    node.size = written
    node.sha256 = digest
    node.updated_at = app_time()
    await db.flush()
    await quotasvc.add(
        db, owner_type, owner_id, written - old_size, commit=False
    )
    if commit:
        await db.commit()
    return {"size": written, "size_text": humanize_bytes(written)}


async def rename(db: AsyncSession, node: FileNode, name: str, commit: bool = True) -> FileNode:
    """重命名（同父下去重）。"""
    clean = (name or "").strip()
    if not clean:
        raise AppError("VALIDATION_ERROR", "名称不能为空", 422)
    if "/" in clean or "\\" in clean:
        raise AppError("VALIDATION_ERROR", "名称不能包含斜杠", 422)
    node.name = await unique_name(
        db, node.owner_type, node.owner_id, node.parent_id, clean
    )
    node.mime = "inode/directory" if node.is_dir else guess_mime(node.name)
    node.updated_at = app_time()
    await db.flush()
    if commit:
        await db.commit()
    return node


async def move(
    db: AsyncSession, node: FileNode, parent_id: int | None, commit: bool = True
) -> FileNode:
    """移动到另一个目录（禁止移入自身或自己的子孙）。"""
    if parent_id == node.id:
        raise AppError("VALIDATION_ERROR", "不能移动到自身", 422)
    if parent_id is not None:
        target = await db.get(FileNode, parent_id)
        if target is None or not target.is_dir:
            raise AppError("VALIDATION_ERROR", "目标不是文件夹", 422)
        if target.owner_type != node.owner_type or target.owner_id != node.owner_id:
            raise AppError("VALIDATION_ERROR", "不能跨空间移动", 422)
        chain = await ancestors(db, target)
        if any(item.id == node.id for item in chain):
            raise AppError("VALIDATION_ERROR", "不能移动到自己的子目录", 422)
    node.parent_id = parent_id
    node.name = await unique_name(db, node.owner_type, node.owner_id, parent_id, node.name)
    node.updated_at = app_time()
    await db.flush()
    if commit:
        await db.commit()
    return node


async def copy_node(
    db: AsyncSession,
    node: FileNode,
    *,
    parent_id: int | None,
    created_by: int,
    commit: bool = True,
) -> FileNode:
    """把节点复制到 `parent_id` 下，返回副本根节点。

    资源管理器里「复制 + 粘贴」的语义是**生成副本**（而不是移动），所以这里新建
    节点而不是改 `parent_id`；同目录粘贴时靠 `unique_name()` 得到 `名称(1).ext`。

    三种情况的处理（很重要，改之前先读）：
      1. **有真实字节的文件**：复用 `upload()`，缩略图/同父去重/配额/`sha256` 全部同源；
      2. **只有元数据的文件**（种子库常态）：直接建节点，按元数据 `size` 记账。
         账本口径本来就是"按声明体积"，不按磁盘真实字节，所以这样是自洽的；
      3. **文件夹**：先建同名目录，再递归复制子节点（含子目录），深度由 `_COPY_LIMIT` 兜底。

    Args:
        node: 已通过 `VIEW` 校验的源节点。
        parent_id: 目标目录（`None` = 同一归属的根）。
        created_by: 操作者 id（写进新节点的 `created_by`）。

    Raises:
        AppError: 目标不是文件夹 / 跨空间 / 复制进自己的子树（422），配额不足（409）。
    """
    if parent_id == node.id:
        raise AppError("VALIDATION_ERROR", "不能复制到自身", 422)
    if parent_id is not None:
        target = await db.get(FileNode, parent_id)
        if target is None or not target.is_dir:
            raise AppError("VALIDATION_ERROR", "目标不是文件夹", 422)
        if target.owner_type != node.owner_type or target.owner_id != node.owner_id:
            raise AppError("VALIDATION_ERROR", "不能跨空间复制", 422)
        if node.is_dir:
            chain = await ancestors(db, target)
            if any(item.id == node.id for item in chain):
                raise AppError("VALIDATION_ERROR", "不能复制到自己的子目录", 422)

    counter = [0]
    copy = await _copy_into(db, node, parent_id, created_by, counter)
    if commit:
        await db.commit()
    return copy


# 单次复制最多落多少个节点：防止有人对着大目录狂点「粘贴」把库撑爆
_COPY_LIMIT = 500


async def _copy_into(
    db: AsyncSession,
    node: FileNode,
    parent_id: int | None,
    created_by: int,
    counter: list[int],
) -> FileNode:
    """递归复制单个节点（内部工具，`counter` 是共享的节点计数）。"""
    counter[0] += 1
    if counter[0] > _COPY_LIMIT:
        raise AppError(
            "VALIDATION_ERROR", f"单次最多复制 {_COPY_LIMIT} 个节点，请分批操作", 422
        )

    if node.is_dir:
        folder = await create_folder(
            db,
            owner_type=node.owner_type,
            owner_id=node.owner_id,
            parent_id=parent_id,
            name=node.name,
            created_by=created_by,
            commit=False,
        )
        rows = await db.execute(
            select(FileNode)
            .where(FileNode.parent_id == node.id, FileNode.deleted_at.is_(None))
            .order_by(FileNode.is_dir.desc(), FileNode.id.asc())
        )
        for child in rows.scalars().all():
            await _copy_into(db, child, folder.id, created_by, counter)
        return folder

    store = storagesvc.get_storage()
    if node.storage_key and store.exists(node.storage_key):
        raw = await anyio.to_thread.run_sync(
            lambda: b"".join(store.open_stream(node.storage_key))
        )
        copy = await upload(
            db,
            owner_type=node.owner_type,
            owner_id=node.owner_id,
            parent_id=parent_id,
            filename=node.name,
            data=raw,
            created_by=created_by,
            commit=False,
        )
        # MIME 以源节点为准：`guess_mime()` 对无扩展名/怪扩展名会退成 octet-stream，
        # 而源节点可能是有确切 MIME 的（例如新建文档时按真实字节写的那一个）
        copy.mime = node.mime
        await db.flush()
        return copy

    final_name = await unique_name(
        db, node.owner_type, node.owner_id, parent_id, node.name
    )
    size = int(node.size or 0)
    if size:
        await quotasvc.ensure_capacity(db, node.owner_type, node.owner_id, size)
    copy = FileNode(
        owner_type=node.owner_type,
        owner_id=node.owner_id,
        parent_id=parent_id,
        is_dir=False,
        name=final_name,
        mime=node.mime,
        size=size,
        created_by=created_by,
        created_at=app_time(),
        updated_at=app_time(),
    )
    db.add(copy)
    await db.flush()
    await quotasvc.add(
        db, node.owner_type, node.owner_id, size, file_delta=1, commit=False
    )
    return copy


async def soft_delete(db: AsyncSession, node: FileNode, commit: bool = True) -> int:
    """软删除（含子树）：只把体积从 used 搬到 trash，配额总量不变。"""
    targets = [node] + (await descendants(db, node) if node.is_dir else [])
    freed_live = 0
    for item in targets:
        if item.deleted_at is not None:
            continue
        item.deleted_at = app_time()
        item.deleted_from = origin_of(item) if item is node else item.name
        if not item.is_dir:
            freed_live += int(item.size or 0)
            await quotasvc.soft_delete(
                db, item.owner_type, item.owner_id, int(item.size or 0), commit=False
            )
    if node.is_dir:
        node.deleted_from = "云空间"
    await db.flush()
    if commit:
        await db.commit()
    return freed_live


async def restore(db: AsyncSession, node: FileNode, commit: bool = True) -> int:
    """从回收站还原（含子树）。"""
    targets = [node] + (await descendants(db, node) if node.is_dir else [])
    restored = 0
    for item in targets:
        if item.deleted_at is None:
            continue
        item.deleted_at = None
        item.deleted_from = None
        if not item.is_dir:
            restored += 1
            await quotasvc.restore(
                db, item.owner_type, item.owner_id, int(item.size or 0), commit=False
            )
    await db.flush()
    if commit:
        await db.commit()
    return restored


async def purge(db: AsyncSession, node: FileNode, commit: bool = True) -> int:
    """彻底删除（含子树），真正释放配额与磁盘对象。"""
    targets = [node] + (await descendants(db, node) if node.is_dir else [])
    freed = 0
    store = storagesvc.get_storage()
    for item in targets:
        if not item.is_dir:
            freed += int(item.size or 0)
            await quotasvc.purge(
                db, item.owner_type, item.owner_id, int(item.size or 0), commit=False
            )
            if item.storage_key:
                await anyio.to_thread.run_sync(store.delete, item.storage_key)
        elif item.is_dir:
            await quotasvc.add(
                db, item.owner_type, item.owner_id, 0, folder_delta=-1, commit=False
            )
        await db.delete(item)
    await db.flush()
    if commit:
        await db.commit()
    return freed


async def empty_trash(
    db: AsyncSession, owner_type: str, owner_id: int, commit: bool = True
) -> int:
    """清空回收站，返回释放字节数。"""
    rows = await db.execute(
        select(FileNode).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_not(None),
            FileNode.is_dir.is_(False),
        )
    )
    freed = 0
    store = storagesvc.get_storage()
    for node in rows.scalars().all():
        freed += int(node.size or 0)
        await quotasvc.purge(db, owner_type, owner_id, int(node.size or 0), commit=False)
        if node.storage_key:
            await anyio.to_thread.run_sync(store.delete, node.storage_key)
        await db.delete(node)
    # 回收站里的空文件夹一并清掉
    dirs = await db.execute(
        select(FileNode).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_not(None),
            FileNode.is_dir.is_(True),
        )
    )
    for node in dirs.scalars().all():
        await db.delete(node)
    await db.flush()
    if commit:
        await db.commit()
    return freed


async def purge_expired(db: AsyncSession, cutoff: datetime) -> int:
    """清理 `deleted_at < cutoff` 的回收站节点，返回释放字节数。

    与 `empty_trash` 的唯一差别是范围（保留期过期 vs 整个回收站）：
    先按文件逐个释放配额与磁盘对象，再删掉回收站里的空文件夹行。
    """
    files = await db.execute(
        select(FileNode).where(
            FileNode.deleted_at.is_not(None),
            FileNode.deleted_at < cutoff,
            FileNode.is_dir.is_(False),
        )
    )
    freed = 0
    store = storagesvc.get_storage()
    for node in files.scalars().all():
        freed += int(node.size or 0)
        await quotasvc.purge(
            db, node.owner_type, node.owner_id, int(node.size or 0), commit=False
        )
        if node.storage_key:
            await anyio.to_thread.run_sync(store.delete, node.storage_key)
        await db.delete(node)
    dirs = await db.execute(
        select(FileNode).where(
            FileNode.deleted_at.is_not(None),
            FileNode.deleted_at < cutoff,
            FileNode.is_dir.is_(True),
        )
    )
    for node in dirs.scalars().all():
        await db.delete(node)
    await db.flush()
    await db.commit()
    return freed


def _placeholder_chunks(name: str, size: int, mime: str) -> Callable[[], Iterator[bytes]]:
    """元数据文件的占位内容生成器。"""

    def generate() -> Iterator[bytes]:
        yield storagesvc.placeholder_bytes(name, size, mime)

    return generate


async def open_download(db: AsyncSession, node: FileNode) -> DownloadStream:
    """准备下载流：有真实对象则流式读取，否则按元数据返回占位内容。"""
    if node.is_dir:
        raise AppError("VALIDATION_ERROR", "文件夹不支持下载", 422)
    store = storagesvc.get_storage()
    if node.storage_key and store.exists(node.storage_key):
        return DownloadStream(
            filename=node.name,
            mime=node.mime or "application/octet-stream",
            size=int(node.size or 0),
            chunks=lambda: store.open_stream(node.storage_key or ""),
        )
    return DownloadStream(
        filename=node.name,
        mime=node.mime or "application/octet-stream",
        size=int(node.size or 0),
        chunks=_placeholder_chunks(node.name, int(node.size or 0), node.mime or ""),
    )


async def space_root(db: AsyncSession, space_id: int) -> FileNode | None:
    """空间根下第一个目录（设计共建 → `设计稿`）。"""
    result = await db.execute(
        select(FileNode)
        .where(
            FileNode.owner_type == OWNER_SPACE,
            FileNode.owner_id == space_id,
            FileNode.deleted_at.is_(None),
        )
        .order_by(FileNode.is_dir.desc(), FileNode.id.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


__all__ = [
    "SORT_FIELDS",
    "SORT_LABELS",
    "TYPE_FILTERS",
    "ItemView",
    "DirView",
    "DownloadStream",
    "get_node",
    "child_counts",
    "list_dir",
    "count_dir",
    "recent_nodes",
    "recent_files",
    "ancestors",
    "breadcrumb",
    "descendants",
    "search_nodes",
    "counts",
    "kind_of",
    "icon_of",
    "type_label",
    "origin_of",
    "days_left",
    "build_items",
    "dir_view",
    "sort_options",
    "unique_name",
    "guess_mime",
    "create_folder",
    "upload",
    "create_document",
    "read_content",
    "write_content",
    "CONTENT_READ_LIMIT",
    "CONTENT_WRITE_LIMIT",
    "rename",
    "move",
    "copy_node",
    "soft_delete",
    "restore",
    "purge",
    "empty_trash",
    "open_download",
    "open_thumbnail",
    "THUMB_HEIGHT",
    "image_nodes",
    "space_root",
]


THUMB_HEIGHT = 160


def _placeholder_thumbnail(height: int = THUMB_HEIGHT) -> bytes:
    """生成中性底图 PNG 字节（源文件缺失时的兜底，保证抽屉不出现破图）。"""
    try:
        import io

        from PIL import Image  # 延迟导入，缺依赖时降级

        buffer = io.BytesIO()
        Image.new("RGB", (int(height * 1.5), height), (222, 226, 232)).save(
            buffer, format="PNG"
        )
        return buffer.getvalue()
    except Exception:  # noqa: BLE001 - 兜底失败返回空字节，前端按 alt 文案展示
        return b""


def _load_thumbnail(node: FileNode) -> tuple[bytes, str] | None:
    """同步读取/重建缩略图（在线程池里执行）。

    取图三级兜底，保证「有 thumb_key 就一定能出图」：
    1. `thumbs/node-{id}.png` 存在 → 直接读回；
    2. 文件缺失（例如只复制了 SQLite 的测试环境）但源文件在 → 现场重建；
    3. 源文件也不在 → 内存生成中性底图；连底图都失败时返回 `None`。
    """
    if not node.thumb_key:
        return None
    store = storagesvc.get_storage()
    if store.exists(node.thumb_key):
        return b"".join(store.open_stream(node.thumb_key)), "image/png"
    if node.storage_key and store.exists(node.storage_key):
        if store.make_thumbnail(node.storage_key, node.thumb_key, THUMB_HEIGHT)[0]:
            return b"".join(store.open_stream(node.thumb_key)), "image/png"
    data = _placeholder_thumbnail()
    return (data, "image/png") if data else None


async def open_thumbnail(db: AsyncSession, node: FileNode) -> tuple[bytes, str]:
    """读取节点缩略图字节（mime 固定 image/png）。"""
    if not node.thumb_key:
        raise NotFoundError("该文件没有缩略图")
    loaded = await anyio.to_thread.run_sync(_load_thumbnail, node)
    if loaded is None:
        raise NotFoundError("缩略图文件缺失")
    return loaded


async def image_nodes(db: AsyncSession) -> list[FileNode]:
    """全部图片节点（seed 生成缩略图用）。"""
    rows = await db.execute(
        select(FileNode).where(
            FileNode.is_dir.is_(False), FileNode.mime.like("image/%")
        )
    )
    return list(rows.scalars().all())
