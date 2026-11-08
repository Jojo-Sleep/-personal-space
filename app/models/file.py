"""文件域模型：FileNode（三种空间的地基）/ QuotaUsage（配额账本）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CHAR,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin, TimestampMixin

OWNER_USER = "user"
OWNER_SPACE = "space"
OWNER_TYPES = (OWNER_USER, OWNER_SPACE)

DEFAULT_MIME = "application/octet-stream"


class FileNode(Base, TimestampMixin):
    """文件/文件夹统一节点，用 owner_type + owner_id + parent_id 表达三种空间。"""

    __tablename__ = "file_node"
    __table_args__ = (
        Index(
            "ix_file_node_owner_tree",
            "owner_type",
            "owner_id",
            "parent_id",
            "deleted_at",
        ),
        Index("ix_file_node_sha", "owner_type", "owner_id", "sha256"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(8), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("file_node.id", ondelete="CASCADE"), nullable=True
    )
    is_dir: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), nullable=False, default=DEFAULT_MIME)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sha256: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    thumb_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_w: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_h: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    shared_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    deleted_from: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )

    # ---- 展示辅助 ----
    @property
    def is_deleted(self) -> bool:
        """是否在回收站。"""
        return self.deleted_at is not None

    @property
    def extension(self) -> str:
        """小写扩展名（不含点）。"""
        if self.is_dir or "." not in self.name:
            return ""
        return self.name.rsplit(".", 1)[-1].lower()

    @property
    def status_label(self) -> str:
        """列表「状态」列文案：共享中 / 仅自己。"""
        return "共享中" if self.is_shared else "仅自己"

    @property
    def share_label(self) -> str:
        """抽屉共享条文案（`设计共建 · 5 人`）。"""
        return self.shared_label or "仅自己"

    def __repr__(self) -> str:  # pragma: no cover
        kind = "dir" if self.is_dir else "file"
        return f"<FileNode {self.id} {kind} {self.name!r}>"


class QuotaUsage(Base):
    """配额账本：used_bytes 只累计未删除文件；trash_bytes 单独记账。"""

    __tablename__ = "quota_usage"
    __table_args__ = (
        UniqueConstraint("owner_type", "owner_id", name="uq_quota_owner"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(8), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    used_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    trash_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    folder_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    capacity_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    reconciled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    @property
    def total_bytes(self) -> int:
        """配额判定口径：在用 + 回收站。"""
        return self.used_bytes + self.trash_bytes

    def __repr__(self) -> str:  # pragma: no cover
        return f"<QuotaUsage {self.owner_type}:{self.owner_id} used={self.used_bytes}>"


__all__ = [
    "FileNode",
    "QuotaUsage",
    "OWNER_USER",
    "OWNER_SPACE",
    "OWNER_TYPES",
    "DEFAULT_MIME",
]
