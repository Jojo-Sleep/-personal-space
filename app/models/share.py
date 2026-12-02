"""分享域模型：ShareLink（对外链接，四态分享页的数据源）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin

MODE_PREVIEW = "preview"
MODE_DOWNLOAD = "download"
MODE_UPLOAD = "upload"
MODE_EDIT = "edit"
MODES = (MODE_PREVIEW, MODE_DOWNLOAD, MODE_UPLOAD, MODE_EDIT)
MODE_LABELS = {
    MODE_PREVIEW: "仅预览不可下载",
    MODE_DOWNLOAD: "可下载",
    MODE_UPLOAD: "仅上传（投递箱）",
    MODE_EDIT: "可在线编辑",
}

LINK_ACTIVE = "active"
LINK_DISABLED = "disabled"
LINK_EXPIRED = "expired"
LINK_STATUSES = (LINK_ACTIVE, LINK_DISABLED, LINK_EXPIRED)


class ShareLink(Base, CreatedMixin):
    """对外分享链接；提取码演示版明文存储（生产须改哈希，见架构 §12）。"""

    __tablename__ = "share_link"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    space_id: Mapped[int | None] = mapped_column(
        ForeignKey("space.id", ondelete="CASCADE"), nullable=True, index=True
    )
    node_id: Mapped[int | None] = mapped_column(
        ForeignKey("file_node.id", ondelete="CASCADE"), nullable=True
    )
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    mode: Mapped[str] = mapped_column(String(12), nullable=False, default=MODE_PREVIEW)
    need_code: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    access_code: Mapped[str | None] = mapped_column(String(12), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    max_downloads: Mapped[int | None] = mapped_column(Integer, nullable=True)
    download_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default=LINK_ACTIVE, index=True)
    last_access_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def mode_label(self) -> str:
        """权限说明文案。"""
        return MODE_LABELS.get(self.mode, self.mode)

    @property
    def is_active(self) -> bool:
        """状态为生效中（过期由服务层按 app_time 判定后回写 status）。"""
        return self.status == LINK_ACTIVE

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ShareLink {self.code} {self.mode}>"


__all__ = [
    "ShareLink",
    "MODE_PREVIEW",
    "MODE_DOWNLOAD",
    "MODE_UPLOAD",
    "MODE_EDIT",
    "MODES",
    "MODE_LABELS",
    "LINK_ACTIVE",
    "LINK_DISABLED",
    "LINK_EXPIRED",
    "LINK_STATUSES",
]
