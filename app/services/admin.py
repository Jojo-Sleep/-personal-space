"""后台用户服务（G2）：用户与配额列表、配额/状态调整、重置密码、详情。

统计口径与演示体量的差异在这里显式区分：
- 列表行 = 真实 `user` 表（36 行，分页）；
- chips 上的 `1,286 / 12` 来自 `stat_snapshot`（统计口径）。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time, smart_time
from app.errors import NotFoundError, ValidationError
from app.models.file import FileNode, QuotaUsage
from app.models.user import LoginLog, User
from app.services import quota as quotasvc
from app.services import stats
from app.security import humanize_bytes, hash_password

FILTERS = ("all", "user", "disabled", "admin")
PER_PAGE = 20
PAUSE_TEXT = "已满 · 已暂停上传"


@dataclass(slots=True)
class UserRow:
    """G2 表格一行。"""

    user: User
    quota: quotasvc.QuotaView
    pct: int
    level: str
    status_label: str
    group_label: str
    last_login_text: str
    paused: bool
    disabled: bool


async def _quota_map(db: AsyncSession, user_ids: list[int]) -> dict[int, QuotaUsage]:
    """批量取配额账本。"""
    if not user_ids:
        return {}
    rows = await db.execute(
        select(QuotaUsage).where(
            QuotaUsage.owner_type == "user", QuotaUsage.owner_id.in_(user_ids)
        )
    )
    return {row.owner_id: row for row in rows.scalars().all()}


def _to_row(user: User, quota_row: QuotaUsage | None) -> UserRow:
    """ORM → 表格行（缺失账本时按 0 处理）。"""
    if quota_row is None:
        view = quotasvc.QuotaView(
            owner_type="user",
            owner_id=user.id,
            occupied=0,
            trash=0,
            capacity=int(user.quota_bytes or 0),
        )
    else:
        view = quotasvc.view_of(quota_row)
    pct = view.percent
    disabled = user.status != "active"
    return UserRow(
        user=user,
        quota=view,
        pct=pct,
        level="full" if pct >= 100 else view.level,
        status_label="已禁用" if disabled else "正常",
        group_label=user.group_name or "—",
        last_login_text=smart_time(user.last_login_at) if user.last_login_at else "从未登录",
        paused=pct >= 100,
        disabled=disabled,
    )


async def list_users(
    db: AsyncSession,
    *,
    filter: str = "all",
    q: str = "",
    page: int = 1,
    per_page: int = PER_PAGE,
) -> tuple[list[UserRow], int]:
    """按 chips / 关键词筛选并分页。

    后台账号（`admin_user` 关联的 3 个前台账号）只属于「管理员」chip，
    不得混进普通用户列表 —— 见 PRD §6.8「用户与配额」。
    排序：按账号 id 让设计稿的 5 个示例行（陈舒/周野/李潇/王骁/苏叙）落在第 1 页。
    """
    admin_ids = set(await _admin_user_ids(db))
    stmt = select(User)
    if filter == "disabled":
        stmt = stmt.where(User.status == "disabled")
    if admin_ids and filter != "admin":
        stmt = stmt.where(User.id.notin_(admin_ids))
    if filter == "admin" and not admin_ids:
        stmt = stmt.where(User.id < 0)

    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                User.display_name.ilike(pattern),
                User.username.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    rows = list((await db.execute(stmt)).scalars().all())
    quota_map = await _quota_map(db, [user.id for user in rows])
    items = [_to_row(user, quota_map.get(user.id)) for user in rows]

    if filter == "admin":
        items = [item for item in items if item.user.id in admin_ids]

    # 按账号 id 排序：让设计稿的 5 个示例行（陈舒/周野/李潇/王骁/苏叙）都落在第 1 页
    items.sort(key=lambda item: item.user.id)
    total = len(items)
    start = (max(1, page) - 1) * per_page
    return items[start : start + per_page], total


async def _admin_user_ids(db: AsyncSession) -> list[int]:
    """后台身份对应的前台账号 id。"""
    from app.models.admin import AdminUser

    rows = await db.execute(select(AdminUser.user_id))
    return [int(value) for (value,) in rows.all()]


async def summary(db: AsyncSession) -> dict[str, Any]:
    """G2 头部与 chips 的计数：总数/禁用取快照，管理员取真实行数。"""
    snapshots = await stats.snapshots(db)

    def num(key: str, default: int = 0) -> int:
        return int(stats.snapshot_value(snapshots, key, default) or 0)

    admin_count = len(await _admin_user_ids(db))
    admin_ids = await _admin_user_ids(db)
    # 逐个查询后立刻取标量：同一个 Result 不能二次 scalar_one()
    total_result = await db.execute(
        select(func.count()).select_from(User).where(User.id.notin_(admin_ids or [-1]))
    )
    real_total = int(total_result.scalar_one() or 0)
    disabled_result = await db.execute(
        select(func.count())
        .select_from(User)
        .where(User.status == "disabled", User.id.notin_(admin_ids or [-1]))
    )
    real_disabled = int(disabled_result.scalar_one() or 0)
    return {
        "total": num("active_users") or real_total,
        "disabled": num("disabled_users", real_disabled),
        "admins": admin_count,
        "real_total": real_total,
        "real_disabled": real_disabled,
        "default_quota_text": "20 GB",
    }


async def get_user(db: AsyncSession, user_id: int) -> User:
    """取账号或 404。"""
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("用户不存在")
    return user


async def row_of(db: AsyncSession, user: User) -> UserRow:
    """单个账号的表格行。"""
    rows = await _quota_map(db, [user.id])
    return _to_row(user, rows.get(user.id))


async def set_quota(db: AsyncSession, user_id: int, quota_gb: float) -> UserRow:
    """调整配额上限（GB），同步账本 capacity。"""
    if quota_gb is None or quota_gb <= 0:
        raise ValidationError("配额必须大于 0")
    user = await get_user(db, user_id)
    capacity = int(float(quota_gb) * 1024**3)
    user.quota_bytes = capacity
    row = await quotasvc._get_row(db, "user", user_id)  # noqa: SLF001 - 同层服务复用
    if row is not None:
        row.capacity_bytes = capacity
        row.reconciled_at = app_time()
    await db.flush()
    await db.commit()
    return await row_of(db, user)


async def set_status(db: AsyncSession, user_id: int, status: str) -> UserRow:
    """启用 / 禁用账号（禁用后不能登录）。"""
    if status not in ("active", "disabled"):
        raise ValidationError("状态取值不合法")
    user = await get_user(db, user_id)
    user.status = status
    await db.flush()
    await db.commit()
    return await row_of(db, user)


async def reset_password(db: AsyncSession, user_id: int) -> str:
    """重置为随机临时密码并返回明文（演示版直接展示一次）。"""
    user = await get_user(db, user_id)
    temp = f"tmp-{secrets.token_urlsafe(6)}"
    user.password_hash = hash_password(temp)
    await db.flush()
    await db.commit()
    return temp


async def top_files(db: AsyncSession, user_id: int, limit: int = 5) -> list[dict[str, Any]]:
    """占用最大的 5 个文件（G2 抽屉）。"""
    rows = await db.execute(
        select(FileNode)
        .where(
            FileNode.owner_type == "user",
            FileNode.owner_id == user_id,
            FileNode.deleted_at.is_(None),
            FileNode.is_dir.is_(False),
        )
        .order_by(FileNode.size.desc())
        .limit(limit)
    )
    return [
        {"name": node.name, "size_text": humanize_bytes(node.size)}
        for node in rows.scalars().all()
    ]


async def recent_login_rows(db: AsyncSession, user_id: int, limit: int = 5) -> list[LoginLog]:
    """最近 5 条登录记录。"""
    rows = await db.execute(
        select(LoginLog)
        .where(LoginLog.user_id == user_id)
        .order_by(LoginLog.created_at.desc())
        .limit(limit)
    )
    return list(rows.scalars().all())


__all__ = [
    "UserRow",
    "FILTERS",
    "PER_PAGE",
    "PAUSE_TEXT",
    "list_users",
    "summary",
    "get_user",
    "row_of",
    "set_quota",
    "set_status",
    "reset_password",
    "top_files",
    "recent_login_rows",
]
