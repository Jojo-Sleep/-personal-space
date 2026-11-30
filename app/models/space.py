"""空间域模型：Space / SpaceMember / Permission（ACL 只做收窄）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin

# ---- 角色与空间状态 ----
ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_EDITOR = "editor"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_OWNER, ROLE_ADMIN, ROLE_EDITOR, ROLE_VIEWER)
ROLE_LABELS = {
    ROLE_OWNER: "所有者",
    ROLE_ADMIN: "管理员",
    ROLE_EDITOR: "编辑",
    ROLE_VIEWER: "只读",
}

SPACE_STATUS_ACTIVE = "active"
SPACE_STATUS_ARCHIVED = "archived"

# ---- 动作位掩码（见架构 §5.1） ----
VIEW = 1
DOWNLOAD = 2
UPLOAD = 4
EDIT = 8
DELETE = 16
MANAGE_MEMBERS = 32
MANAGE_SPACE = 64
RESHARE = 128
ALL_ACTIONS = 255
ROLE_MASK = {
    ROLE_OWNER: 255,
    ROLE_ADMIN: 191,
    ROLE_EDITOR: 159,
    ROLE_VIEWER: 3,
}

SUBJECT_ROLE = "role"
SUBJECT_USER = "user"

# ---- 邀请链接状态 ----
INVITE_ACTIVE = "active"
INVITE_DISABLED = "disabled"
INVITE_EXPIRED = "expired"
INVITE_STATUSES = (INVITE_ACTIVE, INVITE_DISABLED, INVITE_EXPIRED)


class Space(Base, CreatedMixin):
    """共享空间。"""

    __tablename__ = "space"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True, default="")
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"), nullable=False
    )
    quota_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    used_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    member_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SPACE_STATUS_ACTIVE
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Space {self.id} {self.name!r}>"


class SpaceMember(Base):
    """空间成员与角色；影子成员（is_shadow）用于撑起"7 名成员"中不可点击的 3 人。"""

    __tablename__ = "space_member"
    __table_args__ = (
        UniqueConstraint("space_id", "user_id", name="uq_space_member"),
        Index("ix_space_member_space_role", "space_id", "role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    space_id: Mapped[int] = mapped_column(
        ForeignKey("space.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    is_shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invited_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    @property
    def role_label(self) -> str:
        """角色中文名。"""
        return ROLE_LABELS.get(self.role, self.role)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SpaceMember space={self.space_id} user={self.user_id} {self.role}>"


class Permission(Base):
    """空间级/节点级 ACL，只能收窄角色掩码，不能授予。"""

    __tablename__ = "permission"
    __table_args__ = (Index("ix_permission_space", "space_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    space_id: Mapped[int] = mapped_column(
        ForeignKey("space.id", ondelete="CASCADE"), nullable=False
    )
    node_id: Mapped[int | None] = mapped_column(
        ForeignKey("file_node.id", ondelete="CASCADE"), nullable=True
    )
    subject_type: Mapped[str] = mapped_column(String(8), nullable=False)
    subject_key: Mapped[str] = mapped_column(String(32), nullable=False)
    actions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class SpaceInvite(Base, CreatedMixin):
    """空间邀请链接：登录用户凭 `code` 加入空间，成为指定角色的成员。

    与 `share_link` 的分工（别混用）：
    - `share_link` → 让**匿名访客**访问**内容**（预览 / 下载 / 投递），一次性、无身份；
    - `space_invite` → 让**登录用户**获得**成员身份**，长期有效、带角色与使用次数。
    """

    __tablename__ = "space_invite"
    __table_args__ = (Index("ix_space_invite_space", "space_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    space_id: Mapped[int] = mapped_column(
        ForeignKey("space.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default=ROLE_EDITOR)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default=INVITE_ACTIVE
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def role_label(self) -> str:
        """角色中文名。"""
        return ROLE_LABELS.get(self.role, self.role)

    @property
    def remaining_uses(self) -> int | None:
        """剩余可用次数；`None` 表示不限。"""
        if self.max_uses is None:
            return None
        return max(0, int(self.max_uses) - int(self.used_count or 0))

    @property
    def is_exhausted(self) -> bool:
        """次数是否已用尽。"""
        left = self.remaining_uses
        return left is not None and left <= 0

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SpaceInvite {self.code} space={self.space_id} {self.role}>"


__all__ = [
    "Space",
    "SpaceMember",
    "Permission",
    "SpaceInvite",
    "INVITE_ACTIVE",
    "INVITE_DISABLED",
    "INVITE_EXPIRED",
    "INVITE_STATUSES",
    "ROLE_OWNER",
    "ROLE_ADMIN",
    "ROLE_EDITOR",
    "ROLE_VIEWER",
    "ROLES",
    "ROLE_LABELS",
    "ROLE_MASK",
    "SPACE_STATUS_ACTIVE",
    "SPACE_STATUS_ARCHIVED",
    "SUBJECT_ROLE",
    "SUBJECT_USER",
    "VIEW",
    "DOWNLOAD",
    "UPLOAD",
    "EDIT",
    "DELETE",
    "MANAGE_MEMBERS",
    "MANAGE_SPACE",
    "RESHARE",
    "ALL_ACTIONS",
]
