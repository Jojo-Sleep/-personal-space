"""空间生命周期：成员退出、所有权转让、解散空间。

三条路径对应三种身份（PRD「空间成员 · Owner / 成员」两行）：

- **普通成员** → `leave_space`：只删自己那行 `space_member`，他上传的文件留在空间里
  （文件归属是 `owner_type='space'`，不是人）；
- **所有者** → `transfer_owner`：把 `owner` 交给另一名成员，**自己同时退出**
  （产品口径是"转让持有权然后自己退出"，不是"转让但留着当管理员"）；
- **所有者** → `dissolve_space`：连空间带文件整体删除，配额账本一并清掉。

所有者**不能**直接 `leave_space`：`space.owner_id` 是非空外键，无主空间会让之后
所有人（包括原所有者）统统 404。所以这里显式 409，把选择权交回给他：
要么转让，要么解散。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.file import OWNER_SPACE, FileNode, QuotaUsage
from app.models.share import ShareLink
from app.models.space import (
    ROLE_OWNER,
    Permission,
    Space,
    SpaceInvite,
    SpaceMember,
)
from app.models.user import User
from app.services import storage as storagesvc


@dataclass(slots=True)
class LeaveResult:
    """成员退出结果。"""

    space_id: int
    space_name: str
    member_count: int


@dataclass(slots=True)
class TransferResult:
    """所有权转让结果（原所有者已退出）。"""

    space_id: int
    space_name: str
    owner_id: int
    owner_name: str
    member_count: int


@dataclass(slots=True)
class DissolveResult:
    """解散空间结果。"""

    space_id: int
    space_name: str
    files: int
    folders: int
    freed_bytes: int
    member_count: int


async def _space_or_404(db: AsyncSession, space_id: int) -> Space:
    """取空间；不存在按 404（与接口层口径一致）。"""
    space = await db.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")
    return space


async def _member_of(
    db: AsyncSession, space_id: int, user_id: int
) -> SpaceMember | None:
    """取成员行；非成员返回 None。"""
    result = await db.execute(
        select(SpaceMember).where(
            SpaceMember.space_id == space_id, SpaceMember.user_id == user_id
        )
    )
    return result.scalar_one_or_none()


async def _sync_member_count(db: AsyncSession, space: Space) -> int:
    """按真实成员行回写 `space.member_count`（含影子成员，与移除成员口径一致）。"""
    total = await db.execute(
        select(func.count())
        .select_from(SpaceMember)
        .where(SpaceMember.space_id == space.id)
    )
    count = int(total.scalar_one() or 0)
    space.member_count = count
    await db.flush()
    return count


async def leave_space(
    db: AsyncSession, *, space_id: int, user_id: int, commit: bool = True
) -> LeaveResult:
    """普通成员退出空间。

    所有者调用会得到 409：他必须先决定"转让"还是"解散"，不能留下无主空间。
    """
    space = await _space_or_404(db, space_id)
    member = await _member_of(db, space_id, user_id)
    if member is None:
        raise NotFoundError("你不是这个空间的成员")
    if member.role == ROLE_OWNER:
        raise ConflictError("你是空间所有者：请先转让所有权，或直接解散空间")

    name = space.name
    await db.delete(member)
    await db.flush()
    remaining = await _sync_member_count(db, space)
    if commit:
        await db.commit()
    return LeaveResult(space_id=space_id, space_name=name, member_count=remaining)


async def transfer_owner(
    db: AsyncSession,
    *,
    space_id: int,
    from_user_id: int,
    to_user_id: int,
    commit: bool = True,
) -> TransferResult:
    """把所有权转给另一名成员，原所有者随即退出空间。

    目标必须是**真实成员**（影子成员是演示占位，账号无法登录，转给他等于把空间
    锁死）。转让与退出在同一个事务里完成：要么新所有者就位且老的走了，要么都不动。
    """
    space = await _space_or_404(db, space_id)
    if int(space.owner_id) != int(from_user_id):
        raise ForbiddenError("只有空间所有者可以转让所有权")
    if int(to_user_id) == int(from_user_id):
        raise ValidationError("不能把所有权转让给自己")

    target = await _member_of(db, space_id, to_user_id)
    if target is None:
        raise ValidationError("对方还不是这个空间的成员，请先邀请他加入")
    if target.is_shadow:
        raise ValidationError("演示占位成员无法接管空间，请选择真实成员")

    new_owner = await db.get(User, to_user_id)
    if new_owner is None:
        raise ValidationError("目标用户不存在")

    old_member = await _member_of(db, space_id, from_user_id)
    name = space.name
    owner_name = new_owner.display_name

    target.role = ROLE_OWNER
    space.owner_id = int(to_user_id)
    if old_member is not None:
        await db.delete(old_member)
    await db.flush()
    remaining = await _sync_member_count(db, space)
    if commit:
        await db.commit()
    return TransferResult(
        space_id=space_id,
        space_name=name,
        owner_id=int(to_user_id),
        owner_name=owner_name,
        member_count=remaining,
    )


async def dissolve_space(
    db: AsyncSession, *, space_id: int, user_id: int, commit: bool = True
) -> DissolveResult:
    """解散空间：删文件（含回收站）、链接、邀请、成员、配额账本与空间行本身。

    顺序上先清子表再删 `space`：`permission` / `space_invite` / `share_link` /
    `space_member` 都带 `ondelete=CASCADE`，显式删一遍是不依赖 PRAGMA 的双保险。

    磁盘对象按 `storage_key` + `thumb_key` 逐个删（不存在时静默）——演示库里
    很多是占位元数据，`store.delete()` 遇到不存在的键什么也不做。
    """
    space = await _space_or_404(db, space_id)
    if int(space.owner_id) != int(user_id):
        raise ForbiddenError("只有空间所有者可以解散空间")

    rows = await db.execute(
        select(FileNode).where(
            FileNode.owner_type == OWNER_SPACE, FileNode.owner_id == space_id
        )
    )
    nodes = list(rows.scalars().all())
    files = sum(1 for node in nodes if not node.is_dir)
    folders = len(nodes) - files
    freed = sum(int(node.size or 0) for node in nodes if not node.is_dir)

    store = storagesvc.get_storage()
    for node in nodes:
        for key in (node.storage_key, node.thumb_key):
            if key:
                store.delete(key)

    name = space.name
    member_count = int(space.member_count or 0)

    await _bulk_delete(db, ShareLink, ShareLink.space_id == space_id)
    await _bulk_delete(db, Permission, Permission.space_id == space_id)
    await _bulk_delete(db, SpaceInvite, SpaceInvite.space_id == space_id)
    await _bulk_delete(db, SpaceMember, SpaceMember.space_id == space_id)
    await _bulk_delete(
        db,
        QuotaUsage,
        (QuotaUsage.owner_type == OWNER_SPACE) & (QuotaUsage.owner_id == space_id),
    )
    await _bulk_delete(
        db,
        FileNode,
        (FileNode.owner_type == OWNER_SPACE) & (FileNode.owner_id == space_id),
    )
    await db.delete(space)
    await db.flush()
    if commit:
        await db.commit()
    return DissolveResult(
        space_id=space_id,
        space_name=name,
        files=files,
        folders=folders,
        freed_bytes=freed,
        member_count=member_count,
    )


async def _bulk_delete(db: AsyncSession, model: type, condition: Any) -> None:
    """按条件批量删除。

    `synchronize_session=False`：被删的行有些已经在会话里（比如上面取出来的
    `FileNode`），让 SQLAlchemy 逐条去同步反而会和数据库的 CASCADE 打架。
    """
    await db.execute(
        delete(model).where(condition).execution_options(synchronize_session=False)
    )


__all__ = [
    "LeaveResult",
    "TransferResult",
    "DissolveResult",
    "leave_space",
    "transfer_owner",
    "dissolve_space",
]
