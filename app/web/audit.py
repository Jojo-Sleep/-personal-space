"""G4 审计日志页：筛选查询、全链校验入口、CSV 案件文件导出。

权限：`audit:view` 可看、`audit:verify` 可校验、`audit:export` 才可导出
（`readonly_auditor` 具备前两项但不具备导出，模板禁用按钮 + 路由 403 双保险）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import app_time, fmt_dt
from app.deps import current_admin, get_db, render
from app.models.admin import AdminUser
from app.models.user import User
from app.services import audit as auditsvc
from app.services import permission as permsvc
from app.web.admin import admin_ctx

router = APIRouter()

RETENTION_NOTE = "队列日志保留 90 天，涉举报决策保留 180 天"
SAMPLE_NOTE = "演示数据：种子包含 1,284 条哈希链审计，其中 8 条与 PRD §6.10 逐字对齐"


def _parse_filters(request: Request) -> dict:
    """把 query 参数收敛成合法筛选值（非法值回落到默认）。"""
    params = request.query_params
    time_key = params.get("range", "24h")
    if time_key not in auditsvc.TIME_RANGES:
        time_key = "24h"
    queue_key = params.get("queue", "all")
    if queue_key not in auditsvc.QUEUE_GROUPS:
        queue_key = "all"
    action_key = params.get("action", "all")
    if action_key != "all" and action_key not in auditsvc.AUDIT_ACTIONS:
        action_key = "all"
    include_system = params.get("system", "1") != "0"
    return {
        "range_key": time_key,
        "hours": auditsvc.TIME_RANGES[time_key][1],
        "queue_key": queue_key,
        "action_key": action_key,
        "include_system": include_system,
        "keyword": (params.get("q") or "").strip(),
    }


@router.get("/admin/audit", name="admin_audit")
async def admin_audit_page(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """G4：H1 + 搜索 + 导出 + 三档筛选 + 6 列表格 + 完整性卡。"""
    permsvc.assert_admin(admin, "audit:view")
    filters = _parse_filters(request)

    rows = await auditsvc.query_logs(
        db,
        hours=filters["hours"],
        queue_group=filters["queue_key"],
        action=filters["action_key"],
        include_system=filters["include_system"],
        keyword=filters["keyword"],
        limit=200,
    )
    total = await auditsvc.count_filtered(
        db,
        hours=filters["hours"],
        queue_group=filters["queue_key"],
        action=filters["action_key"],
        include_system=filters["include_system"],
        keyword=filters["keyword"],
    )
    chain_total = await auditsvc.count_logs(db)
    tail_seq, tail_hash = await auditsvc.tail(db)

    query_string = (
        f"range={filters['range_key']}&queue={filters['queue_key']}"
        f"&action={filters['action_key']}&system={1 if filters['include_system'] else 0}"
        f"&q={filters['keyword']}"
    )

    caps = permsvc.admin_caps(admin)
    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="audit",
        crumbs=[{"name": "审计日志", "href": "/admin/audit"}],
        page_title="审计日志",
        rows=rows,
        total=total,
        chain_total=chain_total,
        tail_seq=tail_seq,
        tail_hash=tail_hash,
        tail_hash_short=tail_hash[:16],
        retention_note=RETENTION_NOTE,
        sample_note=SAMPLE_NOTE,
        filters=filters,
        query_string=query_string,
        time_ranges=[(key, label) for key, (label, _h) in auditsvc.TIME_RANGES.items()],
        queue_groups=[(key, label) for key, label in auditsvc.QUEUE_GROUP_LABELS.items()],
        actions=auditsvc.ACTION_LABELS,
        can_export="audit:export" in caps,
        can_verify="audit:verify" in caps,
        snapshot_at=fmt_dt(app_time()),
    )
    return render(request, "admin/audit.html", context)


@router.get("/admin/audit/export.csv", name="admin_audit_export")
async def admin_audit_export(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """导出案件文件（CSV），并把这次导出本身写进审计。"""
    permsvc.assert_admin(admin, "audit:export")
    filters = _parse_filters(request)
    actor = await db.get(User, admin.user_id)
    filename, csv_text, count = await auditsvc.export_csv(
        db,
        hours=filters["hours"],
        queue_group=filters["queue_key"],
        action=filters["action_key"],
        include_system=filters["include_system"],
        keyword=filters["keyword"],
        actor_id=admin.user_id,
        actor_name=actor.display_name if actor else f"admin#{admin.user_id}",
        actor_role=admin.role,
    )
    body = ("\ufeff" + csv_text).encode("utf-8")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Rows": str(count),
        },
    )


__all__ = ["router", "RETENTION_NOTE", "SAMPLE_NOTE"]
