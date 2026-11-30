"""权限服务：角色 → 动作位掩码、空间 ACL 收窄、节点/空间动作校验。

默认拒绝（架构 §5.1）：
- 个人节点：非本人访问一律返回 **404**（不泄露存在性）；
- 空间节点：必须存在 `space_member` 行，否则 404；有行则取角色掩码，
  再叠加 `permission` 表的**收窄**（user 优先于 role，只能减小不能放大）；
- 所需动作不在掩码内 → 403。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ForbiddenError, NotFoundError
from app.models.admin import ADMIN_AUDITOR, ADMIN_GROUP, ADMIN_SUPER, AdminUser
from app.models.file import OWNER_SPACE, OWNER_USER, FileNode, QuotaUsage
from app.models.space import (
    ALL_ACTIONS,
    ROLE_OWNER,
    ROLE_ADMIN,
    ROLE_EDITOR,
    ROLE_VIEWER,
    DELETE,
    DOWNLOAD,
    EDIT,
    MANAGE_MEMBERS,
    MANAGE_SPACE,
    RESHARE,
    ROLE_LABELS,
    ROLE_MASK,
    SUBJECT_USER,
    UPLOAD,
    VIEW,
    Permission,
    Space,
    SpaceMember,
)
from app.models.user import User

ACTION_NAMES: dict[int, str] = {
    VIEW: "查看",
    DOWNLOAD: "下载",
    UPLOAD: "上传",
    EDIT: "编辑",
    DELETE: "删除",
    MANAGE_MEMBERS: "管理成员",
    MANAGE_SPACE: "管理空间",
    RESHARE: "创建分享链接",
}

NO_ACCESS = 0

# 后台能力矩阵（架构 §5.2）
ADMIN_CAPS: dict[str, set[str]] = {
    ADMIN_SUPER: {
        "admin:view",
        "users:view",
        "users:write",
        "review:view",
        "review:decide",
        "audit:view",
        "audit:export",
        "audit:verify",
        "settings:view",
    },
    ADMIN_GROUP: {
        "admin:view",
        "users:view",
        "users:write",
        "review:view",
        "review:decide",
        "audit:view",
        "audit:verify",
    },
    ADMIN_AUDITOR: {
        "admin:view",
        "users:view",
        "review:view",
        "audit:view",
        "audit:verify",
    },
}

ADMIN_ROLE_LABELS = {
    ADMIN_SUPER: "超级管理员",
    ADMIN_GROUP: "组管理员",
    ADMIN_AUDITOR: "只读审计员",
}


@dataclass(slots=True)
class MemberInfo:
    """当前用户在某空间中的成员信息。"""

    role: str
    mask: int
    is_shadow: bool = False

    @property
    def role_label(self) -> str:
        """角色中文名。"""
        return ROLE_LABELS.get(self.role, self.role)


def can(mask: int, action: int) -> bool:
    """掩码是否包含指定动作。"""
    return bool(mask & action)


async def space_member(
    db: AsyncSession, space_id: int, user_id: int | None
) -> MemberInfo | None:
    """取成员角色与掩码；非成员返回 None。"""
    if not user_id:
        return None
    result = await db.execute(
        select(SpaceMember).where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == user_id
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None
    return MemberInfo(
        role=row.role,
        mask=ROLE_MASK.get(row.role, NO_ACCESS),
        is_shadow=bool(row.is_shadow),
    )


async def space_role(db: AsyncSession, space_id: int, user_id: int | None) -> str:
    """角色名（非成员返回空串）。"""
    info = await space_member(db, space_id, user_id)
    return info.role if info else ""


async def acl_narrow(
    db: AsyncSession, space_id: int, node_id: int | None, role: str, user_id: int
) -> int:
    """叠加 ACL 收窄：user 级优先，其次 role 级；只做与运算。"""
    result = await db.execute(
        select(Permission).where(
            Permission.space_id == space_id,
            (Permission.node_id == node_id) | (Permission.node_id.is_(None)),
        )
    )
    mask = ROLE_MASK.get(role, NO_ACCESS)
    user_mask: int | None = None
    role_mask: int | None = None
    for row in result.scalars().all():
        # 节点级优先于空间级：node 命中时直接覆盖同一 subject 的空间级规则
        if row.subject_type == SUBJECT_USER and row.subject_key == str(user_id):
            user_mask = row.actions if user_mask is None else user_mask & row.actions
        elif row.subject_type == "role" and row.subject_key == role:
            role_mask = row.actions if role_mask is None else role_mask & row.actions
    if user_mask is not None:
        mask &= user_mask
    elif role_mask is not None:
        mask &= role_mask
    return mask


async def effective_mask(db: AsyncSession, node: FileNode, user: User | None) -> int:
    """节点有效掩码；0 表示无访问权（调用方应返回 404）。"""
    if node.owner_type == OWNER_USER:
        if user is None or node.owner_id != user.id:
            return NO_ACCESS
        return ALL_ACTIONS
    if node.owner_type == OWNER_SPACE:
        if user is None:
            return NO_ACCESS
        info = await space_member(db, node.owner_id, user.id)
        if info is None:
            return NO_ACCESS
        return await acl_narrow(db, node.owner_id, node.id, info.role, user.id)
    return NO_ACCESS


async def require_node(
    db: AsyncSession, node_id: int, user: User | None, action: int
) -> FileNode:
    """校验节点动作；无权限按 404/403 抛出。"""
    node = await db.get(FileNode, node_id)
    if node is None:
        raise NotFoundError()
    mask = await effective_mask(db, node, user)
    if mask == NO_ACCESS:
        raise NotFoundError()
    if not can(mask, action):
        raise ForbiddenError(f"没有{ACTION_NAMES.get(action, '该操作')}权限")
    return node


async def require_readable_node(
    db: AsyncSession, node_id: int, user: User | None
) -> FileNode:
    """只读访问（VIEW）。"""
    return await require_node(db, node_id, user, VIEW)


async def require_space(
    db: AsyncSession, space_id: int, user: User | None, action: int
) -> Space:
    """校验空间级动作（无成员关系 → 404，掩码不含动作 → 403）。"""
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")
    if user is None:
        raise NotFoundError("空间不存在")
    info = await space_member(db, space_id, user.id)
    if info is None:
        raise NotFoundError("空间不存在")
    mask = await acl_narrow(db, space_id, None, info.role, user.id)
    if not can(mask, action):
        raise ForbiddenError(f"没有{ACTION_NAMES.get(action, '该操作')}权限")
    return space


async def space_mask(db: AsyncSession, space_id: int, user: User | None) -> int:
    """空间级有效掩码（用于外壳按钮置灰）。"""
    if user is None:
        return NO_ACCESS
    info = await space_member(db, space_id, user.id)
    if info is None:
        return NO_ACCESS
    return await acl_narrow(db, space_id, None, info.role, user.id)


def admin_caps(admin: AdminUser | None) -> set[str]:
    """后台身份 → 能力集合。"""
    if admin is None:
        return set()
    return set(ADMIN_CAPS.get(admin.role, set()))


def assert_admin(admin: AdminUser | None, cap: str) -> None:
    """后台能力校验；不足抛 403。"""
    if admin is None or cap not in admin_caps(admin):
        raise ForbiddenError("只读角色不可执行审核操作")


def can_write(caps: set[str]) -> bool:
    """是否具备任一写能力（模板按钮渲染用）。"""
    return bool(caps & {"users:write", "review:decide", "settings:view"})


__all__ = [
    "ACTION_NAMES",
    "NO_ACCESS",
    "ADMIN_CAPS",
    "ADMIN_ROLE_LABELS",
    "MemberInfo",
    "can",
    "space_member",
    "space_role",
    "acl_narrow",
    "effective_mask",
    "require_node",
    "require_readable_node",
    "require_space",
    "space_mask",
    "admin_caps",
    "assert_admin",
    "can_write",
    "add_member",
    "can_grant_role",
    "ROLE_RANK",
    "INVITABLE_ROLES",
    "VIEW",
    "DOWNLOAD",
    "UPLOAD",
    "EDIT",
    "DELETE",
    "MANAGE_MEMBERS",
    "MANAGE_SPACE",
    "RESHARE",
]


# ---------------------------------------------------------------------------
# B07：成员列表与角色变更（D4 成员表 / 头像组）
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class MemberRow:
    """成员表一行（含用户信息与是否可改）。"""

    member: SpaceMember
    user: User
    role_label: str
    joined_text: str
    can_change: bool
    is_owner: bool


async def list_members(
    db: AsyncSession, space_id: int, *, include_shadow: bool = False
) -> list[MemberRow]:
    """空间成员（默认只列非影子成员，即成员表里的 4 行）。"""
    from app.db.base import smart_time

    stmt = (
        select(SpaceMember, User)
        .join(User, User.id == SpaceMember.user_id)
        .where(SpaceMember.space_id == space_id)
        .order_by(
            # owner 永远在最前，其余按加入时间
            (SpaceMember.role == ROLE_OWNER).desc(),
            SpaceMember.joined_at.asc(),
        )
    )
    if not include_shadow:
        stmt = stmt.where(SpaceMember.is_shadow.is_(False))

    rows: list[MemberRow] = []
    for member, user in (await db.execute(stmt)).all():
        rows.append(
            MemberRow(
                member=member,
                user=user,
                role_label=ROLE_LABELS.get(member.role, member.role),
                joined_text=smart_time(member.joined_at),
                can_change=member.role != ROLE_OWNER,
                is_owner=member.role == ROLE_OWNER,
            )
        )
    return rows


async def avatars(
    db: AsyncSession, space_id: int, limit: int = 5
) -> tuple[list[tuple[str, str]], int]:
    """头像组：返回 ([(显示名, 颜色)] 最多 limit 个, 剩余人数)。"""
    stmt = (
        select(User.display_name, User.avatar_color)
        .join(SpaceMember, SpaceMember.user_id == User.id)
        .where(SpaceMember.space_id == space_id)
        .order_by((SpaceMember.role == ROLE_OWNER).desc(), SpaceMember.joined_at.asc())
    )
    rows = [(str(name), str(color)) for name, color in (await db.execute(stmt)).all()]
    return rows[:limit], max(0, len(rows) - limit)


async def change_role(
    db: AsyncSession,
    *,
    space_id: int,
    target_user_id: int,
    role: str,
    commit: bool = True,
) -> SpaceMember:
    """变更成员角色；禁止把最后一个 Owner 降级。"""
    from app.errors import ValidationError

    if role not in ROLE_MASK:
        raise ValidationError("角色取值不合法")
    result = await db.execute(
        select(SpaceMember).where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == target_user_id
        )
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFoundError("成员不存在")
    if member.role == ROLE_OWNER and role != ROLE_OWNER:
        raise ForbiddenError("空间所有者不可降级，请先转让所有权")
    member.role = role
    await db.flush()
    if commit:
        await db.commit()
    return member


async def remove_member(
    db: AsyncSession, *, space_id: int, target_user_id: int, commit: bool = True
) -> int:
    """移除成员（所有者不可移除），返回剩余成员数。"""
    result = await db.execute(
        select(SpaceMember).where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == target_user_id
        )
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFoundError("成员不存在")
    if member.role == ROLE_OWNER:
        raise ForbiddenError("不能移除空间所有者")
    await db.delete(member)
    await db.flush()
    remaining = await db.execute(
        select(SpaceMember).where(SpaceMember.space_id == space_id)
    )
    count = len(list(remaining.scalars().all()))
    space = await db.get(Space, space_id)
    if space is not None:
        space.member_count = count
    await db.flush()
    if commit:
        await db.commit()
    return count


# ---------------------------------------------------------------------------
# B07b：邀请加入（角色高低 + 幂等加成员）
# ---------------------------------------------------------------------------

# 角色高低：邀请链接的目标角色不能高于创建链接的人，防止 editor 邀出 admin。
ROLE_RANK: dict[str, int] = {
    ROLE_VIEWER: 1,
    ROLE_EDITOR: 2,
    ROLE_ADMIN: 3,
    ROLE_OWNER: 4,
}

# 邀请可以授予的角色（owner 只能通过"转让所有权"获得，不开放邀请）
INVITABLE_ROLES = (ROLE_VIEWER, ROLE_EDITOR, ROLE_ADMIN)


def can_grant_role(actor_role: str, target_role: str) -> bool:
    """邀请人能否授予目标角色：必须可邀请、且不高于自己的角色。"""
    if target_role not in INVITABLE_ROLES:
        return False
    return ROLE_RANK.get(target_role, 99) <= ROLE_RANK.get(actor_role, 0)


async def add_member(
    db: AsyncSession,
    *,
    space_id: int,
    user_id: int,
    role: str,
    invited_by: int | None = None,
    commit: bool = True,
) -> tuple[SpaceMember, bool]:
    """把用户加入空间，返回 `(成员行, 是否本次新增)`。

    幂等：已经是成员就原样返回、**不降级也不升级**已有角色，
    这样"点两次邀请链接"不会把 admin 变成 viewer。
    """
    from app.db.base import app_time

    result = await db.execute(
        select(SpaceMember).where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == user_id
        )
    )
    member = result.scalar_one_or_none()
    if member is not None:
        return member, False

    member = SpaceMember(
        space_id=space_id,
        user_id=user_id,
        role=role if role in INVITABLE_ROLES else ROLE_VIEWER,
        is_shadow=False,
        invited_by=invited_by,
        joined_at=app_time(),
    )
    db.add(member)
    await db.flush()

    rows = await db.execute(
        select(SpaceMember).where(SpaceMember.space_id == space_id)
    )
    count = len(list(rows.scalars().all()))
    space = await db.get(Space, space_id)
    if space is not None:
        space.member_count = count
    await db.flush()
    if commit:
        await db.commit()
    return member, True


async def create_space(
    db: AsyncSession,
    *,
    owner_id: int,
    name: str,
    description: str = "",
    quota_gb: int = 10,
    commit: bool = True,
) -> Space:
    """新建共享空间：创建者自动成为 Owner，成员数 1。"""
    from app.db.base import app_time
    from app.errors import ValidationError

    clean = (name or "").strip()
    if not clean:
        raise ValidationError("请填写空间名称")
    space = Space(
        name=clean[:64],
        description=(description or "").strip()[:500],
        owner_id=owner_id,
        quota_bytes=int(quota_gb) * 1024**3,
        used_bytes=0,
        member_count=1,
        status="active",
        created_at=app_time(),
    )
    db.add(space)
    await db.flush()
    db.add(
        SpaceMember(
            space_id=space.id,
            user_id=owner_id,
            role=ROLE_OWNER,
            is_shadow=False,
            invited_by=owner_id,
            joined_at=app_time(),
        )
    )
    # 配额账本必须同步建行，否则新空间的用量水位读不到容量，
    # `quota.ensure_capacity()` 的上限判定会失效（种子数据是每个空间都建了行的）。
    db.add(
        QuotaUsage(
            owner_type=OWNER_SPACE,
            owner_id=space.id,
            used_bytes=0,
            trash_bytes=0,
            file_count=0,
            folder_count=0,
            capacity_bytes=space.quota_bytes,
            reconciled_at=app_time(),
        )
    )
    await db.flush()
    if commit:
        await db.commit()
    return space
