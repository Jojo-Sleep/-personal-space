"""运营域模型：ActivityLog / StatSnapshot / RiskEvent / Outbox / AppMeta。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin

# ---- 活动动作常量 ----
ACT_FILE_UPLOAD = "FILE_UPLOAD"
ACT_FILE_DELETE = "FILE_DELETE"
ACT_FILE_RESTORE = "FILE_RESTORE"
ACT_NOTE_UPDATE = "NOTE_UPDATE"
ACT_NOTE_CREATE = "NOTE_CREATE"
ACT_MEMBER_ROLE_CHANGED = "MEMBER_ROLE_CHANGED"
ACT_MEMBER_REMOVED = "MEMBER_REMOVED"
ACT_SHARE_CREATED = "SHARE_CREATED"
ACT_SHARE_DISABLED = "SHARE_DISABLED"
ACT_PLACEHOLDER_CLICKED = "PLACEHOLDER_CLICKED"
ACT_TODO_TOGGLED = "TODO_TOGGLED"
ACT_COMMENT_ADDED = "COMMENT_ADDED"


class ActivityLog(Base, CreatedMixin):
    """活动流（D1 共享动态 + 审计辅助）。"""

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    space_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(64), nullable=False, default="系统")
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class StatSnapshot(Base):
    """统计口径快照：KPI / counts / 7 天柱状，键值结构。"""

    __tablename__ = "stat_snapshot"

    key: Mapped[str] = mapped_column(String(48), primary_key=True)
    value_num: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    value_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    delta_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(16), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class RiskEvent(Base):
    """风险事件（G1 右列 3 条）。"""

    __tablename__ = "risk_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    level: Mapped[str] = mapped_column(String(8), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    detail: Mapped[str] = mapped_column(String(300), nullable=False)
    suggestion: Mapped[str] = mapped_column(String(300), nullable=False)
    related_url: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 处置来源：「自动标记」/「系统自动处理」（PRD §6.7 风险事件行尾文案）
    actor_text: Mapped[str] = mapped_column(String(32), nullable=False, default="自动标记")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    @property
    def level_label(self) -> str:
        """风险等级中文名。"""
        return {"high": "高", "medium": "中", "low": "低"}.get(self.level, self.level)


class Outbox(Base, CreatedMixin):
    """通知/邮件发件箱：不发信，只落表（后台页脚显示"待发 N 条"）。"""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="email")
    to_addr: Mapped[str] = mapped_column(String(160), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AppMeta(Base):
    """键值元信息：seed_version / demo_anchor / stats_cache_version。"""

    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(String(48), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


__all__ = [
    "ActivityLog",
    "StatSnapshot",
    "RiskEvent",
    "Outbox",
    "AppMeta",
    "ACT_FILE_UPLOAD",
    "ACT_FILE_DELETE",
    "ACT_FILE_RESTORE",
    "ACT_NOTE_UPDATE",
    "ACT_NOTE_CREATE",
    "ACT_MEMBER_ROLE_CHANGED",
    "ACT_MEMBER_REMOVED",
    "ACT_SHARE_CREATED",
    "ACT_SHARE_DISABLED",
    "ACT_PLACEHOLDER_CLICKED",
    "ACT_TODO_TOGGLED",
    "ACT_COMMENT_ADDED",
]
