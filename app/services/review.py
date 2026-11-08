"""审核服务（G3/G5）：队列查询、单条详情、决策（写审计哈希链）、批量、跳过。

硬约束：
- `decide` 在同一事务内改 `review_item` + `audit.append`（业务成功则必有审计）；
- 理由码为空 → 422；条目已处理 → 409（幂等，不重复写审计）；
- 等待时长一律用 `app_time()` 计算，避免演示时间漂移。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time
from app.errors import AppError, ConflictError, NotFoundError, ValidationError
from app.models.admin import (
    ACTION_TO_STATUS,
    QUEUE_LABELS,
    REASON_LABELS,
    REVIEW_STATUS_LABELS,
    STATUS_PENDING,
    AdminUser,
    ReviewItem,
    UserRiskStat,
)
from app.services import audit as auditsvc

ACTIONS = ("approve", "restrict", "delete", "escalate")
ACTION_LABELS = {
    "approve": "通过并还原",
    "restrict": "限制可见范围",
    "delete": "删除并通知",
    "escalate": "升级专家复核",
}
URGENT_MINUTES = 120


@dataclass(slots=True)
class ReviewRow:
    """队列一行。"""

    item: ReviewItem
    queue_label: str
    uploader: str
    signals: list[str]
    wait_minutes: int
    wait_text: str
    urgent: bool
    risk_text: str


def wait_minutes(item: ReviewItem) -> int:
    """已等待分钟数（演示时钟）。"""
    if item.wait_started_at is None:
        return 0
    delta = app_time() - item.wait_started_at
    return max(0, int(delta.total_seconds() // 60))


def wait_text(minutes: int) -> str:
    """`48m` / `2h06m`。"""
    if minutes < 60:
        return f"{minutes}m"
    hours, mins = divmod(minutes, 60)
    return f"{hours}h{mins:02d}m"


def to_row(item: ReviewItem) -> ReviewRow:
    """ORM → 队列行。"""
    minutes = wait_minutes(item)
    risk = f"{item.risk_score:.2f}" if item.risk_score is not None else "—"
    return ReviewRow(
        item=item,
        queue_label=QUEUE_LABELS.get(item.queue, item.queue),
        uploader=item.uploader_label,
        signals=item.signal_list,
        wait_minutes=minutes,
        wait_text=wait_text(minutes),
        urgent=minutes > URGENT_MINUTES,
        risk_text=risk,
    )


async def queue(
    db: AsyncSession, queue_key: str | None = None, q: str | None = None
) -> list[ReviewRow]:
    """待处理队列（按等待时长降序，最久的在最前）。"""
    stmt = select(ReviewItem).where(ReviewItem.status == STATUS_PENDING)
    if queue_key and queue_key not in ("all", ""):
        stmt = stmt.where(ReviewItem.queue == queue_key)
    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            ReviewItem.file_name.ilike(pattern)
            | ReviewItem.uploader_label.ilike(pattern)
            | ReviewItem.owner_label.ilike(pattern)
        )
    # 与设计稿一致：等待最短的排最前（48m → 1h05m → …），列表明细见 PRD §6.9
    rows = await db.execute(stmt.order_by(ReviewItem.wait_started_at.desc()))
    return [to_row(item) for item in rows.scalars().all()]


async def counts(db: AsyncSession) -> dict[str, int]:
    """chips 计数（全部 + 四个队列，真实查询）。"""
    rows = await db.execute(
        select(ReviewItem.queue, func.count())
        .where(ReviewItem.status == STATUS_PENDING)
        .group_by(ReviewItem.queue)
    )
    result = {"all": 0, "ip": 0, "report": 0, "machine": 0, "appeal": 0}
    for key, value in rows.all():
        result[str(key)] = int(value)
        result["all"] += int(value)
    return result


async def pending_count(db: AsyncSession) -> int:
    """待处理条数（后台侧栏徽章）。"""
    total = await db.execute(
        select(func.count()).select_from(ReviewItem).where(ReviewItem.status == STATUS_PENDING)
    )
    return int(total.scalar_one() or 0)


async def get_item(db: AsyncSession, item_id: int) -> ReviewItem:
    """取条目或 404。"""
    item = await db.get(ReviewItem, item_id)
    if item is None:
        raise NotFoundError("审核条目不存在")
    return item


async def next_pending(db: AsyncSession, exclude_id: int | None = None) -> int | None:
    """下一条待处理 id（面板自动切换用）。"""
    stmt = select(ReviewItem.id).where(ReviewItem.status == STATUS_PENDING)
    if exclude_id:
        stmt = stmt.where(ReviewItem.id != exclude_id)
    result = await db.execute(stmt.order_by(ReviewItem.wait_started_at.desc()).limit(1))
    return result.scalar_one_or_none()


async def uploader_history(db: AsyncSession, user_id: int | None) -> dict[str, object]:
    """上传者 90 天历史（G3 右面板）。"""
    if not user_id:
        return {
            "warnings": 0,
            "removed": 0,
            "appeal_pct": 0,
            "note": "匿名投递 · 无历史记录",
            "has_record": False,
        }
    stat = await db.get(UserRiskStat, user_id)
    if stat is None:
        return {
            "warnings": 0,
            "removed": 0,
            "appeal_pct": 0,
            "note": "此前无同类违规 · 系统建议：转人工复核",
            "has_record": False,
        }
    return {
        "warnings": stat.warnings,
        "removed": stat.removed,
        "appeal_pct": stat.appeal_rate_pct,
        "note": stat.history_note or "",
        "has_record": True,
    }


def _status_label(status: str) -> str:
    """状态中文（写审计的 before/after 用）。"""
    return REVIEW_STATUS_LABELS.get(status, status)


async def decide(
    db: AsyncSession,
    *,
    item: ReviewItem,
    action: str,
    reason_code: str,
    note: str | None,
    admin: AdminUser,
    actor_name: str,
) -> dict[str, object]:
    """对单条做出决策：改状态 + 写审计（同一事务）。"""
    if action not in ACTIONS:
        raise ValidationError("未知的决策动作")
    if not (reason_code or "").strip():
        raise ValidationError("请选择理由码后再提交")
    if item.status != STATUS_PENDING:
        raise ConflictError("该条目已被处理")

    target_status = ACTION_TO_STATUS[action]
    before = {"status": item.status, "reason_code": item.reason_code}
    after = {"status": target_status, "reason_code": reason_code}
    item.status = target_status
    item.reason_code = reason_code
    item.note = (note or "")[:500] or None
    item.decided_by = admin.user_id
    item.decided_at = app_time()
    await db.flush()

    await auditsvc.append(
        db,
        actor_id=admin.user_id,
        actor_name=actor_name,
        actor_role=admin.role,
        action=auditsvc.ACT_DECISION_APPLIED,
        target_type="review_item",
        target_id=item.id,
        target_label=item.file_name,
        status_before=_status_label(before["status"]),
        status_after=_status_label(target_status),
        reason_code=reason_code,
        before=before,
        after={**after, "action": action, "note": item.note},
    )
    await db.commit()

    remaining = await pending_count(db)
    nxt = await next_pending(db)
    return {
        "ok": True,
        "action": action,
        "action_label": ACTION_LABELS[action],
        "reason_code": reason_code,
        "reason_label": REASON_LABELS.get(reason_code, reason_code),
        "remaining": remaining,
        "next_item_id": nxt,
    }


async def decide_batch(
    db: AsyncSession,
    *,
    ids: list[int],
    action: str,
    reason_code: str,
    admin: AdminUser,
    actor_name: str,
) -> dict[str, object]:
    """批量决策（同样强制理由码，逐条写审计）。"""
    if action not in ACTIONS:
        raise ValidationError("未知的决策动作")
    if not (reason_code or "").strip():
        raise ValidationError("请选择理由码后再提交")
    if not ids:
        raise ValidationError("请先选择条目")

    processed = 0
    for item_id in ids:
        item = await db.get(ReviewItem, item_id)
        if item is None or item.status != STATUS_PENDING:
            continue
        target_status = ACTION_TO_STATUS[action]
        before = {"status": item.status, "reason_code": item.reason_code}
        item.status = target_status
        item.reason_code = reason_code
        item.decided_by = admin.user_id
        item.decided_at = app_time()
        await db.flush()
        await auditsvc.append(
            db,
            actor_id=admin.user_id,
            actor_name=actor_name,
            actor_role=admin.role,
            action=auditsvc.ACT_DECISION_APPLIED,
            target_type="review_item",
            target_id=item.id,
            target_label=item.file_name,
            status_before=_status_label(before["status"]),
            status_after=_status_label(target_status),
            reason_code=reason_code,
            before=before,
            after={"status": target_status, "reason_code": reason_code, "batch": True},
        )
        processed += 1
    await db.commit()
    return {
        "ok": True,
        "processed": processed,
        "remaining": await pending_count(db),
        "action_label": ACTION_LABELS[action],
    }


async def skip(db: AsyncSession, item: ReviewRow | ReviewItem) -> dict[str, object]:
    """跳过当前条目（不改数据，只前进）。"""
    item = item.item if isinstance(item, ReviewRow) else item
    rows = await queue(db)
    total = len(rows)
    position = next((index + 1 for index, row in enumerate(rows) if row.item.id == item.id), 0)
    nxt = await next_pending(db, exclude_id=item.id)
    return {"ok": True, "next_item_id": nxt, "position": position, "total": total}


async def detail(db: AsyncSession, item: ReviewItem) -> dict[str, object]:
    """右面板需要的全部字段。"""
    row = to_row(item)
    history = await uploader_history(db, item.uploader_id)
    return {
        "row": row,
        "history": history,
        "wait_text": row.wait_text,
        "queue_label": row.queue_label,
        "signals": row.signals,
        "status_label": _status_label(item.status),
        "created_text": item.wait_started_at.strftime("%Y-%m-%d %H:%M")
        if item.wait_started_at
        else "",
    }


async def stats_bar(db: AsyncSession) -> dict[str, object]:
    """G3 头部：待处理数 + 平均首审 + SLA（来自快照）。"""
    from app.services import stats as statsvc

    snapshots = await statsvc.snapshots(db)
    pending = await pending_count(db)
    return {
        "pending": pending,
        "avg_minutes": int(statsvc.snapshot_value(snapshots, "avg_first_review_min", 24) or 24),
        "sla_rate": str(statsvc.snapshot_value(snapshots, "sla_rate", "96.2%") or "96.2%"),
    }


__all__ = [
    "ReviewRow",
    "ACTIONS",
    "ACTION_LABELS",
    "URGENT_MINUTES",
    "wait_minutes",
    "wait_text",
    "to_row",
    "queue",
    "counts",
    "pending_count",
    "get_item",
    "next_pending",
    "uploader_history",
    "decide",
    "decide_batch",
    "skip",
    "detail",
    "stats_bar",
    "AppError",
]
