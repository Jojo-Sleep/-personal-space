"""分享服务：链接校验链、提取码限流、投递箱上传、状态与文案。

校验顺序（架构 §7.4，任一失败都给统一的对外文案，不泄露差异）：
链接存在 → 状态生效 → 未过期 → 提取码 → 下载次数上限。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi import UploadFile

from app.config import settings
from app.db.base import app_time, smart_time
from app.errors import AppError, NotFoundError
from app.models.file import OWNER_SPACE, FileNode
from app.models.share import (
    LINK_ACTIVE,
    LINK_DISABLED,
    MODE_DOWNLOAD,
    MODE_EDIT,
    MODE_LABELS,
    MODE_PREVIEW,
    MODE_UPLOAD,
    MODES,
    ShareLink,
)
from app.security import safe_compare
from app.services import file as filesvc
from app.services import stats

MAX_CODE_ATTEMPTS = 5
CODE_WINDOW_SECONDS = 900
GRANT_MAX_AGE = 1800  # 提取码通过后的授权有效期（30 分钟）
#: 对外短链域名（演示版为占位域名，带 scheme 便于前端直接复制/打开）。
PUBLIC_DOMAIN = "https://space.zhiyuan.dev"

LIMIT_TEXT = "下载次数已用尽"

#: `PATCH /api/shares/{id}` 的有效期选项（**单位是天**，`0` = 不限期）。
EXPIRY_OPTIONS: tuple[int, ...] = (0, 1, 7, 30)


@dataclass(slots=True)
class ShareView:
    """卡片与公开页共用的展示字段。"""

    link: ShareLink
    url: str
    expiry_text: str
    mode_text: str
    status_text: str
    status_tone: str


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def short_url(code: str) -> str:
    """对外短链：`https://space.zhiyuan.dev/s/<code>`（演示版为静态占位域名）。"""
    return f"{PUBLIC_DOMAIN}/s/{code}"


def new_code(prefix: str = "share") -> str:
    """生成 4 位短码：`design-a7f3` 风格。"""
    alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
    tail = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"{prefix}-{tail}"


def new_access_code() -> str:
    """生成 4 位数字提取码。"""
    return f"{secrets.randbelow(10000):04d}"


async def get_by_code(db: AsyncSession, code: str) -> ShareLink | None:
    """按短码取链接。"""
    if not code:
        return None
    result = await db.execute(select(ShareLink).where(ShareLink.code == code))
    return result.scalar_one_or_none()


def is_expired(link: ShareLink) -> bool:
    """是否已过期（演示时钟）。"""
    return link.expires_at is not None and link.expires_at <= app_time()


async def resolve(db: AsyncSession, code: str) -> ShareLink | None:
    """校验链前两环：存在 + 生效 + 未过期。任一失败统一返回 None。"""
    link = await get_by_code(db, code)
    if link is None:
        return None
    if link.status != LINK_ACTIVE:
        return None
    if is_expired(link):
        return None
    return link


def download_allowed(link: ShareLink) -> bool:
    """是否允许下载（投递箱与仅预览都不允许）。"""
    return link.mode == MODE_DOWNLOAD


def can_edit(link: ShareLink) -> bool:
    """访客是否可在线编辑（仅 `edit` 模式）。"""
    return link.mode == MODE_EDIT


def attempts_key(link: ShareLink, client_key: str) -> str:
    """提取码尝试计数的缓存键。"""
    return f"share:{link.code}:{client_key or '-'}"


async def verify_code(
    db: AsyncSession, link: ShareLink, submitted: str, *, client_key: str = ""
) -> tuple[bool, int, int]:
    """校验提取码。

    Returns:
        (是否通过, 剩余尝试次数, 建议 HTTP 状态码或 0)
    """
    if not link.need_code:
        return True, MAX_CODE_ATTEMPTS, 0

    key = attempts_key(link, client_key)
    used = int(stats.cache_get(key, 0) or 0)
    if used >= MAX_CODE_ATTEMPTS:
        return False, 0, 429

    if safe_compare((submitted or "").strip(), link.access_code or ""):
        stats.cache_delete(key)
        return True, MAX_CODE_ATTEMPTS - used, 0

    used = stats.cache_incr(key, CODE_WINDOW_SECONDS)
    return False, max(0, MAX_CODE_ATTEMPTS - used), 0


async def touch(db: AsyncSession, link: ShareLink, *, download: bool = False, commit: bool = True) -> None:
    """记录一次访问（下载额外累加计数并校验上限）。"""
    link.access_count = int(link.access_count or 0) + 1
    link.last_access_at = app_time()
    if download:
        if link.max_downloads is not None and link.download_count >= link.max_downloads:
            raise AppError("LIMIT_REACHED", LIMIT_TEXT, 410)
        link.download_count = int(link.download_count or 0) + 1
    await db.flush()
    if commit:
        await db.commit()


# ---------------------------------------------------------------------------
# 创建与状态
# ---------------------------------------------------------------------------


async def create(
    db: AsyncSession,
    *,
    created_by: int,
    title: str,
    mode: str = MODE_PREVIEW,
    space_id: int | None = None,
    node_id: int | None = None,
    expires_in: int = 0,
    need_code: bool = False,
    access_code: str | None = None,
    code_prefix: str = "share",
    commit: bool = True,
) -> ShareLink:
    """创建分享链接（`expires_in` 天，0/None 表示不限期）。"""
    if mode not in MODES:
        raise AppError("VALIDATION_ERROR", "权限取值不合法", 422)
    if not space_id and not node_id:
        raise AppError("VALIDATION_ERROR", "请选择要分享的空间或文件", 422)
    if mode == MODE_EDIT and node_id:
        node = await db.get(FileNode, node_id)
        if node is not None and node.is_dir:
            raise AppError(
                "VALIDATION_ERROR", "文件夹不支持在线编辑链接，请选择具体文件", 422
            )

    code = new_code(code_prefix)
    while await get_by_code(db, code) is not None:
        code = new_code(code_prefix)

    link = ShareLink(
        code=code,
        title=(title or "未命名分享")[:120],
        space_id=space_id,
        node_id=node_id,
        created_by=created_by,
        mode=mode,
        need_code=need_code,
        access_code=(access_code or (new_access_code() if need_code else None)),
        expires_at=(
            app_time() + timedelta(days=int(expires_in)) if expires_in else None
        ),
        max_downloads=None,
        download_count=0,
        access_count=0,
        status=LINK_ACTIVE,
        last_access_at=None,
        created_at=app_time(),
    )
    db.add(link)
    await db.flush()
    if commit:
        await db.commit()
    return link


async def set_status(
    db: AsyncSession, link: ShareLink, status: str, *, commit: bool = True
) -> ShareLink:
    """启用 / 停用。"""
    if status not in (LINK_ACTIVE, LINK_DISABLED):
        raise AppError("VALIDATION_ERROR", "状态取值不合法", 422)
    link.status = status
    await db.flush()
    if commit:
        await db.commit()
    return link


def _fresh_access_code(current: str | None) -> str:
    """生成一个与 `current` **不同**的 4 位码。

    `new_access_code()` 是 0000–9999 的随机数，有 1/10000 的概率撞上旧码；
    「重置提取码」这个动作语义上必须换掉旧码，否则用户会以为没生效。
    """
    code = new_access_code()
    while code == current:
        code = new_access_code()
    return code


async def update_settings(
    db: AsyncSession,
    link: ShareLink,
    *,
    title: str | None = None,
    mode: str | None = None,
    expires_in: int | None = None,
    need_code: bool | None = None,
    regenerate_code: bool = False,
    commit: bool = True,
) -> ShareLink:
    """按「省略即不改」语义更新分享设置。

    Args:
        db: 会话。
        link: 目标链接。
        title: 新标题（`None` = 不改）。
        mode: `preview` / `download` / `upload`（`None` = 不改）。
        expires_in: **天**；`None` = 保持原 `expires_at` 不动，`0` = 改为不限期。
        need_code: `None` = 不改；`False` 会同时清空 `access_code`；
            `True` 且原本无码时自动补一个。
        regenerate_code: 换一个新码（只在 `need_code` 为真时有意义）。
        commit: 是否提交。

    Returns:
        更新后的链接。

    Raises:
        AppError: `mode` / `expires_in` 取值非法（422）。
    """
    if mode is not None:
        if mode not in MODES:
            raise AppError("VALIDATION_ERROR", "权限取值不合法", 422)
        link.mode = mode

    if title is not None:
        link.title = title[:120]

    if expires_in is not None:
        if int(expires_in) not in EXPIRY_OPTIONS:
            raise AppError("VALIDATION_ERROR", "有效期取值不合法", 422)
        days = int(expires_in)
        # `0` 显式表示"改为不限期"；只有当调用方真的传了 expires_in 才动这个字段
        link.expires_at = app_time() + timedelta(days=days) if days else None

    if need_code is not None:
        link.need_code = need_code
        if not need_code:
            # 关掉提取码 → 旧码立即失效，别在库里留一个"看似能用"的字符串
            link.access_code = None
        elif regenerate_code or not link.access_code:
            link.access_code = _fresh_access_code(link.access_code)
    elif regenerate_code and link.need_code:
        link.access_code = _fresh_access_code(link.access_code)

    await db.flush()
    if commit:
        await db.commit()
    return link


# ---------------------------------------------------------------------------
# 投递箱
# ---------------------------------------------------------------------------


async def deliver_upload(
    db: AsyncSession,
    link: ShareLink,
    *,
    filename: str,
    upload: UploadFile,
    created_by: int | None = None,
) -> FileNode:
    """投递箱上传：落到空间根目录，绝不返回其他文件信息。"""
    if link.mode != MODE_UPLOAD:
        raise AppError("FORBIDDEN", "该链接不接受上传", 403)
    if not link.space_id:
        raise AppError("FORBIDDEN", "该链接不接受上传", 403)

    parent_id: int | None = None
    root = await filesvc.space_root(db, link.space_id)
    if root is not None and root.is_dir:
        parent_id = root.id

    node = await filesvc.upload_stream(
        db,
        owner_type=OWNER_SPACE,
        owner_id=link.space_id,
        parent_id=parent_id,
        filename=filename,
        upload=upload,
        created_by=created_by or link.created_by or 0,
    )
    await touch(db, link)
    return node


# ---------------------------------------------------------------------------
# 查询与文案
# ---------------------------------------------------------------------------


async def list_for_space(db: AsyncSession, space_id: int) -> list[ShareLink]:
    """某空间的分享链接。"""
    result = await db.execute(
        select(ShareLink)
        .where(ShareLink.space_id == space_id)
        .order_by(ShareLink.id)
    )
    return list(result.scalars().all())


def expiry_text(link: ShareLink) -> str:
    """`7 天后过期` / `不限期` / `已过期`。"""
    if link.expires_at is None:
        return "不限期"
    if is_expired(link):
        return "已过期"
    days = max(0, (link.expires_at - app_time()).days)
    if days <= 0:
        return f"{smart_time(link.expires_at)}过期"
    return f"{days} 天后过期"


def mode_text(link: ShareLink) -> str:
    """权限说明文案。"""
    return {
        MODE_PREVIEW: "仅预览不可下载",
        MODE_DOWNLOAD: "可下载",
        MODE_UPLOAD: "对方仅可上传，看不到其他文件",
        MODE_EDIT: "凭链接可在线编辑，保存即覆盖原文件",
    }.get(link.mode, link.mode)


def status_text(link: ShareLink) -> str:
    """状态文案。"""
    if link.status == LINK_DISABLED:
        return "已停用"
    if is_expired(link):
        return "已过期"
    return "生效中"


def status_tone(link: ShareLink) -> str:
    """状态徽章色（moss 生效 / muted 停用）。"""
    return "moss" if status_text(link) == "生效中" else "muted"


def view_of(link: ShareLink) -> ShareView:
    """打包成卡片视图。"""
    return ShareView(
        link=link,
        url=short_url(link.code),
        expiry_text=expiry_text(link),
        mode_text=mode_text(link),
        status_text=status_text(link),
        status_tone=status_tone(link),
    )


def grant_token(link: ShareLink, signer) -> str:
    """生成提取码通过后的授权 token（30 分钟）。"""
    return signer(f"share:{link.code}")


def grant_valid(token: str | None, link: ShareLink, unsigner) -> bool:
    """校验授权 token 是否属于该链接。"""
    if not token:
        return False
    value = unsigner(token, GRANT_MAX_AGE)
    return bool(value) and value == f"share:{link.code}"


async def browse_items(db: AsyncSession, link: ShareLink) -> list[filesvc.ItemView]:
    """浏览态列出的文件（预览/下载模式）。

    空间链接从空间根开始；单文件链接只列该节点。
    """
    if link.node_id:
        node = await db.get(FileNode, link.node_id)
        if node is None:
            return []
        if node.is_dir:
            nodes = await filesvc.list_dir(db, node.owner_type, node.owner_id, node.id)
        else:
            nodes = [node]
    elif link.space_id:
        # 空间没有显式根目录节点：顶层文件/文件夹的 parent_id 就是 None。
        # 不能拿 space_root()（它优先返回第一个目录，没有目录时会返回第一个文件）
        # 当成目录去列子节点，否则「文件都在根下」的空间会被误判为空。
        nodes = await filesvc.list_dir(db, OWNER_SPACE, link.space_id, None)
    else:
        nodes = []
    counts_map = await filesvc.child_counts(db, [n.id for n in nodes if n.is_dir])
    return filesvc.build_items(db, nodes, counts_map)


async def content_node(
    db: AsyncSession, link: ShareLink, node_id: int
) -> FileNode | None:
    """该链接是否有权读写 `node_id` 的内容；无权返回 `None`。

    范围规则：
    - 单文件链接：只认 `link.node_id` 本身，目录/已删除一律不可用；
    - 空间链接：只要节点仍属于该空间且未删除、不是目录即可。
    不做「空间链接只能编辑根目录」的额外收窄——访客本来就拿到了整个空间的编辑权，
    按 id 访问子目录里的文件不扩大任何权限。
    """
    if link.node_id is not None:
        if int(link.node_id) != int(node_id):
            return None
    elif link.space_id is None:
        return None

    node = await db.get(FileNode, node_id)
    if node is None or node.is_dir or node.deleted_at is not None:
        return None
    if link.node_id is None:
        if node.owner_type != OWNER_SPACE or int(node.owner_id) != int(link.space_id or 0):
            return None
    return node


def content_version(content: dict[str, Any]) -> str:
    """内容版本令牌（`text` + `html` 的哈希）。

    为什么不用 `updated_at`：演示时钟冻结在固定日期（`DEMO_MODE`），
    保存后时间不会变，用它做乐观锁等于永远不冲突。内容哈希只依赖真实字节，
    演示库与真实库行为一致。
    """
    raw = f"{content.get('text') or ''}\0{content.get('html') or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def ensure_link(db: AsyncSession, share_id: int) -> ShareLink:
    """按 id 取链接或抛 404。"""
    link = await db.get(ShareLink, share_id)
    if link is None:
        raise NotFoundError("链接不存在")
    return link


__all__ = [
    "ShareView",
    "MAX_CODE_ATTEMPTS",
    "GRANT_MAX_AGE",
    "PUBLIC_DOMAIN",
    "LIMIT_TEXT",
    "EXPIRY_OPTIONS",
    "short_url",
    "new_code",
    "new_access_code",
    "get_by_code",
    "is_expired",
    "resolve",
    "download_allowed",
    "can_edit",
    "verify_code",
    "touch",
    "create",
    "set_status",
    "update_settings",
    "deliver_upload",
    "list_for_space",
    "expiry_text",
    "mode_text",
    "status_text",
    "status_tone",
    "view_of",
    "grant_token",
    "grant_valid",
    "browse_items",
    "content_node",
    "content_version",
    "ensure_link",
    "MODE_PREVIEW",
    "MODE_DOWNLOAD",
    "MODE_UPLOAD",
    "MODE_EDIT",
    "MODES",
    "MODE_LABELS",
    "settings",
]
