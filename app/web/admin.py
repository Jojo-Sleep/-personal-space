"""后台页面：G1 运营总览、G2 用户与配额、系统设置占位。

后台身份来自 `deps.current_admin`（无 `admin_user` 行 → 302 `/space`）；
能力判定统一走 `services.permission.assert_admin`，与 API 403 保持一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import seed_content as seedtext
from app.deps import ctx, current_admin, get_db, render
from app.models.admin import AdminUser
from app.models.user import User
from app.services import admin as adminsvc
from app.services import audit as auditsvc
from app.services import permission as permsvc
from app.services import review as reviewsvc
from app.services import stats

router = APIRouter()

ROLE_LABELS = {
    "superadmin": "超级管理员",
    "group_admin": "组管理员",
    "readonly_auditor": "只读审计员",
}


async def admin_ctx(
    db: AsyncSession,
    request: Request,
    admin: AdminUser,
    *,
    active_nav: str,
    crumbs: list[dict],
    **extra,
) -> dict:
    """后台外壳上下文（品牌、侧栏徽章、能力集合、账号信息）。"""
    user = await db.get(User, admin.user_id)
    caps = permsvc.admin_caps(admin)
    pending = await reviewsvc.pending_count(db)
    pending_mail = await auditsvc.pending_outbox_count(db)
    base = ctx(
        request,
        user=user,
        page_title=extra.pop("page_title", "管理后台"),
        active_nav=active_nav,
        crumbs=crumbs,
        admin_user=user,
        admin_role=admin.role,
        admin_role_label=ROLE_LABELS.get(admin.role, admin.role),
        admin_caps=caps,
        can_write=permsvc.can_write(caps),
        can_settings="settings:view" in caps,
        can_export="audit:export" in caps,
        nav_review_count=pending,
        pending_mail=pending_mail,
    )
    base.update(extra)
    return base


@router.get("/admin", name="admin_dashboard")
async def admin_dashboard_page(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
):
    """G1：4 KPI + 队列健康度 + 7 天柱状 + 风险事件 + 队列待处理。"""
    permsvc.assert_admin(admin, "admin:view")
    data = await stats.admin_dashboard(db)
    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="dashboard",
        crumbs=[{"name": "运营总览", "href": "/admin"}],
        page_title="运营总览",
        dashboard=data,
        panel="",
    )
    return render(request, "admin/dashboard.html", context)


@router.get("/admin/users", name="admin_users")
async def admin_users_page(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
    filter: str = "all",
    q: str = "",
    page: int = 1,
):
    """G2：用户与配额（chips + 6 列表格 + 分页 + 配额规则卡）。"""
    permsvc.assert_admin(admin, "users:view")
    rows, total = await adminsvc.list_users(db, filter=filter, q=q, page=page)
    summary = await adminsvc.summary(db)
    pages = max(1, (total + adminsvc.PER_PAGE - 1) // adminsvc.PER_PAGE)
    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="users",
        crumbs=[{"name": "用户与配额", "href": "/admin/users"}],
        page_title="用户与配额",
        rows=rows,
        summary=summary,
        filter=filter or "all",
        query=q or "",
        page=max(1, page),
        pages=pages,
        total=total,
        quota_rules=seedtext.QUOTA_RULES,
        pause_text=adminsvc.PAUSE_TEXT,
    )
    return render(request, "admin/users.html", context)


@router.get("/admin/settings", name="admin_settings")
async def admin_settings_page(
    request: Request,
    admin: AdminUser = Depends(current_admin),
    db: AsyncSession = Depends(get_db),
    panel: str = "",
):
    """系统设置 / 共享策略（占位卡片，仅超管可见系统设置）。"""
    permsvc.assert_admin(admin, "settings:view")
    data = await stats.admin_dashboard(db)
    context = await admin_ctx(
        db,
        request,
        admin,
        active_nav="settings",
        crumbs=[
            {"name": "系统设置", "href": "/admin/settings"},
        ],
        page_title="系统设置",
        dashboard=data,
        panel="settings",
    )
    return render(request, "admin/dashboard.html", context)


__all__ = ["router", "admin_ctx"]
