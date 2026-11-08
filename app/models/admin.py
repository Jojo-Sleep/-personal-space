"""后台与合规域模型：AdminUser / AuditLog（哈希链）/ ReviewItem / UserRiskStat。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CHAR,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin, load_json
from app.models.ops import RiskEvent

# ---- 后台角色 ----
ADMIN_SUPER = "superadmin"
ADMIN_GROUP = "group_admin"
ADMIN_AUDITOR = "readonly_auditor"
ADMIN_ROLES = (ADMIN_SUPER, ADMIN_GROUP, ADMIN_AUDITOR)
ADMIN_ROLE_LABELS = {
    ADMIN_SUPER: "超级管理员",
    ADMIN_GROUP: "组管理员",
    ADMIN_AUDITOR: "只读审计员",
}

# ---- 审核队列与状态 ----
QUEUE_IP = "ip"
QUEUE_REPORT = "report"
QUEUE_MACHINE = "machine"
QUEUE_APPEAL = "appeal"
QUEUES = (QUEUE_IP, QUEUE_REPORT, QUEUE_MACHINE, QUEUE_APPEAL)
# 队列中文名逐字对齐 PRD §6.7「各队列待处理」与 §6.9 chips
QUEUE_LABELS = {
    QUEUE_IP: "涉嫌侵权举报",
    QUEUE_REPORT: "用户举报",
    QUEUE_MACHINE: "机器疑似违规",
    QUEUE_APPEAL: "外链安全体检",
}

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_RESTRICTED = "restricted"
STATUS_REMOVED = "removed"
STATUS_ESCALATED = "escalated"
REVIEW_STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_RESTRICTED,
    STATUS_REMOVED,
    STATUS_ESCALATED,
)
REVIEW_STATUS_LABELS = {
    STATUS_PENDING: "待审",
    STATUS_APPROVED: "已通过",
    STATUS_RESTRICTED: "已限制",
    STATUS_REMOVED: "已删除",
    STATUS_ESCALATED: "已升级",
}

# 审核动作 → 目标状态
ACTION_TO_STATUS = {
    "approve": STATUS_APPROVED,
    "restrict": STATUS_RESTRICTED,
    "delete": STATUS_REMOVED,
    "escalate": STATUS_ESCALATED,
}

REASON_LABELS = {
    "IP.1": "未经授权转载",
    "IP.2": "冒用他人作品",
    "IP.3": "未经授权使用他人素材",
    "ABUSE.1": "账号滥用",
    "ABUSE.2": "批量垃圾内容",
    "QUOTA.9": "配额超限",
    "AUTH.4": "新设备登录校验",
    "OPS.2": "外链流量异常",
    "OWN.1": "空间所有权变更",
    "PLAN.2": "套餐容量调整",
    "COMM.1": "涉密内容",
}


class AdminUser(Base, CreatedMixin):
    """后台身份：复用前台账号做认证，独立建模角色。"""

    __tablename__ = "admin_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=ADMIN_AUDITOR)
    group_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def role_label(self) -> str:
        """角色中文名。"""
        return ADMIN_ROLE_LABELS.get(self.role, self.role)


class AuditLog(Base):
    """仅追加的审计日志：prev_hash → hash 构成 SHA-256 链。"""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_action_reason", "action", "reason_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(64), nullable=False, default="SYSTEM")
    actor_role: Mapped[str] = mapped_column(String(24), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status_before: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status_after: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)

    @property
    def before(self) -> dict:
        """before 的 JSON 视图。"""
        return load_json(self.before_json, {}) or {}

    @property
    def after(self) -> dict:
        """after 的 JSON 视图。"""
        return load_json(self.after_json, {}) or {}


class ReviewItem(Base, CreatedMixin):
    """审核条目（G3 队列表 / G5 单条处理）。"""

    __tablename__ = "review_item"
    __table_args__ = (
        Index("ix_review_queue_status", "queue", "status"),
        Index("ix_review_status_wait", "status", "wait_started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    queue: Mapped[str] = mapped_column(String(12), nullable=False)
    file_name: Mapped[str] = mapped_column(String(200), nullable=False)
    mime: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_label: Mapped[str] = mapped_column(String(64), nullable=False)
    uploader_id: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    uploader_label: Mapped[str] = mapped_column(String(64), nullable=False)
    signals: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    content_excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    wait_started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=STATUS_PENDING)
    reason_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    hide_media: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # ---- 展示辅助 ----
    @property
    def signal_list(self) -> list[str]:
        """命中信号列表。"""
        data = load_json(self.signals, []) or []
        return [str(item) for item in data]

    @property
    def queue_label(self) -> str:
        """队列中文名。"""
        return QUEUE_LABELS.get(self.queue, self.queue)

    @property
    def status_label(self) -> str:
        """状态中文名。"""
        return REVIEW_STATUS_LABELS.get(self.status, self.status)

    @property
    def reason_label(self) -> str:
        """理由码说明。"""
        return REASON_LABELS.get(self.reason_code or "", self.reason_code or "")


class UserRiskStat(Base):
    """上传者 90 天历史统计（G3 右面板）。"""

    __tablename__ = "user_risk_stat"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    warnings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    removed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    appeal_revoke_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    history_note: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    @property
    def appeal_rate_pct(self) -> int:
        """撤销率百分比整数。"""
        return int(round(self.appeal_revoke_rate * 100))


__all__ = [
    "AdminUser",
    "AuditLog",
    "ReviewItem",
    "RiskEvent",
    "UserRiskStat",
    "ADMIN_SUPER",
    "ADMIN_GROUP",
    "ADMIN_AUDITOR",
    "ADMIN_ROLES",
    "ADMIN_ROLE_LABELS",
    "QUEUE_IP",
    "QUEUE_REPORT",
    "QUEUE_MACHINE",
    "QUEUE_APPEAL",
    "QUEUES",
    "QUEUE_LABELS",
    "STATUS_PENDING",
    "STATUS_APPROVED",
    "STATUS_RESTRICTED",
    "STATUS_REMOVED",
    "STATUS_ESCALATED",
    "REVIEW_STATUSES",
    "REVIEW_STATUS_LABELS",
    "ACTION_TO_STATUS",
    "REASON_LABELS",
]
