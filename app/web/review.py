"""后台审核页面：G3 队列（桌面三栏）与 G5 单条（移动优先，桌面单列居中）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import current_admin, get_db, render
from app.models.admin import (
    QUEUES,
    QUEUE_LABELS,
    REASON_LABELS,
    STATUS_PENDING,
    AdminUser,
    ReviewItem,
)
from app.services import permission as permsvc
from app.services import review as reviewsvc
from app.web.admin import admin_ctx

router = APIRouter()

# 理由码下拉（G3/G5 共用）
REASON_OPTIONS: tuple[dict[str, str], ...] = (
    {"value": "IP.3", "label": "IP.3 · 未经授权使用他人素材"},
    {"value": "IP.1", "label": "IP.1 · 未经授权转载"},
    {"value": "IP.2", "label": "IP.2 · 冒用他人作品"},
    {"value": "ABUSE.1", "label": "ABUSE.1 · 账号滥用"},
    {"value": "ABUSE.2", "label": "ABUSE.2 · 批量垃圾内容"},
    {"value": "COMM.1", "label": "COMM.1 · 涉密内容"},
    {"value": "QUOTA.9", "label": "QUOTA.9 · 配额超限"},
    {"value": "OPS.2", "label": "OPS.2 · 外链流量异常"},
)

CHIP_LABELS = {
    "all": ("全部", 17),
    "ip": (QUEUE_LABELS["ip"], 8),
    "report": (QUEUE_LABELS["report"], 5),
    "machine": (QUEUE_LABELS["machine"], 3),
    "appeal": (QUEUE_LABELS["appeal"], 1),
}


@router.get("/admin/review", name="admin_review")
async def review_queue_page(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
    queue: str = "all",
    q: str = "",
    item: int | None = None,
):
    """G3：chips + 队列表 + 多选批量条 + 右 420 上下文面板。"""
    permsvc.assert_admin(admin, "review:view")

    queue_key = queue if queue in ("ip", "report", "machine", "appeal") else "all"
    rows = await reviewsvc.queue(db, queue_key if queue_key != "all" else None, q or None)
    counts = await reviewsvc.counts(db)
    bar = await reviewsvc.stats_bar(db)

    # 选中条目：?item= 优先，否则队列第一条
    current = None
    if item:
        target = await db.get(ReviewItem, item)
        if target is not None and target.status == STATUS_PENDING:
            current = target
    if current is None and rows:
        current = rows[0].item

    detail_payload = None
    if current is not None:
        detail_payload = await reviewsvc.detail(db, current)

    chips = [
        {"key": key, "label": label, "count": counts.get(key, 0), "active": key == queue_key}
        for key, (label, _default) in CHIP_LABELS.items()
    ]

    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="review",
        crumbs=[{"name": "内容审核", "href": "/admin/review"}],
        page_title="内容审核",
        rows=rows,
        chips=chips,
        counts=counts,
        bar=bar,
        current=current,
        detail=detail_payload,
        queue_key=queue_key,
        query=q or "",
        reasons=REASON_OPTIONS,
        can_decide="review:decide" in permsvc.admin_caps(admin),
    )
    return render(request, "admin/review.html", context)


@router.get("/admin/review/{item_id}", name="admin_review_item")
async def review_item_page(
    request: Request,
    item_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """G5：移动优先单条卡片（桌面单列居中，最大宽 520）。"""
    permsvc.assert_admin(admin, "review:view")
    item = await reviewsvc.get_item(db, item_id)
    detail = await reviewsvc.detail(db, item)
    rows = await reviewsvc.queue(db)
    total = len(rows)
    position = next(
        (index + 1 for index, row in enumerate(rows) if row.item.id == item.id), 1
    )
    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="review",
        crumbs=[
            {"name": "内容审核", "href": "/admin/review"},
            {"name": f"第 {position} / {total} 条", "href": f"/admin/review/{item.id}"},
        ],
        page_title="审核处理",
        item=item,
        detail=detail,
        position=position,
        total=total,
        reasons=REASON_OPTIONS,
        can_decide="review:decide" in permsvc.admin_caps(admin),
        mobile_focus=True,
    )
    return render(request, "admin/review_item.html", context)


__all__ = ["router", "REASON_OPTIONS", "CHIP_LABELS", "QUEUES", "QUEUE_LABELS", "REASON_LABELS"]
