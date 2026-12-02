"""后台接口：G1 KPI、G2 用户调整/踢下线/重置密码、G3 决策/批量/跳过。

权限：`app.api.api_admin`（无后台身份 → 403 JSON）+ `permission.assert_admin(cap)`；
`readonly_auditor` 的写操作在这里统一 403（模板同时禁用按钮，双保险）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import seed_content as seedtext
from app.db.base import app_time, fmt_dt
from app.deps import get_db
from app.errors import ValidationError
from app.models.admin import QUEUE_LABELS, AdminUser, ReviewItem
from app.models.user import User
from app.services import admin as adminsvc
from app.services import audit as auditsvc
from app.services import auth as authsvc
from app.services import permission as permsvc
from app.services import review as reviewsvc
from app.services import stats
from app.security import humanize_bytes

from app.api import api_admin, api_user, json_err, json_ok, quota_payload  # noqa: E402

router = APIRouter()

# G3/G5 理由码下拉（从 web/review.py 的 REASON_OPTIONS 原样搬来，**由接口下发**，
# 前端不得硬编码这 8 条，否则与 models/admin.py 的 REASON_LABELS 双份维护）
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

QUEUE_CHIPS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("ip", "知识产权"),
    ("report", "举报"),
    ("machine", "机器识别"),
    ("appeal", "申诉"),
)

RETENTION_NOTE = "队列日志保留 90 天，涉举报决策保留 180 天"
SAMPLE_NOTE = "演示数据：种子包含 1,284 条哈希链审计，其中 8 条与 PRD §6.10 逐字对齐"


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
    admin: AdminUser = Depends(api_admin),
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
                    "width": int(row.width),
                }
                for row in data.queues
            ],
            "risks": [
                {
                    "level": risk.level,
                    "level_label": risk.level_label,
                    "title": risk.title,
                    "detail": risk.detail,
                    "suggestion": risk.suggestion,
                    "actor_text": risk.actor_text,
                    "time": risk.time_text,
                    "related_url": risk.related_url,
                }
                for risk in data.risks
            ],
            "captured_at": data.captured_at,
            "period": data.period,
            "window": window,
        }
    )


# ---------------------------------------------------------------------------
# G2
# ---------------------------------------------------------------------------


def _storage_row(row: adminsvc.StorageRow) -> dict[str, Any]:
    """存储管理的一行（用户或空间）。"""
    return {
        "kind": row.kind,
        "id": row.id,
        "name": row.name,
        "note": row.note,
        "quota": quota_payload(row.quota),
    }


@router.get("/admin/storage")
async def admin_storage(
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """磁盘真实容量 + 用户/空间配额与占用（仅超级管理员）。"""
    permsvc.assert_admin(admin, "settings:view")
    data = await adminsvc.storage_overview(db)
    percent = round(data.disk_used / data.disk_total * 100) if data.disk_total else 0
    return json_ok(
        {
            "disk": {
                "total": data.disk_total,
                "used": data.disk_used,
                "free": data.disk_free,
                "total_text": humanize_bytes(data.disk_total),
                "used_text": humanize_bytes(data.disk_used),
                "free_text": humanize_bytes(data.disk_free),
                "percent": percent,
            },
            "summary": {
                "allocated": data.allocated,
                "allocated_text": humanize_bytes(data.allocated),
                "occupied": data.occupied,
                "occupied_text": humanize_bytes(data.occupied),
                "trash": data.trash,
                "trash_text": humanize_bytes(data.trash),
            },
            "users": [_storage_row(row) for row in data.users],
            "spaces": [_storage_row(row) for row in data.spaces],
        }
    )


@router.post("/admin/spaces/{space_id}/quota")
async def update_space_quota(
    space_id: int,
    request: Request,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """调整共享空间的配额上限（GB，1–1024）。"""
    permsvc.assert_admin(admin, "settings:view")
    body = await _payload(request)
    row = await adminsvc.set_space_quota(db, space_id, body.get("quota_gb"))
    await auditsvc.record_activity(
        db,
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        action="QUOTA_CHANGED",
        target_type="space",
        target_id=space_id,
        title=f"调整了空间「{row.name}」的配额",
    )
    return json_ok(
        {
            "ok": True,
            "space": {
                "id": row.id,
                "name": row.name,
                "quota_gb": round(row.quota.capacity / 1024**3, 1),
                "quota": quota_payload(row.quota),
            },
        }
    )


@router.post("/admin/users")
async def create_user(
    request: Request,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """新建前台账号（仅管理员）。

    关闭演示种子（`PS_SEED_DEMO_DATA=false`）之后，这是系统里**唯一**能产生账号的
    入口：演示库靠 `app.db.seed` 注入 36 个账号，生产空库只能在这里逐个开通。
    账号与配额账本行一并建立（见 `adminsvc.create_user`），新账号首次登录即显示
    「0 B / N GB」，上传后按真实字节累加。

    Body: `{username, password, quota_gb?}` —— 用户名是唯一身份，邮箱 / 展示名 /
    所属组都不再由管理员填写。
    - 校验失败 → 422 `VALIDATION_ERROR`；
    - 用户名重复 → 409 `USERNAME_TAKEN`（不是 500）。
    """
    permsvc.assert_admin(admin, "users:write")
    body = await _payload(request)
    row = await adminsvc.create_user(
        db,
        username=body.get("username"),
        password=body.get("password"),
        quota_gb=body.get("quota_gb", adminsvc.DEFAULT_NEW_USER_QUOTA_GB),
    )

    await auditsvc.record_activity(
        db,
        actor_id=admin.user_id,
        actor_name=await _actor_name(db, admin),
        action="USER_CREATED",
        target_type="user",
        target_id=row.user.id,
        title=f"新建了账号 {row.user.username}",
        detail={
            "username": row.user.username,
            "quota_gb": round(row.quota.capacity / 1024**3, 1),
        },
    )
    return json_ok(
        {
            "ok": True,
            "user": {
                "id": row.user.id,
                "username": row.user.username,
                "avatar_color": row.user.avatar_color,
                "quota_gb": round(row.quota.capacity / 1024**3, 1),
                "quota": quota_payload(row.quota),
                "pct": int(row.pct),
                "level": row.level,
                "status": row.user.status,
                "status_label": row.status_label,
            },
        }
    )


@router.post("/admin/users/{user_id}")
async def update_user(
    user_id: int,
    request: Request,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """调整配额 / 启用禁用（只读审计员 403）。

    `quota_gb` **原样**交给服务层收敛（口径与建号接口一致：1–1024 GB / 缺失即 422）。
    这里不做 `float()` —— 裸转换会让 `{"quota_gb": "abc"}` 抛 `ValueError` 变成 500。
    """
    permsvc.assert_admin(admin, "users:write")
    body = await _payload(request)
    row = None
    if "quota_gb" in body:
        row = await adminsvc.set_quota(db, user_id, body["quota_gb"])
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
    admin: AdminUser = Depends(api_admin),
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
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """重置密码，返回一次性临时密码。"""
    permsvc.assert_admin(admin, "users:write")
    temp = await adminsvc.reset_password(db, user_id)
    return json_ok({"ok": True, "temp_password": temp})


@router.get("/admin/users/{user_id}/detail")
async def user_detail(
    user_id: int,
    admin: AdminUser = Depends(api_admin),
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
            "username": user.username,
            "status_label": row.status_label,
            "quota_text": row.quota.summary,
            "logins": [
                {
                    "account": item.email_input,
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
    admin: AdminUser = Depends(api_admin),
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
    admin: AdminUser = Depends(api_admin),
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
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """跳过当前条目（不改数据）。"""
    permsvc.assert_admin(admin, "review:decide")
    item = await reviewsvc.get_item(db, item_id)
    return json_ok(await reviewsvc.skip(db, item))


@router.get("/review/{item_id}")
async def review_detail(
    item_id: int,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """单条详情（面板切换时按需拉取）。扩展 `position` / `total` / `reasons`。"""
    permsvc.assert_admin(admin, "review:view")
    item = await db.get(ReviewItem, item_id)
    if item is None:
        return json_err("NOT_FOUND", "审核条目不存在", 404)
    return json_ok(await _review_detail_payload(db, item))


async def _review_detail_payload(db: AsyncSession, item: ReviewItem) -> dict[str, Any]:
    """G3 右面板 / G5 单条卡片共用的详情结构。

    `position` / `total` 按**待处理队列**计算（不是 `item.id`）。
    """
    payload = await reviewsvc.detail(db, item)
    rows = await reviewsvc.queue(db)
    total = len(rows)
    position = next(
        (index + 1 for index, row in enumerate(rows) if row.item.id == item.id), 0
    )
    return {
        "id": item.id,
        "file_name": item.file_name,
        "mime": item.mime,
        "size_bytes": item.size_bytes,
        "owner_label": item.owner_label,
        "uploader_label": item.uploader_label,
        "queue": item.queue,
        "queue_label": payload["queue_label"],
        "signals": payload["signals"],
        "risk_score": item.risk_score,
        "wait_text": payload["wait_text"],
        "content_excerpt": item.content_excerpt,
        "created_text": payload["created_text"],
        "history": payload["history"],
        "position": position,
        "total": total,
        "reasons": [dict(reason) for reason in REASON_OPTIONS],
    }


@router.post("/admin/audit/verify")
async def audit_verify(
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """校验全链（从 seq=1 重算每个 hash 与 prev_hash 衔接）。"""
    permsvc.assert_admin(admin, "audit:verify")
    result = await auditsvc.verify_chain(db)
    return json_ok(result.as_dict())


# 审计导出只保留一条实现：`GET /admin/audit/export.csv`（见 `app/web/media.py`）。
# 它必须返回 CSV 二进制流供 `<a download>` 直接下载，不适合放在 `/api/*` 的 JSON 通道里。


# ---------------------------------------------------------------------------
# G2 列表（页面级聚合）
# ---------------------------------------------------------------------------


@router.get("/admin/users")
async def admin_users_list(
    request: Request,
    filter: str = "all",
    q: str = "",
    page: int = 1,
    per_page: int = adminsvc.PER_PAGE,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """G2：用户与配额列表（chips + 6 列表格 + 分页 + 配额规则卡）。"""
    permsvc.assert_admin(admin, "users:view")
    page_size = max(1, min(int(per_page or adminsvc.PER_PAGE), 200))
    page_no = max(1, int(page or 1))
    filter_key = filter if filter in ("all", "user", "disabled", "admin") else "all"

    rows, total = await adminsvc.list_users(
        db, filter=filter_key, q=q, page=page_no, per_page=page_size
    )
    summary = await adminsvc.summary(db)
    pages = max(1, (total + page_size - 1) // page_size)
    return json_ok(
        {
            "rows": [
                {
                    "id": row.user.id,
                    "username": row.user.username,
                    "display_name": row.user.display_name,
                    "avatar_color": row.user.avatar_color,
                    "group_label": row.group_label,
                    # 「低额配额」组的行需要在所属组列用赭石提示（与 SSR 模板同一判定）
                    "group_warn": (row.user.group_name == "低额配额"),
                    "status_label": row.status_label,
                    "quota": quota_payload(row.quota),
                    "pct": int(row.pct),
                    "level": row.level,
                    "last_login_text": row.last_login_text,
                    "paused": bool(row.paused),
                    "disabled": bool(row.disabled),
                }
                for row in rows
            ],
            "summary": summary,
            "chips": [
                {
                    "key": "all",
                    "label": "全部",
                    "count": int(summary.get("total", 0)),
                    "active": filter_key == "all",
                },
                {
                    "key": "user",
                    "label": "普通用户",
                    "count": int(summary.get("real_total", 0)),
                    "active": filter_key == "user",
                },
                {
                    "key": "disabled",
                    "label": "已禁用",
                    "count": int(summary.get("disabled", 0)),
                    "active": filter_key == "disabled",
                },
                {
                    "key": "admin",
                    "label": "管理员",
                    "count": int(summary.get("admins", 0)),
                    "active": filter_key == "admin",
                },
            ],
            "filter": filter_key,
            "q": q or "",
            "page": page_no,
            "per_page": page_size,
            "pages": pages,
            "total": int(total),
            "quota_rules": list(seedtext.QUOTA_RULES),
            "pause_text": adminsvc.PAUSE_TEXT,
        }
    )


# ---------------------------------------------------------------------------
# G3/G5 队列（页面级聚合）
# ---------------------------------------------------------------------------


@router.get("/review")
async def review_queue(
    request: Request,
    queue: str = "all",
    q: str = "",
    item: int | None = None,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """G3：chips + 队列表 + 批量条 + 右面板（含 `reasons`，前端不硬编码理由码）。"""
    permsvc.assert_admin(admin, "review:view")

    queue_key = queue if queue in ("ip", "report", "machine", "appeal") else "all"
    rows = await reviewsvc.queue(db, queue_key if queue_key != "all" else None, q or None)
    counts = await reviewsvc.counts(db)
    bar = await reviewsvc.stats_bar(db)

    # 选中条目：?item= 优先（且必须仍是待处理），否则队列第一条
    current = None
    if item:
        target = await db.get(ReviewItem, item)
        if target is not None and target.status == "pending":
            current = target
    if current is None and rows:
        current = rows[0].item

    detail = await _review_detail_payload(db, current) if current is not None else None
    chips = [
        {
            "key": key,
            "label": label if key == "all" else QUEUE_LABELS.get(key, label),
            "count": int(counts.get(key, 0)),
            "active": key == queue_key,
        }
        for key, label in QUEUE_CHIPS
    ]
    return json_ok(
        {
            "rows": [
                {
                    "id": row.item.id,
                    "file_name": row.item.file_name,
                    "queue": row.item.queue,
                    "queue_label": row.queue_label,
                    "uploader": row.uploader,
                    "owner_label": row.item.owner_label,
                    "signals": list(row.signals),
                    "wait_text": row.wait_text,
                    "wait_minutes": int(row.wait_minutes),
                    "urgent": bool(row.urgent),
                    "risk_score": row.item.risk_score,
                    "risk_text": row.risk_text,
                }
                for row in rows
            ],
            "chips": chips,
            "counts": counts,
            "bar": bar,
            "current_id": current.id if current is not None else None,
            "detail": detail,
            "queue_key": queue_key,
            "q": q or "",
            "reasons": [dict(reason) for reason in REASON_OPTIONS],
            "can_decide": "review:decide" in permsvc.admin_caps(admin),
        }
    )


# ---------------------------------------------------------------------------
# G4 审计日志（页面级聚合）
# ---------------------------------------------------------------------------


def _parse_filters(request: Request) -> dict[str, Any]:
    """把 query 参数收敛成合法筛选值（非法值回落到默认）。

    与 `web/audit.py:_parse_filters` 同一份收敛规则，未重写逻辑。
    """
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


def _audit_row_payload(row: auditsvc.AuditRow) -> dict[str, Any]:
    """审计行 → 字典（字段与 `AuditRow` 一一对应）。"""
    return {
        "seq": int(row.seq),
        "time_text": row.time_text,
        "date_text": row.date_text,
        "actor_name": row.actor_name,
        "actor_role_label": row.actor_role_label,
        "is_system": bool(row.is_system),
        "action": row.action,
        "action_label": row.action_label,
        "target_type": row.target_type,
        "target_label": row.target_label,
        "status_before": row.status_before,
        "status_after": row.status_after,
        "reason_code": row.reason_code,
        "reason_label": row.reason_label,
        "before_json": row.before_json,
        "after_json": row.after_json,
        "prev_hash": row.prev_hash,
        "hash": row.hash,
        "hash_short": row.hash_short,
    }


@router.get("/audit")
async def audit_logs(
    request: Request,
    page: int = 1,
    per_page: int = 200,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """G4：筛选查询（新→旧）+ 链完整性摘要 + 筛选项下发给前端。"""
    permsvc.assert_admin(admin, "audit:view")
    filters = _parse_filters(request)
    limit = max(1, min(int(per_page or 200), 200))

    rows = await auditsvc.query_logs(
        db,
        hours=filters["hours"],
        queue_group=filters["queue_key"],
        action=filters["action_key"],
        include_system=filters["include_system"],
        keyword=filters["keyword"],
        limit=limit,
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
    caps = permsvc.admin_caps(admin)

    return json_ok(
        {
            "rows": [_audit_row_payload(row) for row in rows],
            "total": int(total),
            "chain_total": int(chain_total),
            "tail_seq": int(tail_seq),
            "tail_hash": tail_hash,
            "tail_hash_short": tail_hash[:16],
            "snapshot_at": fmt_dt(app_time()),
            "retention_note": RETENTION_NOTE,
            "sample_note": SAMPLE_NOTE,
            "filters": filters,
            "options": {
                "time_ranges": [
                    {"value": key, "label": label}
                    for key, (label, _hours) in auditsvc.TIME_RANGES.items()
                ],
                "queue_groups": [
                    {"value": key, "label": label}
                    for key, label in auditsvc.QUEUE_GROUP_LABELS.items()
                ],
                "actions": [
                    {"value": key, "label": label}
                    for key, label in auditsvc.ACTION_LABELS.items()
                ],
            },
            "page": max(1, int(page or 1)),
            "per_page": limit,
            "can_export": "audit:export" in caps,
            "can_verify": "audit:verify" in caps,
        }
    )


__all__ = ["router", "api_user", "api_admin", "REASON_OPTIONS", "RETENTION_NOTE", "SAMPLE_NOTE"]