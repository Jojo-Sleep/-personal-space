"""后台用户服务（G2）：用户与配额列表、配额/状态调整、重置密码、详情。

统计口径与演示体量的差异在这里显式区分：
- 列表行 = 真实 `user` 表（36 行，分页）；
- chips 上的 `1,286 / 12` 来自 `stat_snapshot`（统计口径）。
"""

from __future__ import annotations

import math
import re
import secrets
import shutil
from dataclasses import dataclass
from typing import Any

import anyio
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import app_time, smart_time
from app.errors import AppError, NotFoundError, ValidationError
from app.models.file import FileNode, QuotaUsage
from app.models.space import Space
from app.models.user import LoginLog, User
from app.services import quota as quotasvc
from app.services import stats
from app.security import humanize_bytes, hash_password

PER_PAGE = 20
PAUSE_TEXT = "已满 · 已暂停上传"

# ---- 新建账号的校验边界（与 `app/api/admin.py:POST /admin/users` 的契约一致）----
# 用户名是唯一身份：中文 / 英文字母 / 数字 / 下划线 / 点号，1–32 位，不允许其他符号。
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.\u4e00-\u9fa5]{1,32}$")
USERNAME_HINT = "用户名需为 1–32 位，可包含中文、字母、数字、下划线、点号（可任意组合）"
# 管理端「重置密码」统一重置为该密码（演示环境约定）。
RESET_PASSWORD = "12345678"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PASSWORD_MIN_LENGTH = 8
DISPLAY_NAME_MAX_LENGTH = 64
QUOTA_MIN_GB = 1
QUOTA_MAX_GB = 1024
DEFAULT_NEW_USER_QUOTA_GB = 20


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


def _text(value: Any) -> str:
    """把请求体里的任意值收敛成去空白字符串（`None` → 空串）。"""
    if value is None:
        return ""
    return str(value).strip()


def _parse_quota_gb(quota_gb: Any, *, allow_default: bool = True) -> int:
    """校验配额上限（GB），返回字节数。

    Args:
        quota_gb: 请求体里的原始值（可能是 `int` / `float` / 字符串 / `None`）。
        allow_default: 「缺省」的语义。**建号**时 `None` / 空串表示"用默认 20 GB"
            （传 `True`）；**调整配额**时 `None` 必须报错 —— 否则
            `{"quota_gb": null}` 会被悄悄改成默认值，把"调整"变成"重置"（传 `False`）。

    Raises:
        ValidationError: 不是有限数字、缺省但 `allow_default=False`、
            或落在 1–1024 GB 之外（HTTP 422，绝不是 500）。
    """
    if quota_gb is None or quota_gb == "":
        if not allow_default:
            raise ValidationError("请填写配额（GB）")
        value = float(DEFAULT_NEW_USER_QUOTA_GB)
    else:
        try:
            value = float(quota_gb)
        except (TypeError, ValueError):
            raise ValidationError("配额需为数字（GB）") from None
    # `float("nan")` / `float("inf")` 能穿过区间比较，随后 `int(nan)` 会抛
    # ValueError 变成 500 —— 显式挡掉，保证非数字一律 422。
    if not math.isfinite(value):
        raise ValidationError("配额需为数字（GB）")
    if value < QUOTA_MIN_GB or value > QUOTA_MAX_GB:
        raise ValidationError(f"配额需在 {QUOTA_MIN_GB}–{QUOTA_MAX_GB} GB 之间")
    return int(value * 1024**3)


async def create_user(
    db: AsyncSession,
    *,
    username: Any,
    password: Any,
    quota_gb: Any = DEFAULT_NEW_USER_QUOTA_GB,
    email: Any = None,
    display_name: Any = None,
    group_name: Any = None,
    commit: bool = True,
) -> UserRow:
    """新建前台账号，并**同步建好配额账本行**。

    账号身份只有用户名：邮箱 / 展示名 / 所属组都不再由用户填写。
    `email` 与 `display_name` 保留为内部字段（数据库历史列），缺省时自动生成：
    - `display_name` 直接取用户名；
    - `email` 写成 `user-<随机串>@local` 占位，仅满足历史唯一约束，不对外展示。
    `PS_BOOTSTRAP_ADMIN_EMAIL` 仍可用于首启管理员，因此保留显式传入能力。

    Args:
        username: 登录名，1–32 位中文 / 字母 / 数字 / 下划线 / 点号（大小写不敏感唯一）。
        password: 明文密码，至少 8 位（落库为 argon2id 哈希）。
        quota_gb: 配额上限（GB），1–1024，缺省 20。
        email: 仅内部使用，缺省自动生成占位邮箱。
        display_name: 仅内部使用，缺省与用户名一致。
        group_name: 仅内部使用，缺省为空。
        commit: 是否在返回前提交。`False` 便于调用方把「建账号 + 建后台身份 +
            写审计」放进同一个事务（首启 bootstrap 就是这样用的）。

    Returns:
        新账号的表格行（含配额视图，`pct` 为 0）。

    Raises:
        ValidationError: 入参不合法（HTTP 422）。
        AppError: 用户名已被占用（HTTP 409 `USERNAME_TAKEN`）。
    """
    clean_username = _text(username)
    raw_password = "" if password is None else str(password)

    if not USERNAME_PATTERN.match(clean_username):
        raise ValidationError(USERNAME_HINT)
    if len(raw_password) < PASSWORD_MIN_LENGTH:
        raise ValidationError(f"密码至少 {PASSWORD_MIN_LENGTH} 位")
    capacity = _parse_quota_gb(quota_gb)

    # 唯一性按小写比较：登录侧 `auth._find_user` 同样小写化，
    # 否则 `Lin` 与 `lin` 能建出两个账号却永远只能登录其中一个。
    taken_username = await db.execute(
        select(User.id).where(func.lower(User.username) == clean_username.lower())
    )
    if taken_username.scalar_one_or_none() is not None:
        raise AppError("USERNAME_TAKEN", f"用户名「{clean_username}」已被占用", 409)

    clean_email = _text(email)
    if clean_email:
        if not EMAIL_PATTERN.match(clean_email):
            raise ValidationError("邮箱格式不正确")
        taken_email = await db.execute(
            select(User.id).where(func.lower(User.email) == clean_email.lower())
        )
        if taken_email.scalar_one_or_none() is not None:
            raise AppError("EMAIL_TAKEN", f"邮箱「{clean_email}」已被注册", 409)
    else:
        clean_email = f"user-{secrets.token_hex(8)}@local"

    clean_display = _text(display_name) or clean_username
    if len(clean_display) > DISPLAY_NAME_MAX_LENGTH:
        raise ValidationError(f"展示名称最多 {DISPLAY_NAME_MAX_LENGTH} 个字符")
    clean_group = _text(group_name) or None

    user = User(
        username=clean_username,
        email=clean_email,
        # argon2 是刻意设计的慢哈希（CPU 密集），放线程池避免阻塞事件循环
        password_hash=await anyio.to_thread.run_sync(hash_password, raw_password),
        display_name=clean_display,
        quota_bytes=capacity,
        group_name=clean_group,
        status="active",
        theme="light",
    )
    db.add(user)
    await db.flush()

    db.add(
        QuotaUsage(
            owner_type="user",
            owner_id=user.id,
            used_bytes=0,
            trash_bytes=0,
            file_count=0,
            folder_count=0,
            capacity_bytes=capacity,
            reconciled_at=app_time(),
        )
    )
    await db.flush()
    if commit:
        await db.commit()
    return await row_of(db, user)


@dataclass(slots=True)
class StorageRow:
    """存储管理里的一行（用户或空间）。"""

    kind: str
    id: int
    name: str
    quota: quotasvc.QuotaView
    note: str


@dataclass(slots=True)
class StorageOverview:
    """磁盘真实容量 + 所有用户/空间的配额与占用。"""

    disk_total: int
    disk_used: int
    disk_free: int
    allocated: int
    occupied: int
    trash: int
    users: list[StorageRow]
    spaces: list[StorageRow]


async def storage_overview(db: AsyncSession) -> StorageOverview:
    """超管存储管理：磁盘总量/剩余 + 用户与空间的细分占用。"""
    try:
        usage = shutil.disk_usage(settings.STORAGE_DIR)
        disk_total, disk_used, disk_free = usage.total, usage.used, usage.free
    except OSError:
        disk_total = disk_used = disk_free = 0
    user_rows = (await db.execute(select(User).order_by(User.id))).scalars().all()
    space_rows = (await db.execute(select(Space).order_by(Space.id))).scalars().all()

    users: list[StorageRow] = []
    spaces: list[StorageRow] = []
    allocated = 0
    occupied = 0
    trash = 0
    for user in user_rows:
        view = await quotasvc.account(db, "user", user.id)
        allocated += int(user.quota_bytes or 0)
        occupied += view.occupied
        trash += view.trash
        users.append(
            StorageRow(
                "user",
                user.id,
                user.username,
                view,
                "已禁用" if user.status != "active" else "",
            )
        )
    for space in space_rows:
        view = await quotasvc.account(db, "space", space.id)
        allocated += int(space.quota_bytes or 0)
        occupied += view.occupied
        trash += view.trash
        spaces.append(StorageRow("space", space.id, space.name, view, f"{space.member_count} 人"))
    users.sort(key=lambda row: row.quota.occupied, reverse=True)
    spaces.sort(key=lambda row: row.quota.occupied, reverse=True)
    return StorageOverview(
        disk_total=int(disk_total),
        disk_used=int(disk_used),
        disk_free=int(disk_free),
        allocated=allocated,
        occupied=occupied,
        trash=trash,
        users=users,
        spaces=spaces,
    )


async def set_space_quota(db: AsyncSession, space_id: int, quota_gb: Any) -> StorageRow:
    """调整共享空间的配额上限（GB），同步账本 capacity。"""
    capacity = _parse_quota_gb(quota_gb, allow_default=False)
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")
    space.quota_bytes = capacity
    row = await quotasvc._get_row(db, "space", space_id)  # noqa: SLF001 - 同层服务复用
    if row is None:
        view = await quotasvc.reconcile(db, "space", space_id)
        row = await quotasvc._get_row(db, "space", space_id)  # noqa: SLF001
        if row is None:
            return StorageRow("space", space.id, space.name, view, f"{space.member_count} 人")
    row.capacity_bytes = capacity
    await db.commit()
    view = await quotasvc.account(db, "space", space_id)
    return StorageRow("space", space.id, space.name, view, f"{space.member_count} 人")


async def set_quota(db: AsyncSession, user_id: int, quota_gb: Any) -> UserRow:
    """调整配额上限（GB），同步 `user.quota_bytes` 与账本 `capacity_bytes`。

    与建号接口共用 `_parse_quota_gb` 的 **1–1024 GB** 口径（`allow_default=False`：
    调整时缺失配额必须报错，不能悄悄重置成默认 20 GB）。
    入参在服务层收敛，API 层不再裸 `float()` —— 传 `"abc"` 是 422 而不是 500。
    """
    capacity = _parse_quota_gb(quota_gb, allow_default=False)
    user = await get_user(db, user_id)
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
    """重置为固定密码 12345678 并返回明文（演示版直接展示）。"""
    user = await get_user(db, user_id)
    user.password_hash = await anyio.to_thread.run_sync(hash_password, RESET_PASSWORD)
    await db.flush()
    await db.commit()
    return RESET_PASSWORD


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
    "PER_PAGE",
    "PAUSE_TEXT",
    "USERNAME_PATTERN",
    "EMAIL_PATTERN",
    "PASSWORD_MIN_LENGTH",
    "DISPLAY_NAME_MAX_LENGTH",
    "QUOTA_MIN_GB",
    "QUOTA_MAX_GB",
    "DEFAULT_NEW_USER_QUOTA_GB",
    "list_users",
    "summary",
    "get_user",
    "row_of",
    "create_user",
    "set_quota",
    "set_space_quota",
    "storage_overview",
    "StorageRow",
    "StorageOverview",
    "set_status",
    "reset_password",
    "top_files",
    "recent_login_rows",
]
