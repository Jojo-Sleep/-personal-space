"""账号域模型：User / UserSession / LoginLog。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin, TimestampMixin, app_time

# ---- 枚举常量（应用层强制，不建 CHECK） ----
USER_STATUS_ACTIVE = "active"
USER_STATUS_DISABLED = "disabled"
USER_STATUSES = (USER_STATUS_ACTIVE, USER_STATUS_DISABLED)

DEFAULT_QUOTA_BYTES = 20 * 1024 * 1024 * 1024  # 20 GiB


class User(Base, TimestampMixin):
    """前台账号主体。"""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    email: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    avatar_color: Mapped[str] = mapped_column(String(7), nullable=False, default="#14161A")
    quota_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=DEFAULT_QUOTA_BYTES
    )
    group_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=USER_STATUS_ACTIVE, index=True
    )
    theme: Mapped[str] = mapped_column(String(8), nullable=False, default="light")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # ---- 展示辅助（不落库） ----
    @property
    def initial(self) -> str:
        """头像首字母/首字。"""
        return (self.display_name or self.username or "?")[:1]

    @property
    def is_active(self) -> bool:
        """账号是否可用。"""
        return self.status == USER_STATUS_ACTIVE

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<User {self.username}:{self.display_name}>"


class UserSession(Base, CreatedMixin):
    """会话：Cookie 携带签名 sid，sid 落库以支持踢下线与"记住 30 天"。"""

    __tablename__ = "user_session"

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    remember: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def is_valid(self) -> bool:
        """未撤销且未过期（过期判定必须与签发用同一个演示时钟）。"""
        return self.revoked_at is None and self.expires_at > app_time()

    def __repr__(self) -> str:  # pragma: no cover
        return f"<UserSession {self.id[:8]}… user={self.user_id}>"


class LoginLog(Base, CreatedMixin):
    """每次登录尝试（成功/失败），供失败计数与 G2「最后登录」。"""

    __tablename__ = "login_log"
    __table_args__ = (Index("ix_login_log_email_created", "email_input", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    email_input: Mapped[str] = mapped_column(String(160), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)


__all__ = [
    "User",
    "UserSession",
    "LoginLog",
    "USER_STATUS_ACTIVE",
    "USER_STATUS_DISABLED",
    "USER_STATUSES",
    "DEFAULT_QUOTA_BYTES",
]
