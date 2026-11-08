"""后台接口：G1 KPI、G2 用户调整/踢下线/重置密码、G3 决策/批量/跳过。

权限：`deps.current_admin` + `permission.assert_admin(cap)`；
`readonly_auditor` 的写操作在这里统一 403（模板同时禁用按钮，双保险）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import current_admin, get_db
from app.errors import ValidationError
from app.models.admin import AdminUser, ReviewItem
from app.models.user import User
from app.services import admin as adminsvc
from app.services import audit as auditsvc
from app.services import auth as authsvc
from app.services import permission as permsvc
from app.services import review as reviewsvc
from app.services import stats

from app.api import api_user, json_err, json_ok  # noqa: E402

router = APIRouter()


async def _payload(request: Request) -> dict[str, Any]:
    """容错读取 JSON 体。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}


async def _actor_name(db: AsyncSession, admin: AdminUser) -> str:
    """审计里的执行者姓名快照。"""
    user = await db.get(User, admin.user_id)
    return user.display_name if user else f"admin#{admin.user_id}"


# ---------------------------------------------------------------------------
# G1
# ---------------------------------------------------------------------------


@router.get("/admin/stats")
async def admin_stats(
    request: Request,
    window: str = "7d",
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """G1 全量 KPI（岛屿刷新用）。"""
    permsvc.assert_admin(admin, "admin:view")
    data = await stats.admin_dashboard(db)
    return json_ok(
        {
            "kpis": [
                {
                    "key": kpi.key,
                    "label": kpi.label,
                    "value": kpi.value,
                    "sub": kpi.sub,
                    "delta": kpi.delta,
                    "tone": kpi.tone,
                }
                for kpi in data.kpis
            ],
            "health": data.health,
            "queues": [
                {
                    "key": row.key,
                    "name": row.name,
                    "count": row.count,
                    "sla": row.slo_text,
                    "urgent": row.urgent,
                }
                for row in data.queues
            ],
            "risks": [
                {
                    "level": risk.level,
                    "title": risk.title,
                    "detail": risk.detail,
                    "suggestion": risk.suggestion,
                    "time": risk.time_text,
                }
                for risk in data.risks
            ],
            "captured_at": data.captured_at,
            "window": window,
        }
    )


# ---------------------------------------------------------------------------
# G2
# ---------------------------------------------------------------------------


@router.post("/admin/users/{user_id}")
async def update_user(
    user_id: int,
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """调整配额 / 启用禁用（只读审计员 403）。"""
    permsvc.assert_admin(admin, "users:write")
    body = await _payload(request)
    row = None
    if "quota_gb" in body:
        row = await adminsvc.set_quota(db, user_id, float(body["quota_gb"]))
    if "status" in body:
        row = await adminsvc.set_status(db, user_id, str(body["status"]))
    if row is None:
        raise ValidationError("没有需要更新的字段")

    await auditsvc.record_activity(
        db,
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        action="QUOTA_CHANGED" if "quota_gb" in body else "USER_STATUS_CHANGED",
        target_type="user",
        target_id=user_id,
        title=f"调整了 {row.user.display_name} 的" + ("配额" if "quota_gb" in body else "状态"),
    )
    return json_ok(
        {
            "ok": True,
            "user": {
                "id": row.user.id,
                "display_name": row.user.display_name,
                "quota_gb": round(row.quota.capacity / 1024**3, 1),
                "pct": row.pct,
                "level": row.level,
                "status": row.user.status,
                "status_label": row.status_label,
            },
        }
    )


@router.post("/admin/users/{user_id}/kick")
async def kick_user(
    user_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """踢下线（撤销全部会话）。"""
    permsvc.assert_admin(admin, "users:write")
    revoked = await authsvc.kick_user(db, user_id)
    await auditsvc.record_activity(
        db,
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        action="SESSION_REVOKED",
        target_type="user",
        target_id=user_id,
        title="踢下线",
    )
    return json_ok({"ok": True, "revoked": revoked})


@router.post("/admin/users/{user_id}/reset-password")
async def reset_password(
    user_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """重置密码，返回一次性临时密码。"""
    permsvc.assert_admin(admin, "users:write")
    temp = await adminsvc.reset_password(db, user_id)
    return json_ok({"ok": True, "temp_password": temp})


@router.get("/admin/users/{user_id}/detail")
async def user_detail(
    user_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """G2 抽屉：账号信息 + 最近登录 + 占用前 5 大文件。"""
    permsvc.assert_admin(admin, "users:view")
    user = await adminsvc.get_user(db, user_id)
    row = await adminsvc.row_of(db, user)
    logins = await adminsvc.recent_login_rows(db, user_id, limit=5)
    files = await adminsvc.top_files(db, user_id, limit=5)
    return json_ok(
        {
            "id": user.id,
            "display_name": user.display_name,
            "email": user.email,
            "group": row.group_label,
            "status_label": row.status_label,
            "quota_text": row.quota.summary,
            "logins": [
                {
                    "email": item.email_input,
                    "success": item.success,
                    "time": item.created_at.strftime("%m-%d %H:%M") if item.created_at else "",
                }
                for item in logins
            ],
            "files": files,
        }
    )


# ---------------------------------------------------------------------------
# G3 / G5
# ---------------------------------------------------------------------------


@router.post("/review/{item_id}/decide")
async def decide(
    item_id: int,
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """单条决策（理由码必填，写审计哈希链）。"""
    permsvc.assert_admin(admin, "review:decide")
    body = await _payload(request)
    action = str(body.get("action", ""))
    reason_code = str(body.get("reason_code", ""))
    note = body.get("note")

    item = await reviewsvc.get_item(db, item_id)
    result = await reviewsvc.decide(
        db,
        item=item,
        action=action,
        reason_code=reason_code,
        note=note,
        admin=admin,
        actor_name=await _actor_name(db, admin),
    )
    await auditsvc.record_activity(
        db,
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        action="DECISION_APPLIED",
        target_type="review_item",
        target_id=item_id,
        title=f"{result['action_label']} · {reason_code}",
    )
    return json_ok(result)


@router.post("/review/batch")
async def decide_batch(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """批量决策（同样强制理由码）。"""
    permsvc.assert_admin(admin, "review:decide")
    body = await _payload(request)
    ids = [int(value) for value in (body.get("ids") or [])]
    result = await reviewsvc.decide_batch(
        db,
        ids=ids,
        action=str(body.get("action", "")),
        reason_code=str(body.get("reason_code", "")),
        admin=admin,
        actor_name=await _actor_name(db, admin),
    )
    return json_ok(result)


@router.post("/review/{item_id}/skip")
async def skip(
    item_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """跳过当前条目（不改数据）。"""
    permsvc.assert_admin(admin, "review:decide")
    item = await reviewsvc.get_item(db, item_id)
    return json_ok(await reviewsvc.skip(db, item))


@router.get("/review/{item_id}")
async def review_detail(
    item_id: int,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """单条详情（面板切换时按需拉取）。"""
    permsvc.assert_admin(admin, "review:view")
    item = await db.get(ReviewItem, item_id)
    if item is None:
        return json_err("NOT_FOUND", "审核条目不存在", 404)
    payload = await reviewsvc.detail(db, item)
    row = payload["row"]
    return json_ok(
        {
            "id": item.id,
            "file_name": item.file_name,
            "mime": item.mime,
            "size_bytes": item.size_bytes,
            "owner_label": item.owner_label,
            "uploader_label": item.uploader_label,
            "queue_label": payload["queue_label"],
            "signals": payload["signals"],
            "risk_score": item.risk_score,
            "wait_text": payload["wait_text"],
            "content_excerpt": item.content_excerpt,
            "created_text": payload["created_text"],
            "history": payload["history"],
        }
    )


@router.post("/admin/audit/verify")
async def audit_verify(
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """校验全链（从 seq=1 重算每个 hash 与 prev_hash 衔接）。"""
    permsvc.assert_admin(admin, "audit:verify")
    result = await auditsvc.verify_chain(db)
    return json_ok(result.as_dict())


@router.get("/admin/audit/export.csv")
async def audit_export(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """导出案件文件（CSV）；只读审计员 403。"""
    permsvc.assert_admin(admin, "audit:export")
    params = request.query_params
    time_key = params.get("range", "24h")
    hours = auditsvc.TIME_RANGES.get(time_key, auditsvc.TIME_RANGES["24h"])[1]
    queue_key = params.get("queue", "all")
    if queue_key not in auditsvc.QUEUE_GROUPS:
        queue_key = "all"
    action_key = params.get("action", "all")
    if action_key != "all" and action_key not in auditsvc.AUDIT_ACTIONS:
        action_key = "all"
    filename, csv_text, count = await auditsvc.export_csv(
        db,
        hours=hours,
        queue_group=queue_key,
        action=action_key,
        include_system=params.get("system", "1") != "0",
        keyword=(params.get("q") or "").strip(),
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        actor_role=admin.role,
    )
    return json_ok({"file": filename, "rows": count, "csv": csv_text})


@router.get("/audit/export.csv")
async def audit_export_alias(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """架构 §6.2 约定的导出路径别名：直接返回 CSV 流（与 `/admin/audit/export.csv` 同源同权限）。"""
    permsvc.assert_admin(admin, "audit:export")
    params = request.query_params
    time_key = params.get("range", "24h")
    hours = auditsvc.TIME_RANGES.get(time_key, auditsvc.TIME_RANGES["24h"])[1]
    queue_key = params.get("queue", "all")
    if queue_key not in auditsvc.QUEUE_GROUPS:
        queue_key = "all"
    action_key = params.get("action", "all")
    if action_key != "all" and action_key not in auditsvc.AUDIT_ACTIONS:
        action_key = "all"
    filename, csv_text, _rows = await auditsvc.export_csv(
        db,
        hours=hours,
        queue_group=queue_key,
        action=action_key,
        include_system=params.get("system", "1") != "0",
        keyword=(params.get("q") or "").strip(),
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        actor_role=admin.role,
    )
    from fastapi.responses import Response

    return Response(
        content=("\ufeff" + csv_text).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


__all__ = ["router", "api_user"]