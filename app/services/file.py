"""文件服务：目录树查询 + 上传/下载 + 重命名/移动 + 软删/还原/彻底删除 + 搜索。

分层约束：`web/` 与 `api/` 只调本模块与 `permission.py`，不直接写 SQL。
配额口径统一走 `services/quota`：软删只搬移 used↔trash，彻底删除才释放。
"""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time, file_time
from app.errors import AppError, NotFoundError
from app.models.file import OWNER_SPACE, OWNER_USER, FileNode
from app.models.space import Space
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


async def children_count(db: AsyncSession, node_id: int) -> int:
    """未删除子节点数量。"""
    total = await db.execute(
        select(func.count())
        .select_from(FileNode)
        .where(FileNode.parent_id == node_id, FileNode.deleted_at.is_(None))
    )
    return int(total.scalar_one() or 0)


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
    """未删除文件数 / 文件夹数 / 回收站条数。"""
    rows = await db.execute(
        select(FileNode.is_dir, func.count())
        .where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_(None),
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
    trash = await db.execute(
        select(func.count())
        .select_from(FileNode)
        .where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.deleted_at.is_not(None),
        )
    )
    return {
        "files": files,
        "folders": folders,
        "trash": int(trash.scalar_one() or 0),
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
    dir_ids = [node.id for node in nodes if node.is_dir]
    counts_map = child_counts_map
    if counts_map is None:
        counts_map = {}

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


def subtree_size(nodes: list[FileNode]) -> int:
    """一组节点的体积合计（文件夹记 0）。"""
    return sum(int(node.size or 0) for node in nodes if not node.is_dir)


def quota_owner(user_id: int) -> tuple[str, int]:
    """个人空间的配额归属键。"""
    return OWNER_USER, user_id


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
    """写入文件：先校验大小与容量，再落盘、记账、写节点。"""
    limit = settings.UPLOAD_MAX_MB * 1024 * 1024
    if len(data) > limit:
        raise AppError("FILE_TOO_LARGE", f"演示版单文件上限 {settings.UPLOAD_MAX_MB}MB", 413)
    if not data:
        raise AppError("VALIDATION_ERROR", "不能上传空文件", 422)

    await quotasvc.ensure_capacity(db, owner_type, owner_id, len(data))

    final_name = await unique_name(db, owner_type, owner_id, parent_id, filename or "未命名")
    store = storagesvc.get_storage()
    key = storagesvc.new_key(owner_type, owner_id, final_name)
    written = store.save(data, key)

    node = FileNode(
        owner_type=owner_type,
        owner_id=owner_id,
        parent_id=parent_id,
        is_dir=False,
        name=final_name,
        mime=guess_mime(final_name),
        size=written,
        sha256=hashlib.sha256(data).hexdigest(),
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
            if store.make_thumbnail(key, dst, THUMB_HEIGHT)[0]:
                node.thumb_key = dst
        except Exception:  # noqa: BLE001 - 缩略图失败不影响上传
            node.thumb_key = None
    await quotasvc.add(
        db, owner_type, owner_id, written, file_delta=1, commit=False
    )
    if commit:
        await db.commit()
    return node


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
                store.delete(item.storage_key)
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
            store.delete(node.storage_key)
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


async def find_dir_by_name(
    db: AsyncSession, owner_type: str, owner_id: int, name: str
) -> FileNode | None:
    """按名字找目录（分享页定位 `设计稿` 用）。"""
    result = await db.execute(
        select(FileNode).where(
            FileNode.owner_type == owner_type,
            FileNode.owner_id == owner_id,
            FileNode.is_dir.is_(True),
            FileNode.name == name,
            FileNode.deleted_at.is_(None),
        )
    )
    return result.scalar_one_or_none()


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


async def ensure_space(db: AsyncSession, space_id: int) -> Space:
    """取空间或抛 404。"""
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")
    return space


__all__ = [
    "SORT_FIELDS",
    "SORT_LABELS",
    "TYPE_FILTERS",
    "ItemView",
    "DirView",
    "DownloadStream",
    "get_node",
    "children_count",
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
    "subtree_size",
    "quota_owner",
    "unique_name",
    "guess_mime",
    "create_folder",
    "upload",
    "rename",
    "move",
    "soft_delete",
    "restore",
    "purge",
    "empty_trash",
    "open_download",
    "open_thumbnail",
    "THUMB_HEIGHT",
    "image_nodes",
    "find_dir_by_name",
    "space_root",
    "ensure_space",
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


async def open_thumbnail(db: AsyncSession, node: FileNode) -> tuple[bytes, str]:
    """读取节点缩略图字节（mime 固定 image/png）。

    取图三级兜底，保证「有 thumb_key 就一定能出图」：
    1. `thumbs/node-{id}.png` 存在 → 直接流式返回；
    2. 文件缺失（例如只复制了 SQLite 的测试环境）但源文件在 → 现场重建；
    3. 源文件也不在 → 内存生成中性底图。
    """
    if not node.thumb_key:
        raise NotFoundError("该文件没有缩略图")
    store = storagesvc.get_storage()
    if store.exists(node.thumb_key):
        return b"".join(store.open_stream(node.thumb_key)), "image/png"
    if node.storage_key and store.exists(node.storage_key):
        if store.make_thumbnail(node.storage_key, node.thumb_key, THUMB_HEIGHT)[0]:
            return b"".join(store.open_stream(node.thumb_key)), "image/png"
    data = _placeholder_thumbnail()
    if not data:
        raise NotFoundError("缩略图文件缺失")
    return data, "image/png"


async def image_nodes(db: AsyncSession) -> list[FileNode]:
    """全部图片节点（seed 生成缩略图用）。"""
    rows = await db.execute(
        select(FileNode).where(
            FileNode.is_dir.is_(False), FileNode.mime.like("image/%")
        )
    )
    return list(rows.scalars().all())
