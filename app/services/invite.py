"""邀请链接服务：生成 / 校验 / 接受邀请，把登录用户变成空间成员。

设计要点：
- **与 `share_link` 严格分工**：本模块只管"身份"（成为成员），不管"内容访问"；
- 过期一律用 `app_time()` 判定（演示时钟），命中时**懒回写** `status='expired'`，
  与 `services/share.py` 同一套路；
- 接受邀请**幂等**：已是成员直接返回，不报错、不改角色；
- 角色上限由 `permission.can_grant_role()` 把关：不能邀出比自己高的角色，owner 不可邀。
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time, smart_time
from app.errors import AppError, NotFoundError
from app.models.space import (
    INVITE_ACTIVE,
    INVITE_DISABLED,
    INVITE_EXPIRED,
    ROLE_EDITOR,
    ROLE_LABELS,
    Space,
    SpaceInvite,
)
from app.models.user import User
from app.services import permission as permsvc

# 邀请码字符集：去掉易混的 0/O/1/l/I，长度 10 位（约 8^10 ≈ 1e9，演示足够）
_CODE_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
_CODE_LENGTH = 10

# 状态 → 面向用户的文案
STATE_TEXT = {
    "active": "生效中",
    INVITE_EXPIRED: "已过期",
    INVITE_DISABLED: "已停用",
    "exhausted": "次数已用尽",
}

#: 「未传参」哨兵：区分「不传」与「显式传 `None`」。
#: `update()` 的每个可选字段都有自己的省略语义，直接用 `None` 当默认值会把
#: 「改成不限期」和「别动这个字段」混为一谈。
_UNSET: Any = object()


def new_invite_code() -> str:
    """生成 10 位邀请码（用作 `/join/<code>`）。"""
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def url_of(code: str) -> str:
    """站内邀请路径（相对路径，前端自己补 origin）。"""
    return f"/join/{code}"


def state_of(invite: SpaceInvite) -> str:
    """计算当前状态：disabled > expired > exhausted > active。

    不直接读 `invite.status`，因为"过期"和"用尽"是时间/次数派生的，
    落库的 status 只是为了列表筛选与懒回写。
    """
    if invite.status == INVITE_DISABLED:
        return INVITE_DISABLED
    if invite.status == INVITE_EXPIRED:
        return INVITE_EXPIRED
    if invite.expires_at is not None and invite.expires_at <= app_time():
        return INVITE_EXPIRED
    if invite.is_exhausted:
        return "exhausted"
    return INVITE_ACTIVE


def expiry_text(invite: SpaceInvite) -> str:
    """有效期文案：`7 天后失效` / `永久有效` / `已过期`。"""
    state = state_of(invite)
    if state == INVITE_EXPIRED:
        return "已过期"
    if invite.expires_at is None:
        return "永久有效"
    left = invite.expires_at - app_time()
    days = max(0, left.days)
    if days >= 1:
        return f"{days} 天后失效"
    hours = max(0, int(left.total_seconds() // 3600))
    return f"{hours} 小时后失效"


def uses_text(invite: SpaceInvite) -> str:
    """使用次数文案：`已用 2 / 10 次` 或 `已用 2 次 · 不限次数`。"""
    if invite.max_uses is None:
        return f"已用 {invite.used_count} 次 · 不限次数"
    return f"已用 {invite.used_count} / {invite.max_uses} 次"


async def _unique_code(db: AsyncSession) -> str:
    """生成不冲突的邀请码。"""
    for _ in range(8):
        code = new_invite_code()
        if await get_by_code(db, code) is None:
            return code
    raise AppError("INTERNAL_ERROR", "邀请码生成失败，请重试", 500)


async def get_by_code(db: AsyncSession, code: str) -> SpaceInvite | None:
    """按邀请码取记录。"""
    if not code:
        return None
    result = await db.execute(select(SpaceInvite).where(SpaceInvite.code == code))
    return result.scalar_one_or_none()


async def ensure(db: AsyncSession, invite_id: int) -> SpaceInvite:
    """按主键取记录，不存在抛 404。"""
    invite = await db.get(SpaceInvite, invite_id)
    if invite is None:
        raise NotFoundError("邀请链接不存在")
    return invite


async def create(
    db: AsyncSession,
    *,
    space_id: int,
    created_by: int,
    role: str = ROLE_EDITOR,
    expires_in_days: int = 0,
    max_uses: int | None = None,
    commit: bool = True,
) -> SpaceInvite:
    """创建邀请链接（`expires_in_days=0` 表示永久）。"""
    if role not in permsvc.INVITABLE_ROLES:
        raise AppError("VALIDATION_ERROR", "邀请角色只能是只读 / 编辑 / 管理员", 422)
    days = int(expires_in_days or 0)
    if days < 0 or days > 365:
        raise AppError("VALIDATION_ERROR", "有效期需在 0–365 天之间", 422)
    if max_uses is not None:
        max_uses = int(max_uses)
        if max_uses < 1 or max_uses > 999:
            raise AppError("VALIDATION_ERROR", "使用次数需在 1–999 之间", 422)

    invite = SpaceInvite(
        code=await _unique_code(db),
        space_id=space_id,
        role=role,
        created_by=created_by,
        expires_at=(app_time() + timedelta(days=days) if days else None),
        max_uses=max_uses,
        used_count=0,
        status=INVITE_ACTIVE,
        last_used_at=None,
        created_at=app_time(),
    )
    db.add(invite)
    await db.flush()
    if commit:
        await db.commit()
    return invite


async def list_for_space(db: AsyncSession, space_id: int) -> list[SpaceInvite]:
    """该空间的邀请链接（新的在前）。"""
    result = await db.execute(
        select(SpaceInvite)
        .where(SpaceInvite.space_id == space_id)
        .order_by(SpaceInvite.id.desc())
    )
    return list(result.scalars().all())


async def set_status(
    db: AsyncSession, invite: SpaceInvite, status: str, commit: bool = True
) -> SpaceInvite:
    """启用 / 停用（只接受 active / disabled）。"""
    if status not in (INVITE_ACTIVE, INVITE_DISABLED):
        raise AppError("VALIDATION_ERROR", "状态取值不合法", 422)
    invite.status = status
    await db.flush()
    if commit:
        await db.commit()
    return invite


async def update(
    db: AsyncSession,
    invite: SpaceInvite,
    *,
    role: Any = _UNSET,
    expires_in_days: Any = _UNSET,
    max_uses: Any = _UNSET,
    commit: bool = True,
) -> SpaceInvite:
    """按「省略即不改」语义更新邀请设置。

    Args:
        db: 会话。
        invite: 目标邀请。
        role: 新角色（`_UNSET` = 不改）；必须在 `permsvc.INVITABLE_ROLES` 内。
        expires_in_days: **天**；`_UNSET` = 保持原 `expires_at` 不动（已过期的
            不会因为改了别的字段就自动续期），`0` = 改为永久有效，1–365 = 从
            当前演示时钟起重算。
        max_uses: 新次数上限（`_UNSET` = 不改）；`None` = 不限次数，1–999 = 上限，
            且不得小于已使用次数。
        commit: 是否提交。

    Returns:
        更新后的邀请（`disabled` 的邀请改完设置后仍是 `disabled`，不自动启用）。

    Raises:
        AppError: 任一取值非法、或新次数上限小于已使用次数（422）。
    """
    if role is not _UNSET:
        if role not in permsvc.INVITABLE_ROLES:
            raise AppError("VALIDATION_ERROR", "邀请角色只能是只读 / 编辑 / 管理员", 422)
        invite.role = str(role)

    if expires_in_days is not _UNSET:
        try:
            days = int(expires_in_days or 0)
        except (TypeError, ValueError) as error:
            raise AppError("VALIDATION_ERROR", "有效期需在 0–365 天之间", 422) from error
        if days < 0 or days > 365:
            raise AppError("VALIDATION_ERROR", "有效期需在 0–365 天之间", 422)
        invite.expires_at = app_time() + timedelta(days=days) if days else None

    if max_uses is not _UNSET:
        if max_uses is None:
            invite.max_uses = None
        else:
            try:
                uses = int(max_uses)
            except (TypeError, ValueError) as error:
                raise AppError("VALIDATION_ERROR", "使用次数需在 1–999 之间", 422) from error
            if uses < 1 or uses > 999:
                raise AppError("VALIDATION_ERROR", "使用次数需在 1–999 之间", 422)
            used = int(invite.used_count or 0)
            if uses < used:
                raise AppError(
                    "VALIDATION_ERROR", f"使用次数不能小于已使用次数 {used}", 422
                )
            invite.max_uses = uses

    await db.flush()
    if commit:
        await db.commit()
    return invite


async def detail(db: AsyncSession, invite: SpaceInvite) -> tuple[Space, User | None, str]:
    """邀请落地页需要的三元组：`(空间, 邀请人, 当前状态)`。"""
    space = await db.get(Space, invite.space_id)
    if space is None:
        raise NotFoundError("该邀请对应的空间已不存在")
    creator = await db.get(User, invite.created_by) if invite.created_by else None
    return space, creator, state_of(invite)


# 状态 → 拒绝时的中文原因（接受邀请前逐条校验）
REJECT_MESSAGES = {
    INVITE_EXPIRED: "邀请链接已过期，请联系空间所有者重新获取",
    INVITE_DISABLED: "邀请链接已停用",
    "exhausted": "邀请链接已达使用上限",
}


async def accept(
    db: AsyncSession, invite: SpaceInvite, user: User, *, commit: bool = True
) -> tuple[int, bool, str]:
    """接受邀请，返回 `(space_id, 是否本次新增成员, 角色)`。

    顺序很重要：**先判「已是成员」，再判链接状态**。
    否则成员点开一个已用尽的链接会看到"已达使用上限"，而他其实早就在里面了。
    """
    space = await db.get(Space, invite.space_id)
    if space is None:
        raise NotFoundError("该邀请对应的空间已不存在")
    if space.status != "active":
        raise AppError("VALIDATION_ERROR", "该空间已归档，无法加入", 422)

    existing = await permsvc.space_member(db, invite.space_id, user.id)
    if existing is not None:
        return invite.space_id, False, existing.role

    state = state_of(invite)
    if state != INVITE_ACTIVE:
        raise AppError("VALIDATION_ERROR", REJECT_MESSAGES.get(state, "邀请链接不可用"), 422)

    member, created = await permsvc.add_member(
        db,
        space_id=invite.space_id,
        user_id=user.id,
        role=invite.role,
        invited_by=invite.created_by,
        commit=False,
    )

    invite.used_count = int(invite.used_count or 0) + 1
    invite.last_used_at = app_time()
    # 用尽后**不回写** status：`state_of()` 会派生出 "exhausted"，
    # 回写成 disabled 会让拒绝文案变成"已停用"，把"用完了"和"被人关了"混为一谈。
    await db.flush()
    if commit:
        await db.commit()
    return invite.space_id, True, member.role


def payload(invite: SpaceInvite) -> dict:
    """邀请卡（管理端列表与详情页共用）。"""
    state = state_of(invite)
    return {
        "id": invite.id,
        "code": invite.code,
        "url": url_of(invite.code),
        "role": invite.role,
        "role_label": ROLE_LABELS.get(invite.role, invite.role),
        "status": state,
        "status_text": STATE_TEXT.get(state, state),
        "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
        "expiry_text": expiry_text(invite),
        "uses_text": uses_text(invite),
        "max_uses": invite.max_uses,
        "used_count": int(invite.used_count or 0),
        "created_text": smart_time(invite.created_at),
        "last_used_text": smart_time(invite.last_used_at) if invite.last_used_at else "—",
    }


__all__ = [
    "new_invite_code",
    "url_of",
    "state_of",
    "expiry_text",
    "uses_text",
    "get_by_code",
    "ensure",
    "create",
    "list_for_space",
    "set_status",
    "update",
    "detail",
    "accept",
    "payload",
    "STATE_TEXT",
    "REJECT_MESSAGES",
]
