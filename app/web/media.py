"""`/` 之外仍需要后端直接提供的三条显式路由。

B7 删掉 SSR 之后，只有这三条不能被 SPA 接管：

1. `GET /thumb/{node_id}` —— SPA 的 `<img src="/thumb/7">` 直接指向它，返回 PNG 二进制；
   未登录 **401 JSON**、非成员 **404**（不泄露存在性）。
2. `GET /admin/audit/export.csv` —— 审计导出是流式 CSV（带 BOM），必须由后端生成；
   前端用 `<a download href="/admin/audit/export.csv?...">` 触发，不能走 fetch。
3. `GET /favicon.ico` —— 浏览器自动请求，302 到静态 SVG。

其余页面路由全部交给 `app/main.py` 的 SPA fallback（返回 `dist/index.html`）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import api_admin
from app.deps import get_db, media_user
from app.models.admin import AdminUser
from app.models.user import User
from app.services import audit as auditsvc
from app.services import file as filesvc
from app.services import permission as permsvc

router = APIRouter()


# ---------------------------------------------------------------------------
# 1. 图片缩略图
# ---------------------------------------------------------------------------


@router.api_route("/thumb/{node_id}", methods=["GET", "HEAD"], name="drive_thumb")
async def file_thumbnail(
    node_id: int,
    request: Request,
    user: User = Depends(media_user),
    db: AsyncSession = Depends(get_db),
):
    """图片缩略图（160px 高）。

    登录态走 `media_user`：未登录 401 JSON（`<img>` 拿到 HTML 只会变破图，排查时毫无线索）。
    权限与下载一致走 `require_readable_node`：非成员看到的是 404 而不是 403。
    同时支持 `HEAD`（`curl -I` 探活只回响应头）。
    """
    node = await permsvc.require_readable_node(db, node_id, user)
    data, mime = await filesvc.open_thumbnail(db, node)
    headers = {
        "Cache-Control": "private, max-age=3600",
        "Content-Length": str(len(data)),
    }
    if request.method == "HEAD":
        return Response(status_code=200, media_type=mime, headers=headers)
    return Response(content=data, media_type=mime, headers=headers)


# ---------------------------------------------------------------------------
# 2. 审计导出（CSV 流）
# ---------------------------------------------------------------------------


def _parse_filters(request: Request) -> dict[str, Any]:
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
    return {
        "range_key": time_key,
        "hours": auditsvc.TIME_RANGES[time_key][1],
        "queue_key": queue_key,
        "action_key": action_key,
        "include_system": params.get("system", "1") != "0",
        "keyword": (params.get("q") or "").strip(),
    }


@router.get("/admin/audit/export.csv", name="admin_audit_export")
async def admin_audit_export(
    request: Request,
    admin: AdminUser = Depends(api_admin),
    db: AsyncSession = Depends(get_db),
):
    """导出案件文件（CSV）；导出行为本身也写入审计。

    权限：`audit:export`（`readonly_auditor` 没有 → 403 JSON，不是 HTML 错误页）。
    """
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


# ---------------------------------------------------------------------------
# 3. favicon
# ---------------------------------------------------------------------------


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """把浏览器默认请求转到静态 SVG 图标。"""
    return RedirectResponse(url="/static/img/favicon.svg", status_code=302)


__all__ = ["router"]
