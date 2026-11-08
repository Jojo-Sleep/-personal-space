"""审计服务：append-only 哈希链写入、全链校验、活动流与发件箱。

约定（架构 §1.3）：
- ``append`` 必须在业务事务内调用，业务成功则必然有审计，审计失败则业务回滚。
- ``record_activity`` 在业务提交后以独立事务写入，失败不影响业务。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time, dump_json, to_local
from app.models.admin import AuditLog
from app.models.ops import ActivityLog, Outbox

ZERO_HASH = "0" * 64
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%f"

# 审计动作（12 种，覆盖 G4 示例与后续决策链路）
ACT_CONTENT_FLAGGED = "CONTENT_FLAGGED"
ACT_DECISION_APPLIED = "DECISION_APPLIED"
ACT_LINK_THROTTLED = "LINK_THROTTLED"
ACT_UPLOAD_SUSPENDED = "UPLOAD_SUSPENDED"
ACT_LOGIN_NEW_DEVICE = "LOGIN_NEW_DEVICE"
ACT_USER_DISABLED = "USER_DISABLED"
ACT_USER_ENABLED = "USER_ENABLED"
ACT_SPACE_OWNER_CHANGED = "SPACE_OWNER_CHANGED"
ACT_QUOTA_CHANGED = "QUOTA_CHANGED"
ACT_AUDIT_EXPORTED = "AUDIT_EXPORTED"
ACT_MEMBER_ROLE_CHANGED = "MEMBER_ROLE_CHANGED"
ACT_SHARE_CREATED = "SHARE_CREATED"

AUDIT_ACTIONS = (
    ACT_CONTENT_FLAGGED,
    ACT_DECISION_APPLIED,
    ACT_LINK_THROTTLED,
    ACT_UPLOAD_SUSPENDED,
    ACT_LOGIN_NEW_DEVICE,
    ACT_USER_DISABLED,
    ACT_USER_ENABLED,
    ACT_SPACE_OWNER_CHANGED,
    ACT_QUOTA_CHANGED,
    ACT_AUDIT_EXPORTED,
    ACT_MEMBER_ROLE_CHANGED,
    ACT_SHARE_CREATED,
)

ACTION_LABELS = {
    ACT_CONTENT_FLAGGED: "内容标记待审",
    ACT_DECISION_APPLIED: "审核决策生效",
    ACT_LINK_THROTTLED: "外链限速",
    ACT_UPLOAD_SUSPENDED: "暂停上传",
    ACT_LOGIN_NEW_DEVICE: "新设备登录",
    ACT_USER_DISABLED: "禁用账号",
    ACT_USER_ENABLED: "启用账号",
    ACT_SPACE_OWNER_CHANGED: "空间所有权变更",
    ACT_QUOTA_CHANGED: "配额调整",
    ACT_AUDIT_EXPORTED: "导出审计",
    ACT_MEMBER_ROLE_CHANGED: "成员角色变更",
    ACT_SHARE_CREATED: "创建分享链接",
}


@dataclass(slots=True)
class VerifyResult:
    """全链校验结果。"""

    ok: bool = True
    count: int = 0
    broken_seq: int | None = None

    def as_dict(self) -> dict[str, Any]:
        """转成 API 返回结构。"""
        return {"ok": self.ok, "count": self.count, "broken_seq": self.broken_seq}


@dataclass(slots=True)
class AuditDraft:
    """待写入的审计行（seed 与 append 共用同一套规范化逻辑）。"""

    seq: int
    actor_id: int | None = None
    actor_name: str = "SYSTEM"
    actor_role: str = "system"
    action: str = ACT_CONTENT_FLAGGED
    target_type: str = ""
    target_id: int | None = None
    target_label: str | None = None
    status_before: str | None = None
    status_after: str | None = None
    reason_code: str | None = None
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None


def canonical_payload(
    *,
    seq: int,
    actor_name: str,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: int | None,
    target_label: str | None,
    status_before: str | None,
    status_after: str | None,
    reason_code: str | None,
    before_json: str | None,
    after_json: str | None,
    created_at: datetime,
) -> str:
    """构造规范化字段串（只依赖落库列，保证可重算）。"""
    parts = [
        str(seq),
        actor_name or "",
        actor_role or "",
        action or "",
        target_type or "",
        "" if target_id is None else str(target_id),
        target_label or "",
        status_before or "",
        status_after or "",
        reason_code or "",
        before_json or "",
        after_json or "",
        created_at.strftime(TIME_FORMAT),
    ]
    return "|".join(parts)


def compute_hash(prev_hash: str, payload: str) -> str:
    """hash = sha256(prev_hash + 规范化字段串)。"""
    import hashlib

    return hashlib.sha256(f"{prev_hash}{payload}".encode("utf-8")).hexdigest()


def row_payload(row: AuditLog) -> str:
    """从 ORM 行重算规范化字段串。"""
    return canonical_payload(
        seq=row.seq,
        actor_name=row.actor_name,
        actor_role=row.actor_role,
        action=row.action,
        target_type=row.target_type,
        target_id=row.target_id,
        target_label=row.target_label,
        status_before=row.status_before,
        status_after=row.status_after,
        reason_code=row.reason_code,
        before_json=row.before_json,
        after_json=row.after_json,
        created_at=row.created_at,
    )


def build_row(draft: AuditDraft, prev_hash: str) -> AuditLog:
    """把草稿 + 前序哈希转成 ORM 行（不落库）。"""
    created = draft.created_at or app_time()
    before_json = dump_json(draft.before) if draft.before else None
    after_json = dump_json(draft.after) if draft.after else None
    payload = canonical_payload(
        seq=draft.seq,
        actor_name=draft.actor_name,
        actor_role=draft.actor_role,
        action=draft.action,
        target_type=draft.target_type,
        target_id=draft.target_id,
        target_label=draft.target_label,
        status_before=draft.status_before,
        status_after=draft.status_after,
        reason_code=draft.reason_code,
        before_json=before_json,
        after_json=after_json,
        created_at=created,
    )
    return AuditLog(
        seq=draft.seq,
        actor_id=draft.actor_id,
        actor_name=draft.actor_name,
        actor_role=draft.actor_role,
        action=draft.action,
        target_type=draft.target_type,
        target_id=draft.target_id,
        target_label=draft.target_label,
        status_before=draft.status_before,
        status_after=draft.status_after,
        reason_code=draft.reason_code,
        before_json=before_json,
        after_json=after_json,
        prev_hash=prev_hash,
        hash=compute_hash(prev_hash, payload),
        created_at=created,
    )


async def tail(db: AsyncSession) -> tuple[int, str]:
    """返回 (最大 seq, 最大 seq 的 hash)；空表返回 (0, ZERO_HASH)。"""
    row = await db.execute(
        select(AuditLog.seq, AuditLog.hash).order_by(AuditLog.seq.desc()).limit(1)
    )
    found = row.first()
    if not found:
        return 0, ZERO_HASH
    return int(found[0]), str(found[1])


async def append(
    db: AsyncSession,
    *,
    actor_id: int | None = None,
    actor_name: str = "SYSTEM",
    actor_role: str = "system",
    action: str,
    target_type: str = "",
    target_id: int | None = None,
    target_label: str | None = None,
    status_before: str | None = None,
    status_after: str | None = None,
    reason_code: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditLog:
    """在**当前事务内**追加一条审计（不 commit，由调用方提交）。"""
    last_seq, prev_hash = await tail(db)
    draft = AuditDraft(
        seq=last_seq + 1,
        actor_id=actor_id,
        actor_name=actor_name,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        status_before=status_before,
        status_after=status_after,
        reason_code=reason_code,
        before=before or {},
        after=after or {},
        created_at=app_time(),
    )
    row = build_row(draft, prev_hash)
    db.add(row)
    await db.flush()
    return row


async def verify_chain(db: AsyncSession) -> VerifyResult:
    """全链校验：prev_hash 衔接 + hash 重算 + seq 连续。"""
    result = await db.execute(select(AuditLog).order_by(AuditLog.seq.asc()))
    rows = result.scalars().all()
    if not rows:
        return VerifyResult(ok=True, count=0, broken_seq=None)

    expected_prev = ZERO_HASH
    expected_seq = 1
    for row in rows:
        if row.seq != expected_seq:
            return VerifyResult(ok=False, count=len(rows), broken_seq=row.seq)
        if row.prev_hash != expected_prev:
            return VerifyResult(ok=False, count=len(rows), broken_seq=row.seq)
        if compute_hash(row.prev_hash, row_payload(row)) != row.hash:
            return VerifyResult(ok=False, count=len(rows), broken_seq=row.seq)
        expected_prev = row.hash
        expected_seq += 1
    return VerifyResult(ok=True, count=len(rows), broken_seq=None)


async def count_logs(db: AsyncSession, *, only_review: bool = False) -> int:
    """统计审计条数。"""
    stmt = select(func.count()).select_from(AuditLog)
    if only_review:
        stmt = stmt.where(AuditLog.action == ACT_DECISION_APPLIED)
    total = await db.execute(stmt)
    return int(total.scalar_one() or 0)


async def record_activity(
    db: AsyncSession,
    *,
    actor_id: int | None,
    actor_name: str,
    action: str,
    target_type: str = "",
    target_id: int | None = None,
    title: str = "",
    detail: dict[str, Any] | None = None,
    space_id: int | None = None,
    commit: bool = True,
) -> ActivityLog:
    """写一条活动流（业务提交后独立事务，失败不影响业务）。"""
    row = ActivityLog(
        space_id=space_id,
        actor_id=actor_id,
        actor_name=actor_name or "系统",
        action=action,
        target_type=target_type,
        target_id=target_id,
        title=title[:200],
        detail=dump_json(detail) if detail else None,
        created_at=app_time(),
    )
    db.add(row)
    if commit:
        try:
            await db.commit()
        except Exception:  # noqa: BLE001 - 活动记录失败不应回滚业务
            await db.rollback()
    else:
        await db.flush()
    return row


async def enqueue_outbox(
    db: AsyncSession,
    *,
    channel: str,
    to_addr: str,
    subject: str,
    body: str = "",
    commit: bool = True,
) -> Outbox:
    """把通知放入发件箱（不发信，只落表）。"""
    row = Outbox(
        channel=channel,
        to_addr=to_addr,
        subject=subject[:200],
        body=body,
        status="queued",
        created_at=app_time(),
    )
    db.add(row)
    if commit:
        await db.commit()
    else:
        await db.flush()
    return row


async def pending_outbox_count(db: AsyncSession) -> int:
    """待发通知条数（后台页脚用）。"""
    total = await db.execute(
        select(func.count()).select_from(Outbox).where(Outbox.status == "queued")
    )
    return int(total.scalar_one() or 0)


async def recent_logs(db: AsyncSession, limit: int = 8) -> list[AuditLog]:
    """最近若干条审计（后台页脚/首页辅助）。"""
    result = await db.execute(select(AuditLog).order_by(AuditLog.seq.desc()).limit(limit))
    return list(result.scalars().all())


def now_for_logs() -> datetime:
    """审计写入时间（演示模式使用固定锚点）。"""
    return app_time()


# ---------------------------------------------------------------------------
# G4 审计日志查询 / 导出（页面与 API 共用）
# ---------------------------------------------------------------------------

# 队列维度：把 12 种动作归到 6 个业务队列，供「全部队列 ›」下拉筛选
QUEUE_GROUPS: dict[str, tuple[str, ...]] = {
    "all": AUDIT_ACTIONS,
    "review": (ACT_CONTENT_FLAGGED, ACT_DECISION_APPLIED),
    "share": (ACT_LINK_THROTTLED, ACT_SHARE_CREATED),
    "user": (ACT_UPLOAD_SUSPENDED, ACT_USER_DISABLED, ACT_USER_ENABLED, ACT_QUOTA_CHANGED),
    "auth": (ACT_LOGIN_NEW_DEVICE,),
    "space": (ACT_SPACE_OWNER_CHANGED, ACT_MEMBER_ROLE_CHANGED),
    "audit": (ACT_AUDIT_EXPORTED,),
}

QUEUE_GROUP_LABELS: dict[str, str] = {
    "all": "全部队列",
    "review": "内容审核队列",
    "share": "分享链接队列",
    "user": "用户与配额队列",
    "auth": "登录与设备",
    "space": "空间与成员",
    "audit": "审计自身",
}

# 时间范围：值 → (中文标签, 小时数；0 表示不限)
TIME_RANGES: dict[str, tuple[str, int]] = {
    "24h": ("近 24 小时", 24),
    "7d": ("近 7 天", 24 * 7),
    "30d": ("近 30 天", 24 * 30),
    "all": ("全部时间", 0),
}


@dataclass(slots=True)
class AuditRow:
    """G4 表格一行（含可展开的 before / after 与哈希）。"""

    seq: int
    time_text: str
    date_text: str
    actor_name: str
    actor_role_label: str
    is_system: bool
    action: str
    action_label: str
    target_type: str
    target_label: str
    status_before: str
    status_after: str
    reason_code: str
    reason_label: str
    before_json: str
    after_json: str
    prev_hash: str
    hash: str
    hash_short: str


ROLE_LABELS = {
    "system": "系统",
    "superadmin": "超级管理员",
    "group_admin": "组管理员",
    "readonly_auditor": "只读审计员",
    "user": "普通用户",
}


def to_audit_row(row: AuditLog) -> AuditRow:
    """ORM → 展示行（时间统一走 UTC+8）。"""
    from app.db.base import fmt_clock, fmt_date
    from app.models.admin import REASON_LABELS

    return AuditRow(
        seq=row.seq,
        time_text=fmt_clock(row.created_at),
        date_text=fmt_date(row.created_at),
        actor_name=row.actor_name or "系统自动",
        actor_role_label=ROLE_LABELS.get(row.actor_role, row.actor_role),
        is_system=(row.actor_role or "") == "system",
        action=row.action,
        action_label=ACTION_LABELS.get(row.action, row.action),
        target_type=row.target_type or "—",
        target_label=row.target_label or "—",
        status_before=row.status_before or "—",
        status_after=row.status_after or "—",
        reason_code=row.reason_code or "—",
        reason_label=REASON_LABELS.get(row.reason_code or "", row.reason_code or "—"),
        before_json=row.before_json or "{}",
        after_json=row.after_json or "{}",
        prev_hash=row.prev_hash,
        hash=row.hash,
        hash_short=f"{row.hash[:8]}…{row.hash[-4:]}",
    )


def _filtered_stmt(
    *,
    hours: int = 24,
    queue_group: str = "all",
    action: str = "all",
    include_system: bool = True,
    keyword: str = "",
):
    """按页面筛选条件拼查询。"""
    from datetime import timedelta

    stmt = select(AuditLog)
    if hours:
        since = app_time() - timedelta(hours=hours)
        stmt = stmt.where(AuditLog.created_at >= since)
    if action and action != "all":
        stmt = stmt.where(AuditLog.action == action)
    elif queue_group and queue_group != "all":
        stmt = stmt.where(AuditLog.action.in_(QUEUE_GROUPS.get(queue_group, AUDIT_ACTIONS)))
    if not include_system:
        stmt = stmt.where(AuditLog.actor_role != "system")
    text = (keyword or "").strip()
    if text:
        pattern = f"%{text}%"
        stmt = stmt.where(
            AuditLog.actor_name.ilike(pattern)
            | AuditLog.target_label.ilike(pattern)
            | AuditLog.reason_code.ilike(pattern)
            | AuditLog.action.ilike(pattern)
        )
    return stmt


async def query_logs(
    db: AsyncSession,
    *,
    hours: int = 24,
    queue_group: str = "all",
    action: str = "all",
    include_system: bool = True,
    keyword: str = "",
    limit: int = 200,
) -> list[AuditRow]:
    """按筛选条件取审计行（新→旧）。"""
    stmt = _filtered_stmt(
        hours=hours,
        queue_group=queue_group,
        action=action,
        include_system=include_system,
        keyword=keyword,
    ).order_by(AuditLog.created_at.desc(), AuditLog.seq.desc())
    result = await db.execute(stmt.limit(limit))
    return [to_audit_row(row) for row in result.scalars().all()]


async def count_filtered(
    db: AsyncSession,
    *,
    hours: int = 24,
    queue_group: str = "all",
    action: str = "all",
    include_system: bool = True,
    keyword: str = "",
) -> int:
    """当前筛选条件下的总条数。"""
    inner = _filtered_stmt(
        hours=hours,
        queue_group=queue_group,
        action=action,
        include_system=include_system,
        keyword=keyword,
    ).subquery()
    total = await db.execute(select(func.count()).select_from(inner))
    return int(total.scalar_one() or 0)


CSV_HEADER = (
    "序号",
    "时间",
    "执行者",
    "角色",
    "事件",
    "事件说明",
    "对象类型",
    "对象",
    "变更前",
    "变更后",
    "理由码",
    "前序哈希",
    "本行哈希",
)


async def export_csv(
    db: AsyncSession,
    *,
    hours: int = 24,
    queue_group: str = "all",
    action: str = "all",
    include_system: bool = True,
    keyword: str = "",
    actor_id: int | None = None,
    actor_name: str = "SYSTEM",
    actor_role: str = "system",
) -> tuple[str, str, int]:
    """导出当前筛选结果为 CSV，并写入一条 `AUDIT_EXPORTED`（同一事务）。

    Returns:
        (文件名, CSV 文本, 导出行数)
    """
    import csv
    import io

    rows = await query_logs(
        db,
        hours=hours,
        queue_group=queue_group,
        action=action,
        include_system=include_system,
        keyword=keyword,
        limit=100000,
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for row in rows:
        writer.writerow(
            [
                row.seq,
                f"{row.date_text} {row.time_text}",
                row.actor_name,
                row.actor_role_label,
                row.action,
                row.action_label,
                row.target_type,
                row.target_label,
                row.status_before,
                row.status_after,
                row.reason_code,
                row.prev_hash,
                row.hash,
            ]
        )
    filename = f"audit_{to_local(app_time()).strftime('%Y%m%d_%H%M%S')}.csv"
    await append(
        db,
        actor_id=actor_id,
        actor_name=actor_name,
        actor_role=actor_role,
        action=ACT_AUDIT_EXPORTED,
        target_type="audit_log",
        target_id=None,
        target_label=filename,
        status_before="—",
        status_after="已导出",
        reason_code="OPS.2",
        before={"filter": {"hours": hours, "queue": queue_group, "action": action,
                           "include_system": include_system, "q": keyword}},
        after={"file": filename, "rows": len(rows)},
    )
    await db.commit()
    return filename, buffer.getvalue(), len(rows)


__all__ = [
    "ZERO_HASH",
    "AUDIT_ACTIONS",
    "ACTION_LABELS",
    "VerifyResult",
    "AuditDraft",
    "canonical_payload",
    "compute_hash",
    "row_payload",
    "build_row",
    "tail",
    "append",
    "verify_chain",
    "count_logs",
    "record_activity",
    "enqueue_outbox",
    "pending_outbox_count",
    "recent_logs",
    "now_for_logs",
    "QUEUE_GROUPS",
    "QUEUE_GROUP_LABELS",
    "TIME_RANGES",
    "ROLE_LABELS",
    "AuditRow",
    "to_audit_row",
    "query_logs",
    "count_filtered",
    "export_csv",
    "CSV_HEADER",
]
